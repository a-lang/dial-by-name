# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gemini Transcribe 1 批次 STT 的薄 adapter：wav → 逐字稿。

只做兩件事：inline base64 單一請求 `POST /v1beta/interactions`、把回應收斂成
`Transcript(text, raw)`。不碰正規化、不碰評分。

Interactions API 的 inline 音訊是平面欄位（`type`／`data`／`mime_type`），不是巢狀
`inline_data`。電話旁路 wav 數百 KB，inline 上限 100 MB／request，不走 Files API
（免去兩段來回與上傳檔案 48 小時生命週期）。不送 `mode`（API 預設 verbatim；smart
會去贅詞／改寫／結構化格式化，對姓名比對是風險）、不送 keyterms（spec Out of Scope）。
官方 REST 範例的 `Api-Revision` header 非必要，不送。

`language_codes` 預設 `cmn-Hans-CN`（官方支援表的 Mandarin BCP-47；官方沒有 TW／
Hant 的 Mandarin 變體）。`language=None`／空字串＝`transcription_config` 整個不送
（自動偵測退路）。

**沒有預設模型**：任何模型都不是永久不變的（Gemini Transcribe 2026-12 才改版一次，
與 openrouter 首個預設被實撥淘汰同理），不指定的後果是靜默落在淘汰模型上——建構子
與啟動層都強制顯式指定（`agi_server` 缺 `AGI_STT_MODEL` 拒絕啟動）。
金鑰只從建構子參數或 `GEMINI_API_KEY` 讀，不落地到任何檔案。
`httpx` 只在真的要打 API 時才 import（建構子注入 http 的路徑不需要它）。

錯誤處理：不吞、不重試。
  401/403 → `SttAuthError`（key 問題，呼叫端停下回報）
  400     → `SttRequestError`（參數被拒，最可能是模型不支援送的欄位或音檔格式）
  其他    → `SttError`（附 body 前段供診斷）
  timeout／連線失敗 → httpx 原生例外原樣往上拋
"""

from __future__ import annotations

import base64
import os
from pathlib import Path
from urllib.parse import quote

from .stt_client import SttAuthError, SttError, SttRequestError, Transcript

API_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_LANGUAGE = "cmn-Hans-CN"


def _error_for_response(r) -> SttError:
    status = int(getattr(r, "status_code", 0))
    body = (getattr(r, "text", "") or "").strip()[:300]
    detail = f"HTTP {status}" + (f"; body excerpt: {body}" if body else "")
    if status in (401, 403):
        return SttAuthError(
            f"STT authentication failed ({detail}). Check that GEMINI_API_KEY is"
            " correct and has access to this model; do not retry (retries only get"
            " you rate-limited).",
            status_code=status,
        )
    if status == 400:
        return SttRequestError(
            f"STT request parameters rejected ({detail}). This adapter sends model,"
            " inline audio (audio/wav) and generation_config; check the audio"
            " format, the model name, or whether the model accepts the language"
            " field.",
            status_code=status,
        )
    return SttError(f"STT call failed ({detail}).", status_code=status)


def verify_model(model: str, api_key: str | None = None, *,
                 timeout: float = 10.0, http=None) -> None:
    """啟動探測：免費 metadata `GET /v1beta/models/{model}`，200 才通過。

    失敗分流（全部拋 `SttError` 子類，訊息可區分原因）：
      404     → 模型無效（AGI_STT_MODEL）
      401/403 → key 無效（GEMINI_API_KEY）
      連線失敗 → 網路／對外 HTTPS 問題
      其他非 200 → HTTP 異常（附 body 前段）
    `http=` 注入時不 import httpx（與建構子同款的 lazy import）。
    """
    model = (model or "").strip()
    if not model:
        raise ValueError("gemini model probe needs a model name (AGI_STT_MODEL)")
    api_key = api_key or os.environ.get("GEMINI_API_KEY")
    url = f"{MODELS_URL}/{quote(model, safe='')}"

    client = None
    if http is None:
        import httpx                      # 只有真要打 API 才 import
        client = httpx.Client(timeout=timeout)
        http = client
    try:
        try:
            r = http.get(url, headers={"x-goog-api-key": api_key or ""})
        except Exception as exc:  # noqa: BLE001 — 單一 GET 的傳輸層錯誤都歸網路問題
            raise SttError(
                f"gemini model probe network error: could not reach {url} ({exc})."
                " Check outbound HTTPS connectivity (port 443)."
            ) from exc
        status = int(getattr(r, "status_code", 0))
        if status == 200:
            return None
        body = (getattr(r, "text", "") or "").strip()[:300]
        detail = f"HTTP {status}" + (f"; body excerpt: {body}" if body else "")
        if status == 404:
            raise SttError(
                f"gemini model probe failed: model {model!r} not found ({detail})."
                " Check AGI_STT_MODEL in .env (e.g. gemini-transcribe-1).",
                status_code=status,
            )
        if status in (401, 403):
            raise SttAuthError(
                f"gemini model probe authentication failed ({detail}). Check that"
                " GEMINI_API_KEY in .env is correct and has access to this model;"
                " do not retry.",
                status_code=status,
            )
        raise SttError(
            f"gemini model probe failed with unexpected response ({detail}).",
            status_code=status,
        )
    finally:
        if client is not None:
            client.close()


class GeminiSttClient:
    def __init__(self, api_key: str | None = None, model: str | None = None,
                 language: str | None = DEFAULT_LANGUAGE, timeout: float = 120.0, http=None):
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY")
        if not (model or "").strip():
            raise ValueError(
                "gemini has no default model: model must be set explicitly"
                " (--stt-model / AGI_STT_MODEL in .env,"
                " e.g. gemini-transcribe-1)"
            )
        self.model = model
        self.language = language or None    # None／空字串＝不送
        self.timeout = timeout
        if http is None:
            import httpx                      # 只有真要打 API 才 import
            http = httpx.Client(timeout=timeout)
        self._http = http

    def transcribe(self, path: str | Path) -> Transcript:
        path = Path(path)
        audio = base64.b64encode(path.read_bytes()).decode("ascii")
        payload = {
            "model": self.model,
            "input": [{"type": "audio", "data": audio, "mime_type": "audio/wav"}],
        }
        if self.language:
            payload["generation_config"] = {
                "transcription_config": {"language_codes": [self.language]}
            }

        r = self._http.post(API_URL, headers={"x-goog-api-key": self.api_key or ""},
                            json=payload)
        if r.status_code >= 400:
            raise _error_for_response(r)
        body = r.json()
        if body.get("status") != "completed":
            raise SttError(
                f"Gemini transcription did not complete (status={body.get('status')!r})."
            )
        text = "".join(
            content.get("text", "")
            for step in body.get("steps") or []
            for content in step.get("content") or []
            if content.get("type") == "text"
        )
        return Transcript(text=text, raw=body)
