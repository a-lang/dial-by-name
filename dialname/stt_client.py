# SPDX-License-Identifier: AGPL-3.0-or-later
"""ElevenLabs Scribe v2 的薄 adapter：wav → 逐字稿＋啟動探測。

只做兩件事：multipart 上傳、把回應收斂成 `Transcript(text, language, words, raw)`。
不碰正規化（那是 `core.normalize` 的工作）、不碰評分。

另含全部批次 provider 共用的啟動探測 kernel：`probe_json`（單次 GET＋JSON 解析＋
網路錯誤→`SttError`）、`probe_status_error`（狀態分流＋訊息模板）、
`verify_model_in_list`（模型清單包含檢查，抽取函式由 adapter 傳入；ElevenLabs
已不用清單端點，改由 `verify_model` 直接送一次轉錄探測）。

金鑰只從建構子參數或 `ELEVENLABS_API_KEY` 讀，不落地到任何檔案。
`httpx` 只在真的要打 API 時才 import（建構子注入 http 的路徑不需要它）。

錯誤處理：不吞、不重試。
  401/403 → `SttAuthError`（key 問題，呼叫端停下回報）
  422     → `SttRequestError`（multipart 格式，最可能是 keyterms）
  其他    → `SttError`（附 body 前段供診斷）
  timeout／連線失敗 → httpx 原生例外原樣往上拋
"""

from __future__ import annotations

import io
import os
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path

API_URL = "https://api.elevenlabs.io/v1/speech-to-text"
DEFAULT_MODEL = "scribe_v2"
PROBE_LABEL = "elevenlabs transcription probe"


class SttError(RuntimeError):
    """STT 呼叫失敗。`status_code` 讓呼叫端分辨 401（key 問題）與 5xx（服務問題）。"""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class SttAuthError(SttError):
    """401/403：key 無效、沒權限或方案不含此功能——停下回報，不要重試。"""


class SttRequestError(SttError):
    """請求參數被拒（ElevenLabs 422／OpenRouter 400／Gemini 400）：multipart 或欄位格式不被接受。"""


@dataclass
class Transcript:
    text: str
    language: str | None = None
    words: list = field(default_factory=list)
    raw: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 啟動探測共用 kernel：所有批次 provider 的 verify_model 都走這裡
# --------------------------------------------------------------------------- #
def probe_json(url: str, *, headers: dict[str, str] | None = None,
               timeout: float = 10.0, http=None, label: str = "model probe",
               parse: bool = True) -> tuple[int, str, object | None]:
    """單次 GET：網路失敗→`SttError`；200→解析 JSON；其他→`(status, detail, None)`。

    `detail` 為 `HTTP <status>; body excerpt: <前 300 字>`，供狀態分流模板使用。
    `parse=False` 用於只驗狀態的單一資源端點（如 gemini metadata）；`http=` 注入時
    不 import httpx，自建的 client 一律 close。
    """
    client = None
    if http is None:
        import httpx                      # 只有真要打 API 才 import
        client = httpx.Client(timeout=timeout)
        http = client
    try:
        try:
            r = http.get(url, headers=headers or {})
        except Exception as exc:  # noqa: BLE001 — 單一 GET 的傳輸層錯誤都歸網路問題
            raise SttError(
                f"{label} network error: could not reach {url} ({exc})."
                " Check outbound HTTPS connectivity (port 443)."
            ) from exc
        status = int(getattr(r, "status_code", 0))
        if status == 200:
            return status, "", (r.json() if parse else None)
        body = (getattr(r, "text", "") or "").strip()[:300]
        detail = f"HTTP {status}" + (f"; body excerpt: {body}" if body else "")
        return status, detail, None
    finally:
        if client is not None:
            client.close()


def probe_status_error(status: int, detail: str, *, label: str, key_env: str,
                       model: str, suggested_model: str,
                       missing_model_status: int | None = None) -> SttError:
    """非 200 探測回應→共用訊息模板：401/403 key、模型缺失、其他 HTTP 附 body 前段。"""
    if status in (401, 403):
        return SttAuthError(
            f"{label} authentication failed ({detail}). Check that {key_env} in .env"
            " is correct and has access to this model; do not retry.",
            status_code=status,
        )
    if missing_model_status is not None and status == missing_model_status:
        return SttError(
            f"{label} failed: model {model!r} not found ({detail})."
            f" Check AGI_STT_MODEL in .env (e.g. {suggested_model}).",
            status_code=status,
        )
    return SttError(
        f"{label} failed with unexpected response ({detail}).",
        status_code=status,
    )


def verify_model_in_list(payload, model: str, *, extract, label: str,
                         suggested_model: str) -> None:
    """模型清單包含檢查；`extract` 由 adapter 傳入（各 provider 清單形狀不同）。"""
    if model in extract(payload):
        return
    raise SttError(
        f"{label} failed: model {model!r} not found in the model list."
        f" Check AGI_STT_MODEL in .env (e.g. {suggested_model})."
    )


def _error_for_response(r) -> SttError:
    status = int(getattr(r, "status_code", 0))
    body = (getattr(r, "text", "") or "").strip()[:300]
    detail = f"HTTP {status}" + (f"; body excerpt: {body}" if body else "")
    if status in (401, 403):
        return SttAuthError(
            f"STT authentication failed ({detail}). Check that ELEVENLABS_API_KEY is"
            " correct and the plan includes Scribe; do not retry (retries only get"
            " you rate-limited).",
            status_code=status,
        )
    if status == 422:
        return SttRequestError(
            f"STT request format rejected ({detail}). Most likely the multipart"
            " keyterms field format; verify with a JSON array or one keyterm at"
            " a time.",
            status_code=status,
        )
    return SttError(f"STT call failed ({detail}).", status_code=status)


class SttClient:
    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL,
                 language: str | None = "zh", keyterms: list[str] | None = None,
                 timeout: float = 120.0, http=None):
        self.api_key = api_key or os.environ.get("ELEVENLABS_API_KEY")
        self.model = model
        self.language = language
        self.keyterms = keyterms or []
        self.timeout = timeout
        if http is None:
            import httpx                      # 只有真要打 API 才 import
            http = httpx.Client(timeout=timeout)
        self._http = http

    def transcribe(self, path: str | Path) -> Transcript:
        path = Path(path)
        data = {
            "model_id": self.model,
            "tag_audio_events": "false",
            "timestamps_granularity": "none",
            "num_speakers": "1",
        }
        if self.language:
            data["language_code"] = self.language
        # keyterms 是重複欄位（multipart 陣列），不是 JSON：值給 list，httpx 會展開成
        # 多個同名 part。`data` 必須是 Mapping——傳 list of tuples 會被 httpx 當成
        # raw body（requests 相容路徑），組 body 時炸 TypeError。
        if self.keyterms:
            data["keyterms"] = list(self.keyterms)
        files = {"file": (path.name, path.read_bytes(), "audio/wav")}

        r = self._http.post(API_URL, headers={"xi-api-key": self.api_key or ""},
                            files=files, data=data)
        if r.status_code >= 400:
            raise _error_for_response(r)
        body = r.json()
        return Transcript(
            text=body.get("text", ""),
            language=body.get("language_code"),
            words=body.get("words") or [],
            raw=body,
        )


def _silent_probe_wav(*, duration_ms: int = 200, sample_rate: int = 8000) -> bytes:
    """8kHz／16-bit／mono 靜音 WAV：`POST /v1/speech-to-text` 要求音檔至少 100ms。"""
    frames = sample_rate * duration_ms // 1000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


def verify_model(model: str | None = DEFAULT_MODEL, api_key: str | None = None, *,
                 timeout: float = 10.0, http=None) -> None:
    """啟動探測：送 200ms 靜音 WAV 到 `POST /v1/speech-to-text`（`xi-api-key`）驗 key 與模型。

    ElevenLabs 沒有列出 STT 模型的端點（`GET /v1/models` 只回 TTS 模型），所以用
    一次真實轉錄請求探測；單次、不重試。

    失敗分流（全部拋 `SttError` 子類，訊息可區分原因）：
      200        → 通過
      401/403    → key 無效（ELEVENLABS_API_KEY）
      4xx 且 body 提及 model／model_id → 模型無效（AGI_STT_MODEL）
      連線失敗   → 網路／對外 HTTPS 問題
      其他非 200 → HTTP 異常（附 body 前段）
    `http=` 注入時不 import httpx（與建構子同款的 lazy import）。
    """
    model = (model or DEFAULT_MODEL).strip() or DEFAULT_MODEL
    api_key = api_key or os.environ.get("ELEVENLABS_API_KEY")
    files = {"file": ("probe.wav", _silent_probe_wav(), "audio/wav")}
    data = {"model_id": model}

    client = None
    if http is None:
        import httpx                      # 只有真要打 API 才 import
        client = httpx.Client(timeout=timeout)
        http = client
    try:
        try:
            r = http.post(
                API_URL,
                headers={"xi-api-key": api_key or ""},
                files=files,
                data=data,
            )
        except Exception as exc:  # noqa: BLE001 — 單次探測的傳輸層錯誤都歸網路問題
            raise SttError(
                f"{PROBE_LABEL} network error: could not reach {API_URL} ({exc})."
                " Check outbound HTTPS connectivity (port 443)."
            ) from exc
        status = int(getattr(r, "status_code", 0))
        if status == 200:
            return None
        body = (getattr(r, "text", "") or "").strip()[:300]
        detail = f"HTTP {status}" + (f"; body excerpt: {body}" if body else "")
        if status in (401, 403):
            raise probe_status_error(
                status, detail, label=PROBE_LABEL, key_env="ELEVENLABS_API_KEY",
                model=model, suggested_model=DEFAULT_MODEL,
            )
        if 400 <= status < 500 and "model" in body.lower():
            raise SttError(
                f"{PROBE_LABEL} failed: model {model!r} rejected ({detail})."
                f" Check AGI_STT_MODEL in .env (e.g. {DEFAULT_MODEL}).",
                status_code=status,
            )
        raise probe_status_error(
            status, detail, label=PROBE_LABEL, key_env="ELEVENLABS_API_KEY",
            model=model, suggested_model=DEFAULT_MODEL,
        )
    finally:
        if client is not None:
            client.close()


def make_stt_client(provider: str, *, model: str | None = None,
                    keyterms: list[str] | None = None, http=None,
                    timeout: float | None = None):
    """依 provider 建批次 STT client；未知 provider → `ValueError`。

    `stt_openrouter`／`stt_gemini` 只在選到該 provider 時才 import：ElevenLabs
    路徑不把其他 adapter 拖進 import 圖（與 `httpx` 的 lazy import 同一個原則）。
    """
    provider = (provider or "").strip().lower()
    kwargs = {} if timeout is None else {"timeout": timeout}
    if http is not None:
        kwargs["http"] = http

    if provider == "elevenlabs":
        return SttClient(model=model or DEFAULT_MODEL, keyterms=keyterms, **kwargs)
    if provider == "openrouter":
        from .stt_openrouter import OpenRouterSttClient

        # OpenRouter 各模型的參數支援不一致；keyterms 不是通用欄位，送了可能 400。
        # 沒有預設模型：model 必須顯式給（client 建構子缺 model 會 raise）。
        if keyterms:
            print("warning: OpenRouter models do not support keyterms; ignored.", file=sys.stderr)
        return OpenRouterSttClient(model=model, **kwargs)
    if provider == "gemini":
        from .stt_gemini import GeminiSttClient

        # keyterms 不在 Gemini Interactions API 的設計範圍（spec Out of Scope）；不送。
        if keyterms:
            print("warning: Gemini models do not support keyterms; ignored.", file=sys.stderr)
        return GeminiSttClient(model=model, **kwargs)
    raise ValueError(
        f"unknown STT provider: {provider!r}"
        " (valid values: elevenlabs, openrouter, gemini)"
    )
