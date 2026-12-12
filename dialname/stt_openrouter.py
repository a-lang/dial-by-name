# SPDX-License-Identifier: AGPL-3.0-or-later
"""OpenRouter 批次 STT 的薄 adapter：wav → 逐字稿。

OpenRouter 走 OpenAI 相容的 `POST /api/v1/audio/transcriptions`：multipart 只送
`file` 與 `model`，回應 `{"text", "usage"}`。只做上傳與回應收斂成 `Transcript`，
不碰正規化、不碰評分。

**只送最小通用參數集**：`keyterms`／`language`／`response_format` 一律不送。
各模型支援的參數不同（例如 `cohere/transcribe-2` 不能帶 keyterms，帶了直接 400），
多送參數等於把 provider 的模型矩陣寫進 client。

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

from .stt_client import SttAuthError, SttError, SttRequestError, Transcript

API_URL = "https://openrouter.ai/api/v1/audio/transcriptions"
DEFAULT_MODEL = "cohere/transcribe-2"


def _error_for_response(r) -> SttError:
    status = int(getattr(r, "status_code", 0))
    body = (getattr(r, "text", "") or "").strip()[:300]
    detail = f"HTTP {status}" + (f"；body 前段：{body}" if body else "")
    if status in (401, 403):
        return SttAuthError(
            f"STT 認證失敗（{detail}）。請確認 OPENROUTER_API_KEY 是否正確、是否有此模型的權限；"
            "不要重試（重試只會被鎖）。",
            status_code=status,
        )
    if status == 400:
        return SttRequestError(
            f"STT 請求參數被拒（{detail}）。本 adapter 只送 file 與 model；"
            "確認音檔格式（cohere/transcribe-2 只吃 WAV）與 model slug 是否正確。",
            status_code=status,
        )
    return SttError(f"STT 呼叫失敗（{detail}）。", status_code=status)


class OpenRouterSttClient:
    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL,
                 timeout: float = 120.0, http=None):
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        self.model = model
        self.timeout = timeout
        if http is None:
            import httpx                      # 只有真要打 API 才 import
            http = httpx.Client(timeout=timeout)
        self._http = http

    def transcribe(self, path: str | Path) -> Transcript:
        path = Path(path)
        files = {"file": (path.name, path.read_bytes(), "audio/wav")}
        data = {"model": self.model}

        r = self._http.post(API_URL, headers={"Authorization": f"Bearer {self.api_key or ''}"},
                            files=files, data=data)
        if r.status_code >= 400:
            raise _error_for_response(r)
        body = r.json()
        return Transcript(text=body.get("text", ""), raw=body)
