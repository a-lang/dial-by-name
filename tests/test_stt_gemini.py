# SPDX-License-Identifier: AGPL-3.0-or-later
"""`dialname.stt_gemini` 與 `make_stt_client` 的離線測試：不打網路、不需要 API key。

兩層分工沿用 `tests/test_stt_openrouter.py`：
- JSON wire format 用 `httpx.MockTransport`——走**真的** httpx 編碼器，驗請求形狀。
- 錯誤碼 → 例外型別用假 HTTP 物件，不需要編碼。
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys

import httpx
import pytest

from dialname.stt_client import (
    SttAuthError,
    SttError,
    SttRequestError,
    Transcript,
    make_stt_client,
)
from dialname.stt_gemini import GeminiSttClient

COMPLETED_BODY = {
    "status": "completed",
    "steps": [{"content": [{"type": "text", "text": "我要找王偉麻煩一下"}]}],
}


class FakeResp:
    def __init__(self, body, status_code=200, text=""):
        self._body = body
        self.status_code = status_code
        self.text = text

    def json(self):
        return self._body


class FakeHttp:
    def __init__(self, resp=None):
        self.calls = []
        self._resp = resp or FakeResp(COMPLETED_BODY)

    def post(self, url, headers=None, json=None):
        self.calls.append(dict(url=url, headers=headers, json=json))
        return self._resp


def test_transcribe_sends_inline_audio_json(tmp_path):
    """單一 JSON 請求：平面 inline 音訊欄位、x-goog-api-key、顯式模型與語言。"""
    wav = tmp_path / "a.wav"
    raw_audio = b"RIFF0000WAVE"
    wav.write_bytes(raw_audio)
    body = {
        "status": "completed",
        "steps": [
            {"content": [
                {"type": "audio", "data": "ignored"},
                {"type": "text", "text": "我要找"},
            ]},
            {"content": [{"type": "text", "text": "王偉"}]},
        ],
    }
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["api_key"] = request.headers.get("x-goog-api-key")
        seen["has_authorization"] = "authorization" in request.headers
        seen["content_type"] = request.headers.get("content-type", "")
        seen["body"] = request.read().decode("utf-8")
        return httpx.Response(200, json=body)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    out = GeminiSttClient(api_key="k", model="gemini-transcribe-1", http=http).transcribe(wav)

    assert isinstance(out, Transcript)
    assert out.text == "我要找王偉"
    assert out.raw == body

    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert seen["api_key"] == "k"
    assert seen["has_authorization"] is False
    assert seen["content_type"].startswith("application/json")

    payload = json.loads(seen["body"])
    # 最小集：model、input、language_codes；不送 mode／keyterms／custom_vocabulary。
    assert sorted(payload) == ["generation_config", "input", "model"]
    assert payload["model"] == "gemini-transcribe-1"
    assert payload["input"] == [{
        "type": "audio",
        "data": base64.b64encode(raw_audio).decode("ascii"),
        "mime_type": "audio/wav",
    }]
    transcription_config = payload["generation_config"]["transcription_config"]
    assert sorted(transcription_config) == ["language_codes"]
    assert transcription_config["language_codes"] == ["cmn-Hans-CN"]


def test_no_default_model_requires_explicit(tmp_path):
    """gemini 沒有預設模型：缺 model 建構即 raise（不指定會靜默落在淘汰模型上）。"""
    for bad in (None, ""):
        with pytest.raises(ValueError, match="has no default model") as exc:
            GeminiSttClient(api_key="k", model=bad, http=object())
        assert "AGI_STT_MODEL" in str(exc.value)
        assert "gemini-transcribe-1" in str(exc.value)  # fail-fast 範例

    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    http = FakeHttp()
    GeminiSttClient(api_key="k", model="gemini-transcribe-2", http=http).transcribe(wav)
    assert http.calls[0]["json"]["model"] == "gemini-transcribe-2"

    c = GeminiSttClient(api_key="k", model="gemini-transcribe-1", http=object())
    assert c.model == "gemini-transcribe-1"
    assert c.language == "cmn-Hans-CN"


def test_language_empty_omits_transcription_config(tmp_path):
    """language=None／空字串＝transcription_config 整個不送（自動偵測退路）。"""
    for lang in (None, ""):
        wav = tmp_path / "a.wav"
        wav.write_bytes(b"RIFF")
        http = FakeHttp()

        GeminiSttClient(api_key="k", model="gemini-transcribe-1",
                        language=lang, http=http).transcribe(wav)

        payload = http.calls[0]["json"]
        assert "generation_config" not in payload
        assert "transcription_config" not in json.dumps(payload)


def test_uses_env_var_when_api_key_not_passed(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-key")
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    http = FakeHttp()

    GeminiSttClient(model="gemini-transcribe-1", http=http).transcribe(wav)

    assert http.calls[0]["headers"]["x-goog-api-key"] == "env-key"


def test_response_maps_text_and_raw(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    body = {
        "status": "completed",
        "steps": [
            {"content": [{"type": "text", "text": "王偉"}]},
            {"content": [{"type": "text", "text": "業務部"}]},
        ],
    }
    out = GeminiSttClient(api_key="k", model="gemini-transcribe-1",
                          http=FakeHttp(FakeResp(body))).transcribe(wav)

    assert out.text == "王偉業務部"
    assert out.language is None
    assert out.words == []
    assert out.raw is body


def test_incomplete_status_raises_stt_error(tmp_path):
    """status != completed → SttError（不是 auth／request 錯誤）。"""
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"status": "failed", "steps": []})

    with pytest.raises(SttError) as exc:
        GeminiSttClient(api_key="k", model="gemini-transcribe-1",
                        http=FakeHttp(resp)).transcribe(wav)

    assert not isinstance(exc.value, (SttAuthError, SttRequestError))
    assert "failed" in str(exc.value)


def test_401_raises_auth_error_with_key_hint(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"error": "invalid key"}, status_code=401, text='{"error":"invalid key"}')
    c = GeminiSttClient(api_key="bad", model="gemini-transcribe-1", http=FakeHttp(resp))

    with pytest.raises(SttAuthError) as exc:
        c.transcribe(wav)

    msg = str(exc.value)
    assert "GEMINI_API_KEY" in msg
    assert "do not retry" in msg
    assert exc.value.status_code == 401
    assert isinstance(exc.value, SttError)


def test_403_is_auth_error(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"error": "forbidden"}, status_code=403, text='{"error":"forbidden"}')

    with pytest.raises(SttAuthError) as exc:
        GeminiSttClient(api_key="k", model="gemini-transcribe-1",
                        http=FakeHttp(resp)).transcribe(wav)

    assert exc.value.status_code == 403
    assert "GEMINI_API_KEY" in str(exc.value)


def test_400_raises_request_error(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"error": "unsupported param"}, status_code=400, text="unsupported param")
    c = GeminiSttClient(api_key="k", model="gemini-transcribe-1", http=FakeHttp(resp))

    with pytest.raises(SttRequestError) as exc:
        c.transcribe(wav)

    assert exc.value.status_code == 400
    assert "unsupported param" in str(exc.value)


def test_500_keeps_body_snippet(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    c = GeminiSttClient(api_key="k", model="gemini-transcribe-1",
                        http=FakeHttp(FakeResp({}, status_code=500,
                                               text="upstream boom")))

    with pytest.raises(SttError) as exc:
        c.transcribe(wav)

    assert not isinstance(exc.value, (SttAuthError, SttRequestError))
    assert "upstream boom" in str(exc.value)


def test_httpx_not_imported_when_http_injected():
    """`http=` 注入時不得 import httpx（與 `stt_client` 同款的 lazy import）。"""
    code = (
        "import sys; from dialname.stt_gemini import GeminiSttClient;"
        "GeminiSttClient(api_key='k', model='gemini-transcribe-1', http=object());"
        "print('httpx' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


# --------------------------------------------------------------------------- #
# make_stt_client：provider → client
# --------------------------------------------------------------------------- #
def test_factory_gemini_requires_model():
    with pytest.raises(ValueError, match="has no default model"):
        make_stt_client("gemini", http=object())


def test_factory_builds_gemini_with_model():
    c = make_stt_client("gemini", model="gemini-transcribe-2", http=object())

    assert isinstance(c, GeminiSttClient)
    assert c.model == "gemini-transcribe-2"


def test_factory_gemini_ignores_keyterms_with_warning(tmp_path, capsys):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    http = FakeHttp()
    c = make_stt_client("gemini", model="gemini-transcribe-1",
                        keyterms=["王偉", "業務部"], http=http)
    c.transcribe(wav)

    payload = http.calls[0]["json"]
    assert "keyterms" not in payload
    assert "custom_vocabulary" not in payload
    assert "do not support keyterms" in capsys.readouterr().err


def test_factory_unknown_provider_names_valid_values():
    with pytest.raises(ValueError) as exc:
        make_stt_client("whisper")

    msg = str(exc.value)
    assert "whisper" in msg
    assert "elevenlabs" in msg and "openrouter" in msg and "gemini" in msg
