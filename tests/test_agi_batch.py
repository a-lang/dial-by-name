# SPDX-License-Identifier: AGPL-3.0-or-later
"""批次 STT 的兩相協議：`start` 只登記、`result` 整檔轉錄 → 決策 → 清檔。

串流版回歸在 `test_agi_realtime.py`／`test_agi_server.py`（不改一行）；這裡只驗
批次路徑（不開 WS）與 `agi_server` 的啟動驗證。全部離線：假 STT client，不需要 key。
"""

from __future__ import annotations

import io
import json
import threading
import time
from pathlib import Path

import pytest

import agi_server
from dialname.agi import AgiSession, handle_result, handle_start, run_session
from dialname.core import load_directory
from dialname.stt_client import SttAuthError, SttError, Transcript
from dialname.turns import TurnManager

ROOT = Path(__file__).resolve().parents[1]
CALL_ID = "1700000000.1"


@pytest.fixture(scope="module")
def directory():
    return load_directory(ROOT / "data" / "people.json")


class FakeBatch:
    """批次 client 的替身：回固定文字或拋指定例外，並記錄被轉錄的路徑。"""

    model = "fake-model"

    def __init__(self, text: str = "王小明", error: Exception | None = None):
        self.text = text
        self.error = error
        self.calls: list[Path] = []

    def transcribe(self, path) -> Transcript:
        self.calls.append(Path(path))
        if self.error is not None:
            raise self.error
        return Transcript(text=self.text, language="zh")


def _no_ws():
    raise AssertionError("批次模式不該連 Realtime WS")


def _write(path: Path) -> Path:
    path.write_bytes(b"RIFF")
    return path


def _batch(tmp_path, directory, stt, *, seq=1, attempt=1, prev="", manager=None,
           start=True):
    manager = manager or TurnManager(_no_ws)
    side, record = tmp_path / f"rec-{seq}-in.wav", tmp_path / f"rec-{seq}.wav"
    _write(side)
    _write(record)
    if start:
        assert handle_start(side, CALL_ID, seq, manager=manager, stream=False) is None
    result = handle_result(record, CALL_ID, seq, attempt, prev, manager=manager,
                           directory=directory, log_dir=tmp_path / "logs",
                           stt=stt, stt_provider="openrouter",
                           stt_model="cohere/transcribe-2")
    return result, side, record, manager


def _logs(tmp_path: Path) -> list[dict]:
    return [json.loads(line) for f in sorted((tmp_path / "logs").glob("*.jsonl"))
            for line in f.read_text(encoding="utf-8").splitlines()]


def _drive(handlers, env: dict[str, str], *, responses: int = 6) -> str:
    payload = "".join(f"{key}: {value}\n" for key, value in env.items()) + "\n"
    rfile = io.BytesIO(payload.encode() + b"200 result=1\n" * responses)
    wfile = io.BytesIO()
    run_session(AgiSession(rfile, wfile), handlers=handlers)
    return wfile.getvalue().decode()


# --------------------------------------------------------------------------- #
# 兩相：start 登記不連 WS；result 轉錄 → 六個 DBN_* → 清檔
# --------------------------------------------------------------------------- #
def test_batch_start_registers_without_opening_ws(tmp_path):
    """`stream=False`：只登記 session；沒有 worker，就不會呼叫 connector。"""
    manager = TurnManager(_no_ws)
    side = tmp_path / "rec-1-in.wav"
    _write(side)

    assert handle_start(side, CALL_ID, 1, manager=manager, stream=False) is None
    time.sleep(0.1)                       # 串流版會在這段時間內連 WS
    assert manager.active() == 1

    session = manager.claim(CALL_ID, 1)
    assert session is not None and session.thread is None
    manager.finish(session)


def test_batch_result_transcribes_decides_and_cleans_up(tmp_path, directory):
    stt = FakeBatch("王小明")

    result, side, record, manager = _batch(tmp_path, directory, stt)

    assert result["action"] == "route"
    assert result["target"] == "2102"
    assert set(result) == {"action", "target", "dept", "speech", "reason", "cands"}
    assert stt.calls == [record]          # 轉錄的是 Record 主檔
    assert not side.exists() and not record.exists()
    assert manager.active() == 0

    rows = _logs(tmp_path)
    assert len(rows) == 1                  # 每輪只寫一筆
    row = rows[0]
    assert row["call_id"] == CALL_ID and row["seq"] == 1 and row["attempt"] == 1
    assert row["wav"] == str(record)
    assert row["stt"]["text"] == "王小明"
    assert row["stt"]["provider"] == "openrouter"
    assert row["stt"]["model"] == "cohere/transcribe-2"
    assert row["stt_status"] == "ok"
    assert row["decision"]["action"] == "route"
    assert row["candidates"] == [{"pid": "u003", "score": 1.0}]
    assert "stream" not in row             # 批次沒有串流，不謊報 stream.status


def test_make_current_batch_wires_both_phases(tmp_path, directory):
    manager = TurnManager(_no_ws)
    stt = FakeBatch("王小明")
    current = agi_server.make_current(directory, manager=manager, log_dir=tmp_path / "logs",
                                      stt=stt, stt_provider="elevenlabs-batch",
                                      stt_model="scribe_v2")
    side, record = _write(tmp_path / "rec-1-in.wav"), _write(tmp_path / "rec-1.wav")

    start_out = _drive(current.handlers, {
        "agi_arg_1": "start", "agi_arg_2": str(side),
        "agi_arg_3": CALL_ID, "agi_arg_4": "1",
    })
    assert start_out == ""                 # start 仍然不設任何通道變數

    result_out = _drive(current.handlers, {
        "agi_arg_1": "result", "agi_arg_2": str(record), "agi_arg_3": CALL_ID,
        "agi_arg_4": "1", "agi_arg_5": "1", "agi_arg_6": "",
    })
    lines = [line for line in result_out.splitlines() if line.startswith("SET VARIABLE")]
    assert len(lines) == 6
    assert 'SET VARIABLE DBN_ACTION "route"' in lines
    assert 'SET VARIABLE DBN_TARGET "2102"' in lines

    row = _logs(tmp_path)[-1]
    assert row["stt"]["provider"] == "elevenlabs-batch"
    assert row["stt"]["model"] == "scribe_v2"


def test_streaming_record_declares_realtime_provider(tmp_path, directory):
    """串流路徑（預設）的逐輪記錄也補上 provider／model——兩條路徑同一個 schema。"""
    from dialname.agi import REALTIME_MODEL_ID

    class FakeSession:
        stub = False
        status = "ok"
        open_ms = 12
        commit_ms = 40
        frames = 10
        partials = 1
        last_partial = "王"
        text = "王小明"
        error = None
        detail = ""
        side_wav = tmp_path / "rec-1-in.wav"

        def __init__(self):
            self.final = threading.Event()
            self.final.set()

    class OneSession:
        def __init__(self, session):
            self.session = session

        def claim(self, call_id, seq):
            return self.session

        def finish(self, session):
            pass

    record = _write(tmp_path / "rec-1.wav")
    result = handle_result(record, CALL_ID, 1, 1, "", manager=OneSession(FakeSession()),
                           directory=directory, log_dir=tmp_path / "logs")

    assert result["action"] == "route"
    row = _logs(tmp_path)[-1]
    assert row["stt"]["provider"] == "elevenlabs-realtime"
    assert row["stt"]["model"] == REALTIME_MODEL_ID
    assert row["stream"]["status"] == "ok"


# --------------------------------------------------------------------------- #
# 失敗語意：沿用 handle_turn 的既有契約（不另外寫一份）
# --------------------------------------------------------------------------- #
def test_batch_auth_error_falls_back(tmp_path, directory):
    stt = FakeBatch(error=SttAuthError("bad key", status_code=401))

    result, _, record, _ = _batch(tmp_path, directory, stt)

    assert result["action"] == "fallback"
    assert result["speech"] == []
    assert result["reason"] == "stt-auth"
    assert not record.exists()
    assert _logs(tmp_path)[-1]["stt_status"] == "401"


@pytest.mark.parametrize("error,status", [
    (SttError("HTTP 404", status_code=404), "404"),
    (SttError("HTTP 500", status_code=500), "500"),
    (OSError("network down"), "OSError"),
])
def test_batch_stt_or_io_error_falls_back(
        tmp_path, directory, error, status):
    stt = FakeBatch(error=error)

    result, _, _, _ = _batch(tmp_path, directory, stt)

    assert result["action"] == "fallback"
    assert result["speech"] == []
    assert result["reason"] == "stt-error"
    assert _logs(tmp_path)[-1]["stt_status"] == status


def test_batch_empty_transcript_retries(tmp_path, directory):
    stt = FakeBatch("   ")

    result, _, _, _ = _batch(tmp_path, directory, stt)

    assert result["action"] == "retry"
    assert result["reason"] == "stt-empty"
    assert _logs(tmp_path)[-1]["stt_status"] == "empty"


def test_batch_without_session_falls_back_and_deletes_wav(tmp_path, directory):
    """服務重啟／start 崩潰：session 不在，result 仍要刪手上的 Record 檔。"""
    stt = FakeBatch()

    result, _, record, _ = _batch(tmp_path, directory, stt, start=False)

    assert result["action"] == "fallback"
    assert result["reason"] == "result-no-session"
    assert stt.calls == []                     # 沒有登記就不該轉錄
    assert not record.exists()
    assert _logs(tmp_path)[-1]["stt_status"] == "no-session"


def test_batch_gate_full_stub_falls_back(tmp_path, directory):
    stt = FakeBatch()
    manager = TurnManager(_no_ws, max_sessions=0)

    result, side, record, _ = _batch(tmp_path, directory, stt, manager=manager)

    assert result["action"] == "fallback"
    assert result["reason"] == "session-stub"
    assert stt.calls == []
    assert not side.exists() and not record.exists()


# --------------------------------------------------------------------------- #
# 啟動驗證：fail fast，預設路徑不加任何新檢查
# --------------------------------------------------------------------------- #
class ReachedServer(RuntimeError):
    pass


class _NoSweeper:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass

    def stop(self):
        pass


def _stop_before_listen(monkeypatch) -> None:
    monkeypatch.setattr(agi_server, "Sweeper", _NoSweeper)
    monkeypatch.setattr(agi_server, "make_server", lambda *a, **k: (_raise_reached()))
    monkeypatch.setattr(agi_server.signal, "signal", lambda *a, **k: None)


def _raise_reached():
    raise ReachedServer()


def _argv(tmp_path, *extra: str) -> list[str]:
    return ["--directory", str(ROOT / "data" / "people.json"),
            "--logs", str(tmp_path / "logs"), "--health", str(tmp_path / "health.json"),
            *extra]


def test_invalid_provider_lists_valid_values(capsys):
    with pytest.raises(SystemExit):
        agi_server.main(["--stt-provider", "bogus"])
    err = capsys.readouterr().err
    for name in ("elevenlabs-realtime", "elevenlabs-batch", "openrouter"):
        assert name in err


def test_stt_model_with_realtime_is_rejected(capsys, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")

    with pytest.raises(SystemExit):
        agi_server.main(["--stt-model", "scribe_v2"])
    assert "--stt-model" in capsys.readouterr().err


@pytest.mark.parametrize("provider,missing,other", [
    ("elevenlabs-batch", "ELEVENLABS_API_KEY", "OPENROUTER_API_KEY"),
    ("openrouter", "OPENROUTER_API_KEY", "ELEVENLABS_API_KEY"),
])
def test_batch_provider_requires_its_key(monkeypatch, provider, missing, other):
    monkeypatch.delenv(missing, raising=False)
    monkeypatch.setenv(other, "k")              # 只准報缺的那一個

    with pytest.raises(SystemExit) as exc:
        agi_server.main(["--stt-provider", provider])

    assert missing in str(exc.value)
    assert other not in str(exc.value)


def test_openrouter_requires_stt_model(monkeypatch):
    """openrouter 沒有預設模型：key 齊了但沒給 model → 拒絕啟動（不靜默落淘汰模型）。"""
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

    with pytest.raises(SystemExit) as exc:
        agi_server.main(["--stt-provider", "openrouter"])

    msg = str(exc.value)
    assert "AGI_STT_MODEL" in msg
    assert "microsoft/mai-transcribe-2.5" in msg


def test_realtime_default_needs_no_new_keys(monkeypatch, tmp_path):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    def bomb(*args, **kwargs):
        raise AssertionError("預設（Realtime）不建批次 client")

    monkeypatch.setattr(agi_server, "make_stt_client", bomb)
    _stop_before_listen(monkeypatch)

    with pytest.raises(ReachedServer):
        agi_server.main(_argv(tmp_path))


@pytest.mark.parametrize("cli_provider,factory_provider", [
    ("elevenlabs-batch", "elevenlabs"),
    ("openrouter", "openrouter"),
])
def test_batch_provider_builds_one_shared_client(monkeypatch, tmp_path,
                                                 cli_provider, factory_provider):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    seen = []

    def factory(provider, **kwargs):
        seen.append((provider, kwargs))
        return FakeBatch()

    monkeypatch.setattr(agi_server, "make_stt_client", factory)
    monkeypatch.setattr(agi_server, "verify_elevenlabs_model", lambda model: None)
    monkeypatch.setattr(agi_server, "verify_openrouter_model", lambda model: None)
    _stop_before_listen(monkeypatch)

    with pytest.raises(ReachedServer):
        agi_server.main(_argv(tmp_path, "--stt-provider", cli_provider,
                              "--stt-model", "some-model"))

    assert seen == [(factory_provider, {"model": "some-model",
                                        "timeout": agi_server.BATCH_STT_TIMEOUT})]
