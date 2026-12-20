# SPDX-License-Identifier: AGPL-3.0-or-later
"""`dialname.stt_client` 的離線測試：不打網路、不需要 API key。

兩層分工：
- multipart 上傳用 `httpx.MockTransport`——走**真的** httpx 編碼器，驗 wire format。
  假 http 只驗得到「我們傳了什麼」，驗不出 httpx 收不收（`data` 傳 list of tuples
  就是這樣溜過去的）。
- 錯誤碼 → 例外型別用假 HTTP 物件，不需要編碼。
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import wave

import httpx
import pytest

from dialname.stt_client import (
    SttAuthError,
    SttClient,
    SttError,
    SttRequestError,
    Transcript,
    verify_model,
)


class FakeResp:
    def __init__(self, body, status_code=200, text=""):
        self._body = body
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        pass

    def json(self):
        return self._body


class FakeHttp:
    def __init__(self, resp=None):
        self.calls = []
        self._resp = resp or FakeResp({"text": "我要找王偉麻煩一下", "language_code": "zho",
                                       "words": []})

    def post(self, url, headers=None, files=None, data=None):
        self.calls.append(dict(url=url, headers=headers, files=files, data=data))
        return self._resp


def _multipart_fields(content_type: str, body: str) -> list[tuple[str, str]]:
    """把 multipart body 拆成 (name, value)。只給測試用；拆不動就讓斷言紅。"""
    boundary = content_type.split("boundary=", 1)[1]
    fields = []
    for chunk in body.split("--" + boundary)[1:-1]:
        head, _, value = chunk.partition("\r\n\r\n")
        match = re.search(r'name="([^"]+)"', head)
        if match:
            fields.append((match.group(1), value.rstrip("\r\n")))
    return fields


def test_transcribe_sends_expected_multipart(tmp_path):
    """用 MockTransport 走真 httpx 編碼：驗 wire format，不驗我們傳了什麼。

    `data` 必須是 Mapping；傳 list of tuples 會被 httpx 當成 raw body 而 TypeError
    （2026-11-13 實機踩到，假 http 完全看不到）。
    """
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF0000WAVE")
    seen = {}

    def handler(request):
        seen["content_type"] = request.headers.get("content-type", "")
        seen["api_key"] = request.headers.get("xi-api-key")
        seen["body"] = request.read().decode("utf-8", "replace")
        return httpx.Response(200, json={"text": "我要找王偉麻煩一下", "language_code": "zho"})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    c = SttClient(api_key="k", keyterms=["王偉", "汪偉"], http=http)

    out = c.transcribe(wav)

    assert isinstance(out, Transcript)
    assert out.text == "我要找王偉麻煩一下"
    assert out.language == "zho"
    assert seen["content_type"].startswith("multipart/form-data")
    assert seen["api_key"] == "k"

    fields = _multipart_fields(seen["content_type"], seen["body"])
    names = [name for name, _ in fields]
    single = dict(fields)
    assert single["model_id"] == "scribe_v2"
    assert single["language_code"] == "zh"
    assert single["tag_audio_events"] == "false"
    assert single["num_speakers"] == "1"
    # keyterms 是重複的同名 part（multipart 陣列），不是逗號串或 JSON
    assert names.count("keyterms") == 2
    assert [v for name, v in fields if name == "keyterms"] == ["王偉", "汪偉"]
    assert single["file"] == "RIFF0000WAVE"
    assert 'filename="a.wav"' in seen["body"]


def test_uses_env_var_when_api_key_not_passed(tmp_path, monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "env-key")
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    http = FakeHttp()

    SttClient(http=http).transcribe(wav)

    assert http.calls[0]["headers"]["xi-api-key"] == "env-key"


def test_response_maps_words_and_raw(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    body = {"text": "王偉", "language_code": "zho", "words": [{"text": "王偉", "start": 0.1}]}
    out = SttClient(api_key="k", http=FakeHttp(FakeResp(body))).transcribe(wav)

    assert out.words == [{"text": "王偉", "start": 0.1}]
    assert out.raw is body


def test_401_raises_auth_error_with_key_hint(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"detail": "invalid api key"}, status_code=401, text='{"detail":"invalid api key"}')
    c = SttClient(api_key="bad", http=FakeHttp(resp))

    with pytest.raises(SttAuthError) as exc:
        c.transcribe(wav)

    msg = str(exc.value)
    assert "ELEVENLABS_API_KEY" in msg
    assert "do not retry" in msg
    assert exc.value.status_code == 401
    assert isinstance(exc.value, SttError)


def test_422_raises_request_error_with_multipart_hint(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"detail": "unprocessable"}, status_code=422, text='{"detail":"unprocessable"}')
    c = SttClient(api_key="k", keyterms=["王偉"], http=FakeHttp(resp))

    with pytest.raises(SttRequestError) as exc:
        c.transcribe(wav)

    msg = str(exc.value)
    assert "multipart" in msg
    assert "keyterms" in msg
    assert exc.value.status_code == 422


def test_500_keeps_body_snippet(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    c = SttClient(api_key="k", http=FakeHttp(FakeResp({}, status_code=500, text="upstream boom")))

    with pytest.raises(SttError) as exc:
        c.transcribe(wav)

    assert not isinstance(exc.value, (SttAuthError, SttRequestError))
    assert "upstream boom" in str(exc.value)


def test_httpx_not_imported_when_http_injected():
    """`http=` 注入時不得 import httpx（計畫 A2：只有真要打 API 才 lazy import）。"""
    code = (
        "import sys; from dialname.stt_client import SttClient;"
        "SttClient(api_key='k', http=object());"
        "print('httpx' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


# --------------------------------------------------------------------------- #
# verify_model：啟動探測（POST /v1/speech-to-text，xi-api-key，靜音 WAV）
#   GET /v1/models 只回 TTS 模型、不含 scribe，mock 必須反映真實 API。
# --------------------------------------------------------------------------- #
def _multipart_bytes_fields(content_type: str, body: bytes) -> list[tuple[str, bytes]]:
    """把 multipart body 拆成 (name, bytes)；給二進位音檔欄位用。"""
    boundary = content_type.split("boundary=", 1)[1].encode()
    fields = []
    for chunk in body.split(b"--" + boundary)[1:-1]:
        head, _, value = chunk.partition(b"\r\n\r\n")
        match = re.search(rb'name="([^"]+)"', head)
        if match:
            fields.append((match.group(1).decode(), value.rstrip(b"\r\n")))
    return fields


def _probe_handler(seen, *, status=200, text="", json_body=None):
    def handler(request):
        raw = request.read()
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["api_key"] = request.headers.get("xi-api-key")
        seen["has_authorization"] = "authorization" in request.headers
        seen["content_type"] = request.headers.get("content-type", "")
        seen["body"] = raw
        seen["body_text"] = raw.decode("latin-1")
        if json_body is not None:
            return httpx.Response(status, json=json_body)
        return httpx.Response(status, text=text)

    return handler


def test_verify_model_200_posts_silent_wav_and_default_model():
    seen = {}
    http = httpx.Client(transport=httpx.MockTransport(
        _probe_handler(seen, json_body={"text": ""})))

    assert verify_model(api_key="k", http=http) is None

    assert seen["method"] == "POST"
    assert seen["url"] == "https://api.elevenlabs.io/v1/speech-to-text"
    assert seen["api_key"] == "k"
    assert seen["has_authorization"] is False
    assert seen["content_type"].startswith("multipart/form-data")
    assert 'filename="probe.wav"' in seen["body_text"]
    assert "audio/wav" in seen["body_text"]

    fields = dict(_multipart_bytes_fields(seen["content_type"], seen["body"]))
    assert fields["model_id"] == b"scribe_v2"
    wav_bytes = fields["file"]
    assert wav_bytes.startswith(b"RIFF")
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() == 8000
        assert w.getnframes() == 1600          # 200ms @ 8kHz
        assert w.getnframes() / w.getframerate() >= 0.1
        assert w.readframes(w.getnframes()) == b"\x00\x00" * 1600


@pytest.mark.parametrize("model", [None, "", "   "])
def test_verify_model_empty_model_falls_back_to_default(model):
    seen = {}
    http = httpx.Client(transport=httpx.MockTransport(
        _probe_handler(seen, json_body={})))

    verify_model(model, api_key="k", http=http)

    fields = dict(_multipart_bytes_fields(seen["content_type"], seen["body"]))
    assert fields["model_id"] == b"scribe_v2"


def test_verify_model_uses_passed_model():
    seen = {}
    http = httpx.Client(transport=httpx.MockTransport(
        _probe_handler(seen, json_body={})))

    verify_model("scribe_v1", api_key="k", http=http)

    fields = dict(_multipart_bytes_fields(seen["content_type"], seen["body"]))
    assert fields["model_id"] == b"scribe_v1"


def test_verify_model_uses_env_key_when_api_key_not_passed(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "env-key")
    seen = {}
    http = httpx.Client(transport=httpx.MockTransport(
        _probe_handler(seen, json_body={})))

    verify_model(http=http)

    assert seen["api_key"] == "env-key"


@pytest.mark.parametrize("status", [401, 403])
def test_verify_model_auth_errors_name_the_key(status):
    seen = {}
    http = httpx.Client(transport=httpx.MockTransport(
        _probe_handler(seen, status=status, text='{"detail":"invalid api key"}')))

    with pytest.raises(SttAuthError) as exc:
        verify_model(api_key="bad", http=http)

    assert exc.value.status_code == status
    msg = str(exc.value)
    assert "ELEVENLABS_API_KEY" in msg
    assert ".env" in msg
    assert "do not retry" in msg


@pytest.mark.parametrize("status", [400, 422])
def test_verify_model_4xx_model_error_is_invalid_model(status):
    body = '{"detail":{"status":"invalid_model_id","message":"model not found: missing_model"}}'
    seen = {}
    http = httpx.Client(transport=httpx.MockTransport(
        _probe_handler(seen, status=status, text=body)))

    with pytest.raises(SttError) as exc:
        verify_model("missing_model", api_key="k", http=http)

    assert not isinstance(exc.value, SttAuthError)
    assert exc.value.status_code == status
    msg = str(exc.value)
    assert "missing_model" in msg
    assert "AGI_STT_MODEL" in msg
    assert ".env" in msg
    assert "scribe_v2" in msg


def test_verify_model_4xx_without_model_mention_is_unexpected():
    seen = {}
    http = httpx.Client(transport=httpx.MockTransport(
        _probe_handler(seen, status=400, text='{"detail":"unsupported audio format"}')))

    with pytest.raises(SttError) as exc:
        verify_model(api_key="k", http=http)

    assert not isinstance(exc.value, (SttAuthError, SttRequestError))
    assert exc.value.status_code == 400
    msg = str(exc.value)
    assert "unexpected response" in msg
    assert "unsupported audio format" in msg
    assert "AGI_STT_MODEL" not in msg


def test_verify_model_500_is_unexpected_with_body_snippet():
    seen = {}
    http = httpx.Client(transport=httpx.MockTransport(
        _probe_handler(seen, status=500, text="upstream boom")))

    with pytest.raises(SttError) as exc:
        verify_model(api_key="k", http=http)

    assert not isinstance(exc.value, (SttAuthError, SttRequestError))
    msg = str(exc.value)
    assert "unexpected response" in msg
    assert "upstream boom" in msg


def test_verify_model_connection_error_is_network_problem():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SttError) as exc:
        verify_model(api_key="k", http=http)

    assert not isinstance(exc.value, SttAuthError)
    msg = str(exc.value)
    assert "network error" in msg
    assert "connectivity" in msg
    assert "https://api.elevenlabs.io" in msg


def test_verify_model_probes_once_no_retry():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(500, text="boom")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SttError):
        verify_model(api_key="k", http=http)

    assert len(calls) == 1


def test_verify_model_httpx_not_imported_when_http_injected():
    code = (
        "import sys; from types import SimpleNamespace;"
        "from dialname.stt_client import verify_model;"
        "h = SimpleNamespace(post=lambda *a, **k: SimpleNamespace(status_code=200));"
        "verify_model(api_key='k', http=h);"
        "print('httpx' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
