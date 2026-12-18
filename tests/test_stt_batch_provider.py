# SPDX-License-Identifier: AGPL-3.0-or-later
"""`stt_batch.py` 的 provider 切換：CLI 參數 → 工廠呼叫與 key 檢查。

全部離線：工廠被 monkeypatch，不建真的 client、不打網路。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

import stt_batch


class FakeClient:
    def __init__(self, api_key="k", text="我要找王偉"):
        self.api_key = api_key
        self.text = text

    def transcribe(self, path):
        return SimpleNamespace(text=self.text, language=None)


def _wav(tmp_path) -> Path:
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    return wav


def test_openrouter_missing_key_message(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    with pytest.raises(SystemExit) as exc:
        stt_batch.main(["--audio", str(_wav(tmp_path)), "--stt-provider", "openrouter",
                        "--stt-model", "m/x"])

    msg = str(exc.value)
    assert "OPENROUTER_API_KEY" in msg
    assert "ELEVENLABS_API_KEY" not in msg


def test_openrouter_missing_model_message(tmp_path, monkeypatch):
    """openrouter 沒有預設模型：沒給 --stt-model 要講清楚，不是靜默落淘汰模型。"""
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")

    with pytest.raises(ValueError, match="has no default model"):
        stt_batch.main(["--audio", str(_wav(tmp_path)), "--stt-provider", "openrouter"])


def test_elevenlabs_missing_key_message(tmp_path, monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)

    with pytest.raises(SystemExit) as exc:
        stt_batch.main(["--audio", str(_wav(tmp_path))])

    assert "ELEVENLABS_API_KEY" in str(exc.value)


def test_provider_and_model_forwarded_to_factory(tmp_path, monkeypatch, capsys):
    seen = {}

    def factory(provider, **kwargs):
        seen.update(provider=provider, **kwargs)
        return FakeClient()

    monkeypatch.setattr(stt_batch, "make_stt_client", factory)
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")

    code = stt_batch.main(["--audio", str(_wav(tmp_path)), "--stt-provider", "openrouter",
                           "--stt-model", "cohere/transcribe-2"])

    assert code == 0
    assert seen == {"provider": "openrouter", "model": "cohere/transcribe-2", "keyterms": []}
    assert "我要找王偉" in capsys.readouterr().out


def test_default_provider_is_elevenlabs(tmp_path, monkeypatch):
    seen = {}

    def factory(provider, **kwargs):
        seen.update(provider=provider, **kwargs)
        return FakeClient()

    monkeypatch.setattr(stt_batch, "make_stt_client", factory)

    stt_batch.main(["--audio", str(_wav(tmp_path))])

    assert seen["provider"] == "elevenlabs"
    assert seen["model"] is None


def test_gemini_missing_key_message(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "k")

    with pytest.raises(SystemExit) as exc:
        stt_batch.main(["--audio", str(_wav(tmp_path)), "--stt-provider", "gemini",
                        "--stt-model", "gemini-transcribe-1"])

    msg = str(exc.value)
    assert "GEMINI_API_KEY" in msg
    assert "ELEVENLABS_API_KEY" not in msg


def test_gemini_missing_model_message(tmp_path, monkeypatch):
    """gemini 沒有預設模型：沒給 --stt-model 要講清楚，不是靜默落淘汰模型。"""
    monkeypatch.setenv("GEMINI_API_KEY", "k")

    with pytest.raises(ValueError, match="has no default model"):
        stt_batch.main(["--audio", str(_wav(tmp_path)), "--stt-provider", "gemini"])


def test_help_mentions_gemini_and_no_default_model(capsys):
    with pytest.raises(SystemExit) as exc:
        stt_batch.main(["--help"])

    assert exc.value.code == 0
    compact = "".join(capsys.readouterr().out.split())
    assert "elevenlabs,openrouter,gemini" in compact
    assert "gemini:無預設、必填" in compact
    assert "gemini:預設" not in compact
