# SPDX-License-Identifier: AGPL-3.0-or-later
"""agi_server 的兩相路由＋TTL sweeper＋sweeper liveness。

路由在 `dialname.agi.run_session`：`agi_arg_1` 是動詞。這裡用 `agi_server.make_current`
接線後跑真正的協議層，釘住 start 不設變數、result 全送六個變數。
"""

from __future__ import annotations

import io
import threading
import time
from pathlib import Path

import pytest

import agi_server
from dialname.agi import AgiProtocolError, AgiSession, run_session
from dialname.core import load_directory
from dialname.health import HEARTBEAT_MAX_AGE, latest_jsonl, read_health, write_heartbeat
from dialname.stt_client import SttAuthError, SttError
from dialname.stt_gemini import GeminiSttClient
from dialname.stt_realtime import RealtimeUnavailable
from dialname.turns import TurnManager

ROOT = Path(__file__).resolve().parents[1]
CALL_ID = "1700000000.1"


@pytest.fixture(scope="module")
def directory():
    return load_directory(ROOT / "data" / "people.json")


class RecordingManager:
    """只記錄呼叫；result 拿不到 session 也能驗「六變數全送」。"""

    def __init__(self):
        self.started: list[tuple[str, str, str]] = []
        self.finished = None
        self._session = None

    def start(self, call_id, seq, side_wav=None):
        self.started.append((str(call_id), str(seq), str(side_wav)))

    def claim(self, call_id, seq):
        session, self._session = self._session, None
        return session

    def finish(self, session):
        self.finished = session


def _drive(handlers, env: dict[str, str]) -> str:
    payload = "".join(f"{key}: {value}\n" for key, value in env.items()) + "\n"
    rfile = io.BytesIO(payload.encode() + b"200 result=1\n" * 6)
    wfile = io.BytesIO()
    run_session(AgiSession(rfile, wfile), handlers=handlers)
    return wfile.getvalue().decode()


def _wait(predicate, timeout=2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("等待條件逾時")


def test_start_verb_registers_and_sets_no_variables(tmp_path, directory):
    manager = RecordingManager()
    current = agi_server.make_current(directory, manager=manager, log_dir=tmp_path / "logs")
    side = str(tmp_path / "rec-1-in.wav")

    out = _drive(current.handlers, {
        "agi_arg_1": "start", "agi_arg_2": side,
        "agi_arg_3": CALL_ID, "agi_arg_4": "1",
    })

    assert out == ""                       # start 不設任何通道變數
    assert manager.started == [(CALL_ID, "1", side)]


def test_start_failure_also_sets_no_variables(tmp_path, directory):
    """閘滿＝stub；start 仍然回 None（分派鏈在 result 之後，寫了也會被覆寫）。"""
    manager = TurnManager(lambda: object(), max_sessions=0)
    current = agi_server.make_current(directory, manager=manager, log_dir=tmp_path / "logs")

    out = _drive(current.handlers, {
        "agi_arg_1": "start", "agi_arg_2": str(tmp_path / "rec-1-in.wav"),
        "agi_arg_3": CALL_ID, "agi_arg_4": "1",
    })

    assert out == ""
    assert manager.active() == 1           # stub 有登記，result／sweeper 才清得到檔


def test_result_verb_sends_all_six_variables(tmp_path, directory):
    manager = RecordingManager()
    current = agi_server.make_current(directory, manager=manager, log_dir=tmp_path / "logs")
    record = tmp_path / "rec-1.wav"
    record.write_bytes(b"")

    out = _drive(current.handlers, {
        "agi_arg_1": "result", "agi_arg_2": str(record), "agi_arg_3": CALL_ID,
        "agi_arg_4": "1", "agi_arg_5": "2", "agi_arg_6": "u003:0.900",
    })

    lines = [line for line in out.splitlines() if line.startswith("SET VARIABLE")]
    assert len(lines) == 6
    assert 'SET VARIABLE DBN_ACTION "fallback"' in lines
    assert 'SET VARIABLE DBN_REASON "result-no-session"' in lines
    assert 'SET VARIABLE DBN_CANDS "u003:0.900"' in lines   # 下一輪還要收斂
    assert not record.exists()                               # result 即刪 Record 檔


def test_missing_result_args_raise(tmp_path, directory):
    current = agi_server.make_current(directory, manager=RecordingManager(),
                                      log_dir=tmp_path / "logs")
    with pytest.raises(AgiProtocolError):
        _drive(current.handlers, {
            "agi_arg_1": "result", "agi_arg_3": CALL_ID, "agi_arg_4": "1",
        })


def test_result_values_are_still_checked_at_protocol_boundary(tmp_path, directory):
    current = agi_server.make_current(directory, manager=RecordingManager(),
                                      log_dir=tmp_path / "logs")
    handlers = {"result": lambda env: {
        "action": "route", "target": "2101", "dept": "", "speech": [],
        "reason": 'bad"quote', "cands": "",
    }}
    with pytest.raises(AgiProtocolError):
        run_session(AgiSession(io.BytesIO(b"agi_arg_1: result\n\n"), io.BytesIO()),
                    handlers=handlers)


# --------------------------------------------------------------------------- #
# sweeper：TTL 收尾＋heartbeat；死掉由 status 的 heartbeat 判定
# --------------------------------------------------------------------------- #
def _unavailable():
    raise RealtimeUnavailable("no ws")


def test_sweeper_clears_expired_session_and_reports_active(tmp_path):
    manager = TurnManager(_unavailable, ttl=0.05, commit_wait=0.05, poll_interval=0.01)
    side, record = tmp_path / "rec-1-in.wav", tmp_path / "rec-1.wav"
    side.write_bytes(b"x")
    record.write_bytes(b"x")
    manager.start(CALL_ID, 1, side)

    health = tmp_path / "agi.health.json"
    sweeper = agi_server.Sweeper(manager, health, interval=0.02, pid=4242)
    sweeper.start()
    try:
        _wait(lambda: manager.active() == 0)
        _wait(lambda: not side.exists() and not record.exists())
        _wait(lambda: read_health(health, pid=4242).active == 0)
        status = read_health(health, pid=4242)
        assert status.alive and status.reason == "ok"
        assert status.age < 1.0
    finally:
        sweeper.stop()
        sweeper.join(2)


def test_dead_sweeper_is_detected_by_stale_heartbeat(tmp_path, monkeypatch):
    """sweeper 執行緒死掉 → heartbeat 停更 → status 判 DEAD（行程與 port 還在也沒用）。"""
    monkeypatch.setattr(threading, "excepthook", lambda args: None)

    class Broken:
        def sweep(self):
            raise RuntimeError("boom")

        def active(self):
            return 1

    health = tmp_path / "agi.health.json"
    sweeper = agi_server.Sweeper(Broken(), health, interval=0.01, pid=7)
    sweeper.start()
    sweeper.join(2)

    assert not sweeper.is_alive()
    status = read_health(health, pid=7, now=time.time() + HEARTBEAT_MAX_AGE + 1)
    assert not status.alive and status.reason == "stale"


def test_health_rejects_other_process_heartbeat(tmp_path):
    health = tmp_path / "agi.health.json"
    write_heartbeat(health, pid=111, active=2)
    status = read_health(health, pid=222)
    assert not status.alive and status.reason == "pid-mismatch"


def test_latest_jsonl_reports_last_round_timestamp(tmp_path):
    logs = tmp_path / "calls"
    logs.mkdir()
    path = logs / "20261124.jsonl"
    path.write_text('{"ts":"2026-11-24T20:00:00+08:00"}\n'
                    '{"ts":"2026-11-24T20:01:00+08:00"}\n', encoding="utf-8")
    assert latest_jsonl(logs) == (path, "2026-11-24T20:01:00+08:00")
    assert latest_jsonl(tmp_path / "missing") is None


# --------------------------------------------------------------------------- #
# gemini 批次 provider 接線：選項、fail-fast、無預設模型
# --------------------------------------------------------------------------- #
class _ReachedServer(Exception):
    pass


class _NoSweeper:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass


def _stop_before_listen(monkeypatch) -> None:
    monkeypatch.setattr(agi_server, "Sweeper", _NoSweeper)

    def raise_reached(*args, **kwargs):
        raise _ReachedServer()

    monkeypatch.setattr(agi_server, "make_server", raise_reached)
    monkeypatch.setattr(agi_server.signal, "signal", lambda *a, **k: None)


def _server_argv(tmp_path, *extra: str) -> list[str]:
    return ["--directory", str(ROOT / "data" / "people.json"),
            "--logs", str(tmp_path / "logs"),
            "--health", str(tmp_path / "health.json"), *extra]


def test_gemini_is_batch_provider_option():
    assert "gemini" in agi_server.STT_PROVIDERS


def test_gemini_requires_gemini_api_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")

    with pytest.raises(SystemExit) as exc:
        agi_server.main(["--stt-provider", "gemini"])

    msg = str(exc.value)
    assert "GEMINI_API_KEY" in msg
    assert "ELEVENLABS_API_KEY" not in msg
    assert "OPENROUTER_API_KEY" not in msg


def test_gemini_requires_stt_model(monkeypatch):
    """gemini 沒有預設模型：key 齊了但沒給 model → 拒絕啟動。"""
    monkeypatch.setenv("GEMINI_API_KEY", "k")

    with pytest.raises(SystemExit) as exc:
        agi_server.main(["--stt-provider", "gemini"])

    msg = str(exc.value)
    assert "has no default model" in msg
    assert "AGI_STT_MODEL" in msg
    assert "gemini-transcribe-1" in msg


def test_gemini_batch_client_uses_explicit_model(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    seen = []
    probed = []

    def factory(provider, **kwargs):
        client = GeminiSttClient(model=kwargs.get("model"), http=object())
        seen.append((provider, kwargs, client))
        return client

    monkeypatch.setattr(agi_server, "make_stt_client", factory)
    monkeypatch.setattr(agi_server, "verify_gemini_model", probed.append)
    _stop_before_listen(monkeypatch)

    with pytest.raises(_ReachedServer):
        agi_server.main(_server_argv(tmp_path, "--stt-provider", "gemini",
                                     "--stt-model", "gemini-transcribe-2"))

    provider, kwargs, client = seen[0]
    assert provider == "gemini"
    assert kwargs["timeout"] == agi_server.BATCH_STT_TIMEOUT
    assert kwargs["model"] == "gemini-transcribe-2"
    assert client.model == "gemini-transcribe-2"
    assert probed == ["gemini-transcribe-2"]


@pytest.mark.parametrize("probe_error", [
    SttError(
        "gemini model probe failed: model 'bad' not found (HTTP 404; body excerpt:"
        " {\"error\":\"model not found\"}). Check AGI_STT_MODEL in .env"
        " (e.g. gemini-transcribe-1).",
        status_code=404),
    SttAuthError(
        "gemini model probe authentication failed (HTTP 401; body excerpt:"
        " {\"error\":\"invalid key\"}). Check that GEMINI_API_KEY in .env is"
        " correct and has access to this model; do not retry.",
        status_code=401),
    SttError(
        "gemini model probe network error: could not reach"
        " https://generativelanguage.googleapis.com/v1beta/models/bad"
        " (connection refused). Check outbound HTTPS connectivity (port 443)."),
])
def test_gemini_probe_failure_refuses_startup(monkeypatch, tmp_path, probe_error):
    monkeypatch.setenv("GEMINI_API_KEY", "k")

    def fail(model):
        raise probe_error

    monkeypatch.setattr(agi_server, "verify_gemini_model", fail)
    _stop_before_listen(monkeypatch)

    with pytest.raises(SystemExit) as exc:
        agi_server.main(_server_argv(tmp_path, "--stt-provider", "gemini",
                                     "--stt-model", "gemini-transcribe-1"))

    # 閘門只負責「拒啟＋嵌入探測原因」；各情境該提示什麼（.env／key／連線）
    # 由 test_stt_gemini.py 的 verify_model 單元測試釘住。
    msg = str(exc.value)
    assert str(probe_error) in msg
    assert "startup probe failed" in msg


def test_gemini_verify_wrapper_uses_env_key(monkeypatch):
    from dialname import stt_gemini

    monkeypatch.setenv("GEMINI_API_KEY", "env-key")
    seen = {}

    def fake_verify(*, model, api_key=None):
        seen.update(model=model, api_key=api_key)

    monkeypatch.setattr(stt_gemini, "verify_model", fake_verify)
    agi_server.verify_gemini_model("gemini-transcribe-1")

    assert seen == {"model": "gemini-transcribe-1", "api_key": "env-key"}


@pytest.mark.parametrize(("provider", "wrapper", "model"), [
    ("elevenlabs-batch", "verify_elevenlabs_model", None),
    ("openrouter", "verify_openrouter_model", "microsoft/mai-transcribe-2.5"),
    ("gemini", "verify_gemini_model", "gemini-transcribe-1"),
])
def test_batch_providers_run_startup_probe(monkeypatch, tmp_path, provider, wrapper, model):
    for env in ("ELEVENLABS_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(env, "k")
    probed = []
    for name in ("verify_elevenlabs_model", "verify_openrouter_model", "verify_gemini_model"):
        monkeypatch.setattr(agi_server, name,
                            lambda m, _name=name: probed.append((_name, m)))
    monkeypatch.setattr(agi_server, "make_stt_client", lambda provider, **kwargs: object())
    _stop_before_listen(monkeypatch)

    model_args = [] if model is None else ["--stt-model", model]
    with pytest.raises(_ReachedServer):
        agi_server.main(_server_argv(tmp_path, "--stt-provider", provider, *model_args))

    assert probed == [(wrapper, model)]


@pytest.mark.parametrize(("provider", "wrapper"), [
    ("elevenlabs-batch", "verify_elevenlabs_model"),
    ("openrouter", "verify_openrouter_model"),
    ("gemini", "verify_gemini_model"),
])
def test_batch_probe_failure_refuses_startup(monkeypatch, tmp_path, provider, wrapper):
    for env in ("ELEVENLABS_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(env, "k")
    reason = SttError(f"{provider} model probe failed: boom", status_code=503)

    def fail(model):
        raise reason

    def factory(*args, **kwargs):
        raise AssertionError("make_stt_client must not run after probe failure")

    monkeypatch.setattr(agi_server, wrapper, fail)
    monkeypatch.setattr(agi_server, "make_stt_client", factory)
    _stop_before_listen(monkeypatch)

    model_args = [] if provider == "elevenlabs-batch" else ["--stt-model", "some-model"]
    with pytest.raises(SystemExit) as exc:
        agi_server.main(_server_argv(tmp_path, "--stt-provider", provider, *model_args))

    assert str(exc.value) == f"--stt-provider {provider} startup probe failed: {reason}"


def test_openrouter_verify_wrapper_uses_env_key(monkeypatch):
    from dialname import stt_openrouter

    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    seen = {}

    def fake_verify(*, model, api_key=None):
        seen.update(model=model, api_key=api_key)

    monkeypatch.setattr(stt_openrouter, "verify_model", fake_verify)
    agi_server.verify_openrouter_model("microsoft/mai-transcribe-2.5")

    assert seen == {"model": "microsoft/mai-transcribe-2.5", "api_key": "env-key"}


def test_elevenlabs_verify_wrapper_uses_env_key(monkeypatch):
    from dialname import stt_client

    monkeypatch.setenv("ELEVENLABS_API_KEY", "env-key")
    seen = {}

    def fake_verify(*, model, api_key=None):
        seen.update(model=model, api_key=api_key)

    monkeypatch.setattr(stt_client, "verify_model", fake_verify)
    agi_server.verify_elevenlabs_model("scribe_v2")

    assert seen == {"model": "scribe_v2", "api_key": "env-key"}


def test_stt_model_help_mentions_gemini_no_default(capsys):
    with pytest.raises(SystemExit) as exc:
        agi_server.main(["--help"])

    assert exc.value.code == 0
    compact = "".join(capsys.readouterr().out.split())
    assert "gemini無預設、必填" in compact
    assert "gemini-transcribe-1" not in compact
