# SPDX-License-Identifier: AGPL-3.0-or-later
"""OpenRouter 批次 STT 的薄 adapter：wav → 逐字稿。

OpenRouter 走 OpenAI 相容的 `POST /api/v1/audio/transcriptions`：multipart 送
`file`、`model` 與 `language`（預設 `zh`，與 ElevenLabs 兩路徑同值——`stt_realtime`
的 `language_code=zh`、`stt_client` 的 `language="zh"`），回應 `{"text", "usage"}`。
只做上傳與回應收斂成 `Transcript`，不碰正規化、不碰評分。

`language=zh` 是 parity 修正：實撥證明不自報語言時，模型的自動偵測會把短音
（如「阿明」）幻聽成跨語言同音詞（آمين／아멘）。models API 沒有任何模型正式
宣告 `language`（實測六個模型皆 200 接受）；`language=None`／空字串可不送——
此退路在建構子層（直接建 `OpenRouterSttClient` 或日後工廠開參數），
正式入口（`agi_server`／`stt_batch`）經 `make_stt_client` 吃預設 `"zh"`，
若某模型開始 400 拒此欄位，需 code 變更或換模型。
`keyterms`／`response_format` 仍不送：各模型支援的參數不同（例如
`cohere/transcribe-2` 不能帶 keyterms，帶了直接 400），多送等於把 provider 的
模型矩陣寫進 client。

**沒有預設模型**：OpenRouter 是聚合器、模型矩陣會變（首個 code 預設 `cohere/transcribe-2`
已被實撥淘汰），不指定的後果是靜默落在淘汰模型上——建構子與啟動層都強制顯式指定
（`agi_server` 缺 `AGI_STT_MODEL` 拒絕啟動）。

金鑰只從建構子參數或 `OPENROUTER_API_KEY` 讀，不落地到任何檔案。
`httpx` 只在真的要打 API 時才 import（建構子注入 http 的路徑不需要它）。

錯誤處理：不吞、不重試。
  401/403 → `SttAuthError`（key 問題，呼叫端停下回報）
  400     → `SttRequestError`（參數被拒，最可能是模型不支援送的欄位或音檔格式）
  其他    → `SttError`（附 body 前段供診斷）
  timeout／連線失敗 → httpx 原生例外原樣往上拋
"""

from __future__ import annotations

import os
from pathlib import Path

from .stt_client import (
    SttAuthError,
    SttError,
    SttRequestError,
    Transcript,
    probe_json,
    probe_status_error,
    verify_model_in_list,
)

API_URL = "https://openrouter.ai/api/v1/audio/transcriptions"
KEY_URL = "https://openrouter.ai/api/v1/key"
MODELS_URL = "https://openrouter.ai/api/v1/audio/transcriptions/models"
PROBE_LABEL = "openrouter model probe"
SUGGESTED_MODEL = "microsoft/mai-transcribe-2.5"


def _model_ids(body) -> list[str]:
    data = body.get("data", []) if isinstance(body, dict) else body
    return [m.get("id") for m in data if isinstance(m, dict)]


def verify_model(model: str, api_key: str | None = None, *,
                 timeout: float = 10.0, http=None) -> None:
    """啟動探測：`GET /api/v1/key`（Bearer）驗 key；再免 key 驗模型在清單。"""
    model = (model or "").strip()
    if not model:
        raise ValueError("openrouter model probe needs a model name (AGI_STT_MODEL)")
    api_key = api_key or os.environ.get("OPENROUTER_API_KEY")

    status, detail, _ = probe_json(
        KEY_URL,
        headers={"Authorization": f"Bearer {api_key or ''}"},
        timeout=timeout,
        http=http,
        label=PROBE_LABEL,
        parse=False,
    )
    if status != 200:
        raise probe_status_error(
            status, detail, label=PROBE_LABEL, key_env="OPENROUTER_API_KEY",
            model=model, suggested_model=SUGGESTED_MODEL,
        )

    status, detail, body = probe_json(
        MODELS_URL,
        timeout=timeout,
        http=http,
        label=PROBE_LABEL,
    )
    if status != 200:
        raise probe_status_error(
            status, detail, label=PROBE_LABEL, key_env="OPENROUTER_API_KEY",
            model=model, suggested_model=SUGGESTED_MODEL,
        )
    verify_model_in_list(body, model, extract=_model_ids, label=PROBE_LABEL,
                         suggested_model=SUGGESTED_MODEL)


def _error_for_response(r) -> SttError:
    status = int(getattr(r, "status_code", 0))
    body = (getattr(r, "text", "") or "").strip()[:300]
    detail = f"HTTP {status}" + (f"; body excerpt: {body}" if body else "")
    if status in (401, 403):
        return SttAuthError(
            f"STT authentication failed ({detail}). Check that OPENROUTER_API_KEY is"
            " correct and has access to this model; do not retry (retries only get"
            " you rate-limited).",
            status_code=status,
        )
    if status == 400:
        return SttRequestError(
            f"STT request parameters rejected ({detail}). This adapter sends file,"
            " model and language; check the audio format (this adapter sends"
            " audio/wav), the model slug, or whether the model accepts the language"
            " field.",
            status_code=status,
        )
    return SttError(f"STT call failed ({detail}).", status_code=status)


class OpenRouterSttClient:
    def __init__(self, api_key: str | None = None, model: str | None = None,
                 language: str | None = "zh", timeout: float = 120.0, http=None):
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not (model or "").strip():
            raise ValueError(
                "openrouter has no default model: model must be set explicitly"
                " (--stt-model / AGI_STT_MODEL in .env,"
                " e.g. microsoft/mai-transcribe-2.5)"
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
        files = {"file": (path.name, path.read_bytes(), "audio/wav")}
        data = {"model": self.model}
        if self.language:
            data["language"] = self.language

        r = self._http.post(API_URL, headers={"Authorization": f"Bearer {self.api_key or ''}"},
                            files=files, data=data)
        if r.status_code >= 400:
            raise _error_for_response(r)
        body = r.json()
        return Transcript(text=body.get("text", ""), raw=body)
