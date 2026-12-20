# STT provider 與模型

本檔是 STT 的**單一入口**：支援哪些 provider、怎麼選模型、怎麼切換部署、怎麼測新模型。
模組結構見 [`architecture.md`](architecture.md)；provider 對 AGI 協議語意的影響見
[`agi-protocol.md`](agi-protocol.md)；旁路收音窗口與回音機制見
[`dialplan.md#limits`](dialplan.md#limits)。

<a id="providers"></a>
## 1. 支援的 provider

`agi_server.py` 的 `STT_PROVIDERS` 是集合的權威定義；`.env` 的 `AGI_STT_PROVIDER`
經 `scripts/agi.sh` 轉傳到 `--stt-provider`：

| `AGI_STT_PROVIDER` 值 | 模式 | 模型 | 必要金鑰 | 讀的 wav | 回音免疫 |
|---|---|---|---|---|---|
| `elevenlabs-realtime`（不設＝預設） | 串流：`start` 開 WS 邊收邊轉 | `scribe_v3_live`（寫死在 `stt_realtime.py`，`AGI_STT_MODEL` 無效） | `ELEVENLABS_API_KEY` | `MixMonitor` 旁路 side wav | ✗ 依賴來電端 AEC |
| `elevenlabs-batch` | 批次：`result` 進門整檔轉錄 | `scribe_v2`（code 預設，`AGI_STT_MODEL` 可換） | `ELEVENLABS_API_KEY` | `Record` 主檔 | ✓ 任何終端 |
| `openrouter` | 批次：`result` 進門整檔轉錄 | **無預設**——`.env` 必須設 `AGI_STT_MODEL`，缺了拒絕啟動（曾為已淘汰的 `cohere/transcribe-2`，2026-12-17 移除） | `OPENROUTER_API_KEY` | `Record` 主檔 | ✓ 任何終端 |
| `gemini` | 批次：`result` 進門整檔轉錄 | **無預設**——`.env` 必須設 `AGI_STT_MODEL`，缺了拒絕啟動（建議值 `gemini-transcribe-1`） | `GEMINI_API_KEY` | `Record` 主檔 | ✓ 任何終端 |

- **四條路徑都自報語言**（realtime 的 WS `language_code`、`elevenlabs-batch`／`openrouter`
  的 multipart `language`／`language_code` 為 `zh`；`gemini` 的
  `generation_config.transcription_config.language_codes` 為 `["cmn-Hans-CN"]`，官方支援表
  的 Mandarin BCP-47、沒有 TW／Hant 變體），內建於 code、非 `.env` 選項——沒有它，模型的
  語言自動偵測會把短音幻聽成跨語言同音詞（始末見 [`../CHANGELOG.md`](../CHANGELOG.md)
  2026-12-16 節）；Gemini 輸出簡體由 `core.normalize` 收斂。
- **串流 vs 批次的行為差異**：串流在收音期間就轉錄，`result` 進門時逐字稿幾乎已就緒
  （實測 p50 231ms）；批次在 `result` 進門才開始整檔轉錄，來電者在 processing 播音後
  多等轉錄時間（mai 實測 p50 680ms、gemini 實測 p50 2773ms）。
- **回音免疫力是選 provider 的第一個篩子**（機制與分離實驗見
  [`dialplan.md#limits`](dialplan.md#limits)）：串流讀的 side wav 收音窗口會收到無 AEC
  終端（ATA／DECT／PSTN）返回的提示音回音，實測造成轉錯分機；批次讀的 `Record` 主檔
  收音起點在回音窗口之後，對任何終端免疫。**外線話務選批次；Web SIP Phone 生態兩者皆可。**

<a id="choice"></a>
## 2. 模型怎麼選

判準三條：

1. **短音是失效熱區**（單姓氏、單別名、澄清回合短答）；長句全模型皆穩。
2. **聽錯成中文同音詞可接受**——決策層的拼音比對會接住（`阿门`→0.95 轉對分機即此例）；
   **跳外語或返回空即淘汰**。
3. **成本**每通不到 $0.001，不構成決策因素；**聲學保真度**首要（不可用詞即淘汰）、
   **延遲**次之（realtime 231ms／mai 680ms／stepfun 1637ms 是三個可感知的量級）。

**串流 vs 批次是獨立於模型的第四軸**：串流（realtime）最快最準，但 side-wav 收音窗口
會收到無 AEC 終端（ATA／DECT／PSTN）的提示音回音——實測造成轉錯分機；批次
（`Record` 主檔）對任何終端免疫。**外線話務選批次，Web SIP Phone 生態兩者皆可。**

### 實測比較

實撥：8 kHz 電話頻帶、20 通劇本（[`calls.md`](calls.md) §3），`language=zh` 基線。
OpenRouter 批次三列為 2026-12-16 場次；realtime 基準列為 2026-12-17 場次（ElevenLabs
WSS 直連、Firefox Web SIP Phone 收音，見 [`../CHANGELOG.md`](../CHANGELOG.md) 2026-12-17 節）；
Gemini 批次為 2026-12-19 場次。

| 模型 | 冒煙 | 實撥 | 短音「阿明」 | 延遲 p50/p95 | 成本 | 判定 |
|---|---|---|---|---|---|---|
| `scribe_v3_live`（ElevenLabs 直連 realtime） | — | 18/18 對上劇本、9/9 route 全對（Web SIP Phone） | `阿明` **逐字全對** → route 3102 | 231/249ms | ~$0.000061/s（$0.22/小時） | 基準（串流）：最快最準，但**依賴來電端 AEC**——ATA/DECT/PSTN 類終端會被提示音回音污染（實測 misroute），外線話務應改批次 |
| `cohere/transcribe-2` | 全對含標點 | 6/8 快篩 | `阿姨` → hangup | 843/1956ms | ~$0.000025/s | 淘汰：短音聲學保真不足 |
| `microsoft/mai-transcribe-2.5` | 全對含標點 | 17/18＋1 路徑漂移（目標皆正確）、9/9 route 全對 | `阿门` → 0.95 → route 3102 | 680/1490ms | ~$0.000028/s | 前定案（2026-12-19 由 gemini 接替）：延遲最快、阿明靠拼音層兜底——延遲敏感場景的現成選項 |
| `stepfun/stepaudio-3-asr-max` | 全對含標點 | 17/18＋1 路徑漂移（目標皆正確） | `阿明` **逐字全對** → route 3102 | 1637/1892ms | ~$0.000167/s | 候選：高保真備援；延遲×2.4、成本×6 於 mai |
| `gemini-transcribe-1`（Gemini 批次） | 全對含標點 | 16/18＋2 路徑漂移（目標皆正確）、10/10 route 全對 | `阿明` **逐字全對** → route 3102 | 2773/3628ms | ~$0.000053/s（$0.19/小時） | **定案（2026-12-19 接替 mai）**：保真首要——阿明分水嶺逐字全對、route 全對；代價＝延遲×4 於 mai（來電者多等約 2 秒，仍在 12 秒 timeout 內） |

### 中文辨識度對照（`language=zh` 基線逐字稿）

| 台詞（原話） | `scribe_v3_live`（realtime） | `cohere/transcribe-2` | `mai-transcribe-2.5` | `stepaudio-3-asr-max` | `gemini-transcribe-1` |
|---|---|---|---|---|---|
| 阿明 | `阿明` ✅ | `阿姨` ✗ 不可用詞 → hangup | `阿门`／`阿民` ≈ 同音 → 拼音層接住 | `阿明` ✅ 逐字全對 | `阿明` ✅ 逐字全對 |
| 美玲 | `美林` ≈ | （空轉錄 ×2）✗ | `美林` ≈ | `美林` ≈ | `美林` ≈ |
| 張豪 | `张豪` ✅ | — | `张豪` ✅ | `张豪` ✅ | `张好` ≈ 同音（好↔豪） |
| 陳美玲 | `陈美玲` ✅ | — | `陈美玲` ✅ | `陈美玲` ✅ | `我要找陈美玲。` ✅ 逐字 |
| 李佳蓉 | `李佳蓉` ✅ 唯一聽對「蓉」 | `李佳荣` ≈ | `李家荣` ≈ | `李佳荣` ≈ | `我要找李家荣。` ≈ 家↔佳 |
| 小美／小米 | `小美`／`小米` ✅ | — | `小美`／`小米` ✅ | `小美`／`小米` ✅ | `小美`／`小米` ✅ 兩字都聽對 |
| 鄭博文 | `郑博文` ✅ | `郑伯文` ≈ | `郑博文` ✅ | `郑博文` ✅ | `我要找郑博文。` ✅ 逐字 |
| 古廷瑋 | `古亭伟` ≈ | `古廷伟` ≈ | `古廷伟` ≈ | `古廷伟` ≈ | `我要找古亭伟。` ≈ |
| 王先生 | `王先生` ✅ | `王先生` ✅ | `王先生` ✅ | `王先生` ✅ | `王先生` ✅ |

圖例：✅ 逐字全對；≈ 中文同音變體（決策層拼音比對會接住，可接受）；✗ 不可用詞／空（淘汰）；
—＝該場次未測。realtime 欄來自 Web SIP Phone 場次（乾淨收音）。

**realtime（`scribe_v3_live`）保真度最高**——「阿明」「李佳蓉」都逐字聽對，是唯一全對
「蓉」的模型；代價是收音依賴來電端 AEC（見 §1）。已實測批次四家中「阿明」是唯一的
分水嶺——跨語言同音陷阱（amen）：stepfun 與 gemini 都聽對本字、mai 同音詞靠拼音層
兜底、cohere 不可用詞出局。**gemini 以 stepfun 1/3 的成本接替 mai 定案**（2026-12-19）：
保真首要原則下「阿明」逐字全對、route 全對，代價是延遲約 mai 的 4 倍（來電者多等約
2 秒，仍在 12 秒 timeout 內）；mai 保留為延遲敏感場景的現成選項，stepfun 維持候選備援。

<a id="switch"></a>
## 3. 切換與部署

PBX `.env` 改 `AGI_STT_PROVIDER`（完整範本見 [`deploy.md#env`](deploy.md#env)），然後
`scripts/agi.sh restart`。

**建議配置（`gemini` 批次）**——`.env` 兩行（模型行必填、無預設）；另需 `GEMINI_API_KEY`：

```bash
AGI_STT_PROVIDER=gemini
AGI_STT_MODEL=gemini-transcribe-1
```

**`openrouter`（批次）**——`.env` 兩行（模型行必填、無預設；前定案模型
`microsoft/mai-transcribe-2.5`）；另需 `OPENROUTER_API_KEY`：

```bash
AGI_STT_PROVIDER=openrouter
AGI_STT_MODEL=microsoft/mai-transcribe-2.5
```

**`elevenlabs-batch`（批次）**——`.env` 兩行；模型行可省略（省略＝code 預設
`scribe_v2`），要換其他 ElevenLabs 模型才設：

```bash
AGI_STT_PROVIDER=elevenlabs-batch
AGI_STT_MODEL=<其他 ElevenLabs 模型>   # 省略＝scribe_v2
```

**`elevenlabs-realtime`（串流，預設）**——設 provider 一行即可；模型寫死在
`stt_realtime.py`（`scribe_v3_live`），`AGI_STT_MODEL` 不可用（配了會被 `agi_server`
拒絕），只需 `ELEVENLABS_API_KEY`。僅適合 Web SIP Phone 生態，外線話務勿用（見 §1
回音限制）：

```bash
AGI_STT_PROVIDER=elevenlabs-realtime
```

回滾＝拿掉 `AGI_STT_*` 兩行重啟（回 `elevenlabs-realtime` 預設行為）。

- 金鑰 fail-fast：`elevenlabs-batch` 檢查 `ELEVENLABS_API_KEY`、`openrouter` 檢查
  `OPENROUTER_API_KEY`、`gemini` 檢查 `GEMINI_API_KEY`（缺了拒絕啟動）；只檢查所選
  provider 對應的 key。
- **批次 provider 一律啟動探測（硬閘門）**：`elevenlabs-batch`／`openrouter`／`gemini`
  在 bind socket 前驗 key、模型與對外網路，任何失敗拒絕啟動，訊息分流具體原因：
  - `elevenlabs-batch`：`POST https://api.elevenlabs.io/v1/speech-to-text`（header
    `xi-api-key`，帶 200ms 靜音 WAV 與 `model_id`，預設 `scribe_v2`）直接驗 key 與模型。
    ElevenLabs 的 `GET /v1/models` 只回 TTS 模型、不含任何 scribe 系列，STT 沒有清單
    端點，所以用一次真實轉錄探測；key 只需 Speech to Text 權限（Models: Read 不需要）。
  - `openrouter`：`GET https://openrouter.ai/api/v1/key`（Bearer `OPENROUTER_API_KEY`）驗
    key；再免 key 打 `GET https://openrouter.ai/api/v1/audio/transcriptions/models` 驗
    模型在清單（建議值 `microsoft/mai-transcribe-2.5`）。
  - `gemini`：免費 metadata `GET /v1beta/models/{model}`（header `x-goog-api-key`，免音檔）
    單一資源查詢，404 即模型無效（建議值 `gemini-transcribe-1`）。
  - 共通訊息：401/403 → `SttAuthError` 提對應 key 變數、`.env` 與「不要重試」；模型
    無效（`openrouter` 不在清單、`gemini` 404、`elevenlabs-batch` 轉錄請求被拒）→ 提
    `AGI_STT_MODEL`、`.env` 與建議值；其他非 200 → 附 body 前段報上游異常；連線失敗 →
    指向對外 HTTPS 443。探測通過才 bind socket；運行期 fallback→總機不變。`openrouter`／
    `gemini` 走 `dialname/stt_client.py` 的 kernel（`probe_json`／`probe_status_error`／
    `verify_model_in_list`），adapter 只留端點／header／清單抽取的薄參數；`elevenlabs-batch`
    探測為模組內專屬 POST 路徑，共用 401/403 訊息模板。
- `elevenlabs-realtime` **不做啟動探測**：啟動不檢查 key，缺 key 或 401／403 在運行期
  走 `auth` → `fallback` → 總機（見 [`agi-protocol.md#errors`](agi-protocol.md#errors)）。
  理由：其 runtime auth 語意是 [`operations.md#key-failure`](operations.md#key-failure)
  key 演練的前提（清空 key 重啟後首通驗證運行期 fallback）；若加上啟動閘門，該演練會
  在啟動即被拒，無從驗證運行期路徑。
- `openrouter`／`gemini` **沒有預設模型**：`AGI_STT_MODEL` 缺了同樣拒絕啟動——
  OpenRouter 聚合器的模型矩陣會變（首個預設 `cohere/transcribe-2` 已被實撥淘汰），
  Gemini Transcribe 2026-12 才改版一次，把模型寫死在 code 等於賭它不再改版；
  強制顯式讓靜默落在淘汰模型的風險歸零。建議配置：Gemini `gemini-transcribe-1`
  （定案）；OpenRouter `microsoft/mai-transcribe-2.5`（前定案）。
- OpenRouter 可用模型查詢（免 key）：
  `curl -fsS https://openrouter.ai/api/v1/audio/transcriptions/models`
- 離線冒煙（不動 PBX）：
  `uv run python stt_batch.py --audio sounds/zh/test_8k.wav --stt-provider elevenlabs --stt-model <id>`
  （openrouter／gemini 同指令換 provider，`--stt-model` 皆必填）
- 實撥場次的 provider 與延遲判讀：`scripts/calls.py stats` 的 `stt.provider` 行。

<a id="sop"></a>
## 4. 測試新模型的 SOP

1. 離線冒煙：`uv run python stt_batch.py --audio sounds/zh/test_8k.wav --stt-provider <elevenlabs|openrouter|gemini> --stt-model <id>`
2. 快篩 8 通：#11 #5 #6 #15（失效熱區）＋ #1 #3 #9 #17（control），專屬日誌
   `AGI_LOGS=out/calls/<場次> scripts/agi.sh restart`，台詞照 [`calls.md`](calls.md) §3
3. 全過才排全場 19 通驗收，`scripts/calls.py compare` 判讀
4. 更新 §2 的表與 [`../CHANGELOG.md`](../CHANGELOG.md)

<a id="limits"></a>
## 5. 已知限制

回音窗口（串流 side-wav × 無 AEC 終端）見 [`dialplan.md#limits`](dialplan.md#limits)；
真實 STT 錯誤率未量測（合成測資警語）見
[`evaluation.md#limits`](evaluation.md#limits)。
