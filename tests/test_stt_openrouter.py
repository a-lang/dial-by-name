# SPDX-License-Identifier: AGPL-3.0-or-later
"""`dialname.stt_openrouter` 與 `make_stt_client` 的離線測試：不打網路、不需要 API key。

兩層分工沿用 `tests/test_stt_client.py`：
- multipart 上傳用 `httpx.MockTransport`——走**真的** httpx 編碼器，驗 wire format。
- 錯誤碼 → 例外型別用假 HTTP 物件，不需要編碼。
"""

from __future__ import annotations

import re
import subprocess
import sys

import httpx
import pytest

from dialname.stt_client import (
    SttAuthError,
    SttClient,
    SttError,
    SttRequestError,
    Transcript,
    make_stt_client,
)
from dialname.stt_openrouter import OpenRouterSttClient, verify_model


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
        self._resp = resp or FakeResp({"text": "我要找王偉麻煩一下"})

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


def test_transcribe_sends_minimal_multipart(tmp_path):
    """multipart 只有 file、model 與 language 三個欄位；keyterms／response_format 不送。"""
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF0000WAVE")
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["content_type"] = request.headers.get("content-type", "")
        seen["authorization"] = request.headers.get("authorization")
        seen["has_xi_api_key"] = "xi-api-key" in request.headers
        seen["body"] = request.read().decode("utf-8", "replace")
        return httpx.Response(200, json={"text": "我要找王偉麻煩一下", "usage": {}})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    out = OpenRouterSttClient(api_key="k", model="m/x", http=http).transcribe(wav)

    assert isinstance(out, Transcript)
    assert out.text == "我要找王偉麻煩一下"
    assert seen["url"] == "https://openrouter.ai/api/v1/audio/transcriptions"
    assert seen["authorization"] == "Bearer k"
    assert seen["has_xi_api_key"] is False
    assert seen["content_type"].startswith("multipart/form-data")

    fields = _multipart_fields(seen["content_type"], seen["body"])
    names = [name for name, _ in fields]
    single = dict(fields)
    # 最小集＋language=zh：keyterms／response_format 一律不送（模型不支援就 400）。
    assert sorted(names) == ["file", "language", "model"]
    assert single["model"] == "m/x"
    assert single["language"] == "zh"
    assert single["file"] == "RIFF0000WAVE"
    assert 'filename="a.wav"' in seen["body"]


def test_language_empty_omits_field(tmp_path):
    """language=None／空字串＝不送：換到不吃 language 欄位的模型時的退路。"""
    for lang in (None, ""):
        wav = tmp_path / "a.wav"
        wav.write_bytes(b"RIFF")
        seen = {}

        def handler(request):
            seen["content_type"] = request.headers.get("content-type", "")
            seen["body"] = request.read().decode("utf-8", "replace")
            return httpx.Response(200, json={"text": "王偉"})

        http = httpx.Client(transport=httpx.MockTransport(handler))
        OpenRouterSttClient(api_key="k", model="m/x", language=lang, http=http).transcribe(wav)

        fields = _multipart_fields(seen["content_type"], seen["body"])
        assert sorted(name for name, _ in fields) == ["file", "model"]


def test_no_default_model_requires_explicit():
    """openrouter 沒有預設模型：缺 model 建構即 raise（不指定會靜默落在淘汰模型上）。"""
    for bad in (None, ""):
        with pytest.raises(ValueError, match="has no default model"):
            OpenRouterSttClient(api_key="k", model=bad, http=object())
    # language 預設 zh：與 stt_realtime（language_code=zh）、stt_client（language="zh"）同值。
    c = OpenRouterSttClient(api_key="k", model="microsoft/mai-transcribe-2.5", http=object())
    assert c.model == "microsoft/mai-transcribe-2.5"
    assert c.language == "zh"

def test_uses_env_var_when_api_key_not_passed(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    http = FakeHttp()

    OpenRouterSttClient(model="m/x", http=http).transcribe(wav)

    assert http.calls[0]["headers"]["Authorization"] == "Bearer env-key"


def test_response_maps_text_and_raw(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    body = {"text": "王偉", "usage": {"seconds": 1.2}}
    out = OpenRouterSttClient(api_key="k", model="m/x", http=FakeHttp(FakeResp(body))).transcribe(wav)

    assert out.text == "王偉"
    assert out.language is None
    assert out.words == []
    assert out.raw is body


def test_401_raises_auth_error_with_key_hint(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"error": "invalid key"}, status_code=401, text='{"error":"invalid key"}')
    c = OpenRouterSttClient(api_key="bad", model="m/x", http=FakeHttp(resp))

    with pytest.raises(SttAuthError) as exc:
        c.transcribe(wav)

    msg = str(exc.value)
    assert "OPENROUTER_API_KEY" in msg
    assert "do not retry" in msg
    assert exc.value.status_code == 401
    assert isinstance(exc.value, SttError)


def test_403_is_auth_error(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"error": "forbidden"}, status_code=403, text='{"error":"forbidden"}')

    with pytest.raises(SttAuthError) as exc:
        OpenRouterSttClient(api_key="k", model="m/x", http=FakeHttp(resp)).transcribe(wav)

    assert exc.value.status_code == 403
    assert "OPENROUTER_API_KEY" in str(exc.value)


def test_400_raises_request_error(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    resp = FakeResp({"error": "unsupported param"}, status_code=400, text="unsupported param")
    c = OpenRouterSttClient(api_key="k", model="m/x", http=FakeHttp(resp))

    with pytest.raises(SttRequestError) as exc:
        c.transcribe(wav)

    assert exc.value.status_code == 400
    assert "unsupported param" in str(exc.value)


def test_500_keeps_body_snippet(tmp_path):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    c = OpenRouterSttClient(api_key="k", model="m/x", http=FakeHttp(FakeResp({}, status_code=500,
                                                               text="upstream boom")))

    with pytest.raises(SttError) as exc:
        c.transcribe(wav)

    assert not isinstance(exc.value, (SttAuthError, SttRequestError))
    assert "upstream boom" in str(exc.value)


def test_httpx_not_imported_when_http_injected():
    """`http=` 注入時不得 import httpx（與 `stt_client` 同款的 lazy import）。"""
    code = (
        "import sys; from dialname.stt_openrouter import OpenRouterSttClient;"
        "OpenRouterSttClient(api_key='k', model='m/x', http=object());"
        "print('httpx' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


# --------------------------------------------------------------------------- #
# verify_model：啟動探測（GET /api/v1/key＋免 key 模型清單）
# --------------------------------------------------------------------------- #
def test_verify_model_200_checks_key_then_model_list():
    seen = []

    def handler(request):
        seen.append({
            "method": request.method,
            "url": str(request.url),
            "authorization": request.headers.get("authorization"),
        })
        if request.url.path == "/api/v1/key":
            return httpx.Response(200, json={"data": {"label": "k"}})
        return httpx.Response(200, json={"data": [
            {"id": "microsoft/mai-transcribe-2.5"},
            {"id": "other/model"},
        ]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert verify_model("microsoft/mai-transcribe-2.5", api_key="k", http=http) is None

    assert seen == [
        {"method": "GET", "url": "https://openrouter.ai/api/v1/key",
         "authorization": "Bearer k"},
        {"method": "GET",
         "url": "https://openrouter.ai/api/v1/audio/transcriptions/models",
         "authorization": None},
    ]


def test_verify_model_uses_env_key_when_api_key_not_passed(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "env-key")
    seen = {}

    def handler(request):
        if request.url.path == "/api/v1/key":
            seen["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, json={"data": [{"id": "microsoft/mai-transcribe-2.5"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    verify_model("microsoft/mai-transcribe-2.5", http=http)
    assert seen["authorization"] == "Bearer env-key"


@pytest.mark.parametrize("status", [401, 403])
def test_verify_model_auth_errors_name_the_key(status):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(status, text='{"error":"invalid key"}')

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SttAuthError) as exc:
        verify_model("microsoft/mai-transcribe-2.5", api_key="bad", http=http)

    assert len(calls) == 1                     # key 失敗即停，不再打模型清單
    assert exc.value.status_code == status
    msg = str(exc.value)
    assert "OPENROUTER_API_KEY" in msg
    assert ".env" in msg
    assert "do not retry" in msg


def test_verify_model_not_in_list_is_invalid_model():
    def handler(request):
        if request.url.path == "/api/v1/key":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"data": [{"id": "other/model"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SttError) as exc:
        verify_model("missing/model", api_key="k", http=http)

    assert not isinstance(exc.value, SttAuthError)
    msg = str(exc.value)
    assert "missing/model" in msg
    assert "AGI_STT_MODEL" in msg
    assert ".env" in msg
    assert "microsoft/mai-transcribe-2.5" in msg


def test_verify_model_connection_error_is_network_problem():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(SttError) as exc:
        verify_model("microsoft/mai-transcribe-2.5", api_key="k", http=http)

    assert not isinstance(exc.value, SttAuthError)
    msg = str(exc.value)
    assert "network error" in msg
    assert "connectivity" in msg
    assert "https://openrouter.ai/api/v1/key" in msg


# --------------------------------------------------------------------------- #
# make_stt_client：provider → client
# --------------------------------------------------------------------------- #
def test_factory_builds_elevenlabs_by_default():
    c = make_stt_client("elevenlabs", keyterms=["王偉"], http=object())

    assert isinstance(c, SttClient)
    assert c.model == "scribe_v2"
    assert c.keyterms == ["王偉"]


def test_factory_builds_openrouter_with_model():
    c = make_stt_client("openrouter", model="cohere/transcribe-2", http=object())

    assert isinstance(c, OpenRouterSttClient)
    assert c.model == "cohere/transcribe-2"


def test_factory_openrouter_ignores_keyterms_with_warning(tmp_path, capsys):
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"RIFF")
    http = FakeHttp()
    c = make_stt_client("openrouter", model="m/x", keyterms=["王偉", "業務部"], http=http)
    c.transcribe(wav)

    assert "keyterms" not in http.calls[0]["data"]
    assert "do not support keyterms" in capsys.readouterr().err


def test_factory_unknown_provider_names_valid_values():
    with pytest.raises(ValueError) as exc:
        make_stt_client("whisper")

    msg = str(exc.value)
    assert "whisper" in msg
    assert "elevenlabs" in msg and "openrouter" in msg
