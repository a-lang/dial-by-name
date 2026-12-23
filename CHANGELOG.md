# Changelog

本檔記錄對使用者可見的變更：改了什麼、為什麼、對指標的影響。
本專案目前**不發佈版本號**，以日期（`YYYY-MM-DD`）分組；同一日的變更合併在一節。
類型沿用 Added／Changed／Removed／Fixed／Security；格式參考
[Keep a Changelog](https://keepachangelog.com/zh-TW/1.1.0/)，但不採 Semantic Versioning。

純內部重構不必逐條列出；變更行為（決策、門檻、名冊）仍必須寫**改了什麼、為什麼、對指標的影響**。

## 2026-12-23

### Added

- **網站新增「線上試撥」區段（`website/`）**：連到公開展示環境
  `https://call-demo-1.osslab.tw/`（網頁 SIP 話機，撥通後對麥克風說中文即體驗）。
  區段插在「如何運作」與「隱私」之間，桌面 nav 與 mobile menu 都加錨點；
  hero 主按鈕改為「線上試撥」，GitHub 降為白按鈕，「看它怎麼決策」維持原樣。
  五句範例語句（四句部門＋一句姓名）以 chip 平排、固定中文不隨語言切換，
  另附麥克風權限與合成名冊兩行說明。字級全用既有 type 類別，無新增字級。

## 2026-12-20

### Changed

- **啟動探測推廣至全部批次 provider（共用 kernel）**：`openrouter` 與 `elevenlabs-batch`
  補上與 `gemini` 同款啟動硬閘門——`openrouter`＝`GET /api/v1/key`（Bearer 驗 key）＋
  `GET /api/v1/audio/transcriptions/models`（免 key 驗模型在清單，建議值
  `microsoft/mai-transcribe-2.5`）；`elevenlabs-batch`＝`GET /v1/models`（`xi-api-key`）
  同時驗 key 與模型在清單（預設 `scribe_v2`）；`gemini`＝`GET /v1beta/models/{model}`
  （`x-goog-api-key`，404 即無效）。任何失敗（401/403 key 無效、模型無效／不在清單、
  對外網路不通、其他非 200）都在 bind socket 前 `SystemExit` 拒絕啟動，訊息分流具體
  原因。探測共用邏輯收進 `dialname/stt_client.py` 的 kernel：`probe_json`（單次
  GET＋JSON 解析＋網路錯誤→`SttError`）、`probe_status_error`（401/403→
  `SttAuthError` 提對應 key 變數；模型缺失／不在清單→提 `AGI_STT_MODEL`＋建議值；
  其他 HTTP→附 body 前段）、`verify_model_in_list`（清單包含檢查，抽取函式由 adapter
  傳入）；三個 adapter 只留端點／header／清單抽取的薄參數；`gemini` 既有 `verify_model`
  重構到 kernel 上、行為與訊息完全不變（`tests/test_stt_gemini.py` 的 verify_model 測試
  零修改全綠）。`agi_server.py` 閘門改 `{provider: verify_fn}` dispatch。`elevenlabs-realtime`
  不動（runtime auth 語意是 `docs/operations.md` key 演練的前提）。同步 `docs/stt.md` §3、
  `docs/deploy.md` §8、`docs/operations.md`（故障演練／排障第 7 點）、README×2、
  `SECURITY.md`、`docs/calls.md`、`docs/evaluation.md` 與測試；`core.py`／`decision.py`
  零改動。

### Fixed

- **`elevenlabs-batch` 啟動探測改打真實轉錄端點（修真環境必失敗）**：原探測
  `GET /v1/models` 並檢查 `scribe_v2` 在清單——實測該端點只回 TTS 模型、不含任何
  scribe 系列，STT 沒有清單端點，探測在真環境必失敗（部署端實際撞到 `model
  'scribe_v2' not found`；測試綠是 mock 清單捏造了 scribe）。改為
  `POST /v1/speech-to-text`（200ms 靜音 WAV、`model_id` 帶設定值）一次真實轉錄：
  200 通過、401/403＝key、4xx 提及 model＝`AGI_STT_MODEL`、其他非 200／網路照舊分流。
  key 只需 Speech to Text 權限（為舊探測在 dashboard 加開的 Models: Read 可收掉）。
  共用 kernel（`probe_json`／`probe_status_error`／`verify_model_in_list`）與
  `openrouter`／`gemini` 探測不變；`verify_model` 簽名不變；`SttClient.transcribe()`、
  `elevenlabs-realtime`、`core.py`／`decision.py` 零改動。測試 mock 改為反映真實 API
  形狀（不再捏造含 scribe 的清單），斷言 POST multipart 與 WAV 規格。指標不受影響
  （決策與門檻未動）。同步 `docs/stt.md` §3、`docs/deploy.md` §4／§8、
  `docs/operations.md` 排障第 7 點。

## 2026-12-19

### Added

- **gemini 啟動模型探測（硬閘門）**：`--stt-provider gemini` 批次啟動在 bind socket 前以
  免費 metadata `GET /v1beta/models/{model}`（header `x-goog-api-key`、lazy httpx／
  `http=` 可注入）驗模型與 key——200 通過；404（模型無效）、401/403（key 無效）、
  連線失敗（網路）、其他非 200 全部 `SystemExit` 拒絕啟動，訊息分流具體原因（404／401/403
  指向 `.env`，連線失敗指向對外 HTTPS 443）。壞配置死在人工把關的啟動關，運行期 fallback→總機不變。同步
  `docs/stt.md` §3、`docs/deploy.md` §8、`docs/operations.md` 排障入口、
  `tests/test_stt_gemini.py`、`tests/test_agi_server.py`；`core.py`／`decision.py` 零改動。

### Changed

- **unknown-dept 改句尾 ≤5 字尾詞判定、不受路由詞影響**：未登記部門判定從規則 (a0) 的
  「整句 2–5 字」搬出為獨立規則 (a0c)（(a0b) 之後、(b) 之前）——無候選＋未解析出部門
  ＋正規化句末 ≤5 字（整句 ≤5 用整句）尾詞長度 ≥2、首字非名冊姓氏、字尾為部／處／組／科／室
  **或**末字任一讀音 ∈ `{bu, chu, zu, ke}`（含多音字全部讀音，`shi` 維持排除）→
  `fallback`（reason `unknown-dept`，播 `not-found`）→ 總機，**不論 `routing_intent`、
  attempt 1/2 都適用**。觸發案例（部署實撥 2026-12-19 19:36）：「请帮我借管理部」——
  客氣話綴使整句 7 字超出舊上限，且「接」被 STT 聽成同音「借」、字面路由詞比對不認，
  原本走 `hangup`（`no-intent`）；「请帮我转接管理部」——聽對路由詞反而走
  `no-candidate-retry` 多耗一輪才 `no-candidate-giveup`。行為翻轉：「转接管理部」第 1 輪
  由 `no-candidate-retry` 改判 `unknown-dept`；L1 #18 `dept-answer-wrong-sc` 第 2 輪
  「人事部」（部門被忽略後 `dept=None`）reason 由 `no-candidate-giveup` 改為
  `unknown-dept`，`action=fallback` 不變；342 題 eval 指標零漂移（無新命中樣本），
  L1 21 通全通過。同步 `docs/decision-logic.md`、`docs/evaluation.md` §6.2、
  `docs/agi-protocol.md`、`docs/dialplan.md`、`docs/calls.md`、`GLOSSARY.md`、
  `data/call_script.json` 與測試；`core.py` 零改動。
- **未登記部門形狀加音尾（`unknown-dept` 接住同音錯字）**：規則 (a0) 的未登記部門形狀由
  「字尾」擴為「字尾**或音尾**」——字尾維持部／處／組／科／室五字；音尾收末字任一讀音
  （無聲調，含多音字全部讀音）∈ `{bu, chu, zu, ke}`；`shi` 刻意排除（師／市／是／事同音，
  收進來會把「老師」「工程師」類短句誤轉總機）。觸發案例：實撥「管理部」被 STT 聽成
  同音錯字「館李不」（guan-li-bu 三音全對、字全錯），原本 `no-intent` 掛線；改後走
  `fallback`（reason `unknown-dept`，播 `not-found`）→ 總機。其餘條件（2–5 字、無候選、
  無路由意圖詞、非姓氏開頭、第一輪）不動。同步 `docs/decision-logic.md` 規則 0、
  `GLOSSARY.md`、`docs/agi-protocol.md`、`docs/dialplan.md`、`docs/calls.md` 與測試。
  L0 golden 無漂移。
- **未登記部門名 → 總機（`unknown-dept`）**：名冊沒有的部門名不再被當騷擾電話掛線。
  規則 (a0) 新增例外：整句（正規化後）2–5 字、以部／處／組／科／室結尾、無候選、
  無路由意圖詞、非姓氏開頭 → `fallback`（reason `unknown-dept`，播 `not-found`）；
  對齊 (a0b)「聽錯不是來電者的錯」先例。實撥觸發案例「管理部」「设计部」（簡體經
  `core.normalize` 轉繁後判定）原本 `hangup`（`no-intent`）＋goodbye，來電者明確在找
  部門卻被當騷擾電話；亂句（「你們便當店了嗎」，無部門後綴）維持 `no-intent` 掛線，
  防騷擾設計不動，姓氏開頭殘留（「王大明」）維持重問。同步 `docs/decision-logic.md`
  規則 0、`docs/agi-protocol.md`、`docs/calls.md`、`scripts/jev_probe.py`（新 reason 映
  L2）與測試。L0 golden 無漂移。
- **批次 STT 故障一律落總機（政策翻案，與串流對齊）**：批次 provider
  （`elevenlabs-batch`／`openrouter`／`gemini`）營運期故障（壞 key、額度用盡、模型停用、
  斷網）不再讓來電者被掛線——`SttAuthError` 由 `hangup`＋goodbye 改為 `fallback`
  （reason `stt-auth`，不再播 goodbye）、`SttError`／`OSError` 由 `retry`（直到
  `DBN_TRIES` 用盡掛線）改為 `fallback`（reason `stt-error`）；空逐字稿維持 `retry`
  （`stt-empty`，來電者驅動），`stt_status` 觀測字串不變。觸發案例：無效模型 → 404 →
  `SttError` 重試兩輪後 dialplan 掛線；無效 key → 401 → `hangup`＋goodbye。理由：
  營運期故障必須落到人（啟動已有 key fail-fast 把關）＋串流路徑 401 翻案前例＋
  website／README「連不出去＝每通 fallback 到總機，不是掛線」行銷承諾對齊。
  `docs/agi-protocol.md` §6 新增契約一致性條款（串流與批次電話層失敗語意必須一致；
  允許差異只有觀測分類字串——串流 `auth`／`ws`、批次 HTTP 碼；新增 provider 不得引入
  電話層行為分岔）；同步 `docs/agi-protocol.md` 批次段與 §8、`docs/operations.md`、
  `docs/dialplan.md`、`docs/architecture.md`、`tests/test_agi_batch.py`、
  `tests/test_agi_handler.py`。dialplan、三個 STT adapter、`core.py` 零改動。
- **Gemini Transcribe 1 實撥通過、接替 mai 定案**：2026-12-19 場次
  （`out/calls/gemini-transcribe/`）18 通 auto＋2 通 manual（#19 silence／#20 dtmf-operator
  未執行）、24 輪；`scripts/calls.py stats` 延遲 p50 2773ms／p95 3628ms／max 3726ms；
  `scripts/calls.py compare` 16/18 通過＋2 漂移（#4 `张好`→ fallback/surname-only、
  #15 `我要找李家荣。`→ route 2103，目標皆正確）＋0 未跑到／0 對不上／0 STT 崩壞；
  route 10/10 全對。冒煙全對含標點；中文辨識度：阿明 `阿明` 逐字全對（分水嶺）、
  陳美玲／小美／鄭博文／王先生逐字對，李佳蓉 `李家荣`、古廷瑋 `古亭伟` 同音變體。
  成本～$0.000053/s（$0.19/小時，官方定價換算），為 stepfun 的 1/3。定案理由＝保真
  首要：阿明分水嶺逐字全對、route 全對；代價＝延遲約 mai 的 4 倍（來電者多等約 2 秒，
  仍在 12 秒 timeout 內）。mai 改列前定案（延遲 680ms 最快、阿明靠拼音層兜底——延遲
  敏感場景的現成選項），stepfun 維持候選。同步 `docs/stt.md`（比較表、辨識度對照、
  建議配置改 `gemini`＋`gemini-transcribe-1`、fail-fast 建議值）與 `README.md`／
  `README.en.md` 建議配置段。

## 2026-12-18

### Added

- **Gemini Transcribe 1 批次 STT provider（`gemini`）**：`.env` 設
  `AGI_STT_PROVIDER=gemini`＋`AGI_STT_MODEL`（無預設、必填；缺了拒絕啟動）＋
  `GEMINI_API_KEY` 即可改用 Google 第一方 STT；與 `elevenlabs-batch`／`openrouter`
  同構的批次路徑（`result` 進門整檔轉錄、讀 `Record` 主檔、任何終端回音免疫），
  模型字串不寫死在 code（建議值 `gemini-transcribe-1` 記在 `docs/stt.md` §3），缺
  `GEMINI_API_KEY` 拒絕啟動。`dialname/stt_gemini.py` 以 inline base64
  單一請求 `POST /v1beta/interactions`（平面欄位 `type`／`data`／`mime_type`；不送
  `mode`＝verbatim、不送 keyterms），自報語言 `cmn-Hans-CN`（官方無 TW／Hant Mandarin
  變體；簡體輸出由 `core.normalize` 收斂）；401/403→`SttAuthError`（提
  `GEMINI_API_KEY`、不要重試）、400→`SttRequestError`、其他 ≥400→`SttError`。
  離線冒煙實際輸出（8 kHz 電話頻帶、真 API）：
  `uv run python stt_batch.py --audio sounds/zh/welcome.wav --stt-provider gemini --stt-model gemini-transcribe-1` →
  `{"file": "welcome.wav", "transcript": "您好，请说出您要找的部门或姓名。", "lang": null}`。
  決策層（`core.py` 評分／門檻／決策順序）零改動；同步 `docs/stt.md`（支援矩陣、實測
  比較表 gemini 列標「未實測」、切換片段、測試 SOP）、`README.md`／`README.en.md`、
  `docs/deploy.md`、`GLOSSARY.md`。

### Changed

- **`docs/glossary.md` 搬到根目錄 `GLOSSARY.md`**：對齊 agent skills（Matt Pocock 技能組）
  的領域詞彙表慣例——技能讀寫根目錄 `GLOSSARY.md`，搬遷可避免技能在根目錄另建第二份
  詞彙表。內容不變；`GLOSSARY.md` 對外連結改指 `docs/`，README×2、docs×6 的引用、
  `test_doc_contract.py` 的路徑與 `check_docs_links.py` 的掃描清單（`TOP_FILES` 加入
  `GLOSSARY.md`）同步。對指標無影響。
- **新增 agent 設定**：`AGENTS.md` 加 Agent skills 區塊＋`docs/agents/`（issue tracker＝
  local markdown `.scratch/`、triage 五預設標籤、domain docs 消費規則）；`.scratch/` 入
  `.gitignore`。對指標無影響。

## 2026-12-17

### Changed（行為變更）

- **agi.log 訊息全面英文化**：log 訊息、啟動失敗（`SystemExit`／`ap.error`）與會進 log 的
  例外訊息（名冊／aliases／部門驗證、STT 連線與批次 adapter、AGI 協議層、health 狀態行）
  統一為英文——`agi.sh start` 以 `nohup 2>&1` 把 stderr 一併寫進 agi.log，故 argparse 與
  例外訊息都在範圍內；`reload ok`／`roster:` 等 `agi.sh` grep 的關鍵字本來就是英文未動；
  CLI 報表輸出（`calls.py compare` 等）、`agi.sh` 終端 echo 與原始碼註解維持中文不變。
  測試斷言同步。
- **`openrouter` provider 移除預設模型**：`AGI_STT_MODEL` 缺了**拒絕啟動**
  （`agi_server` 啟動檢查＋`OpenRouterSttClient` 建構驗證雙層 fail-fast；`stt_batch`／
  `calls.py replay` 入口同樣強制）。動機：OpenRouter 是聚合器、模型矩陣會變，首個
  code 預設 `cohere/transcribe-2` 已被實撥淘汰——「切了 provider 忘設 model」原本
  會**靜默落在淘汰模型上**，是最危險的配置；現在啟動日誌直接報錯。已照建議配置
  （`openrouter`＋`AGI_STT_MODEL`）的部署零影響。`elevenlabs-batch` 維持 `scribe_v2`
  預設不變。同步：`docs/stt.md`、`docs/deploy.md`、`agi.sh` 註解、CLI help。

### Changed（回音事故診斷紀錄，非 code 變更——文件層的修正與同步）

- **Realtime side-wav 的提示音回音污染**（三場分離實驗定案）：ATA＋DECT 話機在
  iptel-to-iptel 路由下實撥 realtime，多數輪次（18/23）逐字稿被提示音尾巴污染
  （`哪一位`／`哪个部门的` 逐字命中台詞＝hybrid 電氣回音；`我姓宁/林/名` 變體＝
  DECT 聲學串音），實測造成 #3 misroute（2202≠2101，`silent_wrong` 違規）。
  **機制**：`MixMonitor` 旁路收音窗口比 `Record` beep 早開約 0.3–0.5 秒，會捕獲
  前一波播放經來話端返回的回音。**分離實驗**：同路由同話機下批次（Record 主檔）
  乾淨；同路由改 Firefox Web SIP Phone（WebRTC AEC）後 realtime 亦乾淨且 18/18 全綠
  （p50 231ms，`scribe_v3_live` 保真度最高——「阿明」「李佳蓉」逐字聽對）。
  路由（iptel-to-iptel）除罪，病灶＝**side-wav 窗口 × 無 AEC 終端**。
  **生產含意**：外線話務（PSTN／電信主幹／ATA/DECT）多屬無 AEC 類別，
  **對外線來電的部署應使用批次 provider**（`Record` 主檔對任何終端免疫）；
  realtime 保留給 Web SIP Phone 生態。已同步：`docs/dialplan.md`（已知限制新增回音段）、
  兩份 README（比較表新增 realtime 基準列——含 ElevenLabs 定價 $0.22/小時——＋辨識度
  對照新增欄位＋判準第四軸說明）、`docs/glossary.md` 新增 AEC 條目。
- README 兩版移除「量測結果」章節：342 題合成指標的蒸餾複本——完整定義、消融與合成資料
  警語本來就在 [`docs/evaluation.md`](docs/evaluation.md)，README 不再重複；無入站錨點。
- STT 資訊整併：新增 [`docs/stt.md`](docs/stt.md) 為單一入口（三 provider 支援矩陣、
  選模判準、實測比較表與辨識度對照、切換與部署語法、新模型測試 SOP）。README 兩版的
  STT 章節縮為摘要＋指連結；`deploy.md`／`operations.md` 移除重複的切換細節改指
  `stt.md`；文件導覽與 glossary 的 OpenRouter 條目補入口。
- README 兩版依「網路訪客視角」審查重整：開頭補與 Asterisk 內建 `Directory()` 的差異
  定位；適用表新增授權行（AGPL 傳染性）與 userman gloss；系統需求表前移至適用表之後
  （原在快速開始後，訪客投入部署才發現環境不符）；新增「先不上 PBX，本機看看」
  （`demo.py`／`trace.py` 離線體驗，不需 PBX 與 API key）；STT 摘要去測試數字化
  （改講性質，數字留在 `stt.md`）；已知限制全面白話化（旗標名下沉括號）。

### Added／Fixed（文件：日誌生命週期補全）

- **operations.md 日誌節新增「成長與清理」欄**：`agi.log` 手動模式 append-only、跨重啟累積、
  無自動輪換（清理用 `truncate`，勿 `rm`——進程續寫已刪 inode）；JSONL 按日分檔、無自動刪除
  （`wav` 檔名為 `eval.py`／`calls.py` 的 join key，屬個資、評測完人工清）；`agi.health.json`
  每秒原子覆寫免維護；`recordings/` 為唯一自動清理（sweeper）。動機：日誌的成長與清理責任
  先前零著墨，維運者無從得知 `agi.log` 會無限長。兩份 README 文件導覽改為多層級條列，
  維運項下新增「日誌檔成長與清理 → `operations.md#logs`」子條目。
- **Fixed：operations.md systemd 驗證步驟的殘留指令**：`grep "roster: source" out/agi.log`
  在 systemd 模式下無此檔（stderr 進 journald），改為 `journalctl -u dial-by-name-agi`。

### Fixed（文件：全庫表述審閱修正）

- **移除不可考的斷言與決策引註**：operations.md 拿掉「2026-11-25 裁定」（CHANGELOG 屬歷史
  紀錄，不作決策依據），agi-protocol／dialplan 的同型裁定引註一併移除；README「回應最快、
  辨識最準」改中性「回應快、辨識準」；architecture／dialplan「等待接近 0」改定性
  「通常不需再等」；architecture「換 20 個姓氏」改示意「幾十個常見姓氏」；
  decision-logic「遠比對姓名可靠」改「通常比對開放集合的姓名可靠」。
- **補全與斷層收斂**：README 通話流程 `decide()` 補全六種動作（原漏 `retry`／`fallback`）；
  快速開始結尾明示「dialplan 未貼上，撥入還不會進到本服務」；「旁路 wav」首現補
  `MixMonitor` 說明、「金絲雀」補定義、「top-k」改白話。
- **去重複**：operations.md 的 systemd pid 判定三處→刪注意事項重複條；`reload failed`
  三處→人員異動第 4 步改指排障；`foreground` 語意與 code 註解逐字重複→只留背景模式資訊。
- **口語句清理**：「就是這個」「長成什麼樣子」「輸出長相」「不是加分項」「萬靈丹」
  「在它眼裡」「語意零新發明」「其實是」「貼上的話」「等於白給」「打平」改書面語；
  CHANGELOG 既有歷史條目不回溯修改。

## 2026-12-16

### Added

- `README.md`／`README.en.md` 新增「STT 模型實測比較」章節：OpenRouter 批次、
  `language=zh` 基線上的實撥結果（`cohere/transcribe-2` 淘汰、`microsoft/mai-transcribe-2.5`
  定案）、判準三條（短音熱區／中文同音詞可接受、跳外語即淘汰／聲學保真度為準）
  與新模型測試 SOP（冒煙→快篩 8 通→全場 19 通→更新表）。日後測新模型照表追加。
- `stepfun/stepaudio-3-asr-max` 全場實測通過（17/18＋1 路徑漂移、目標皆正確；#15 首撥為
  人工失誤重撥，不計模型帳）：26 輪零外語、零空轉錄、零幻覺，且是唯一聽對「阿明」本字的
  模型（mai 同音 `阿门`／`阿民` 靠拼音層接住；cohere 不可用詞）。README 比較表新增其列與
  「中文辨識度對照」逐字稿表：其餘難字 mai 與 stepfun 打平，mai 延遲快 2.4 倍，判定＝
  高保真候選（mai 維持定案）；判準第 3 條同步改為「保真度首要、延遲次之、成本不構成因素」。
  辨識度表與 2026-12-17 節的 realtime 欄位同批落地（repo 歷史上兩節描述同一 diff 的切面）。

### Changed

- 部署帳號模型 `asterisk` → `root`（AGI 服務與部署樹管理**同帳號**，文件帳號＝服務帳號）。
  動機：FreePBX 開機 `fwconsole chown` 對 `/var/lib/asterisk` 樹遞迴 `stripExecute()`，
  uv 裝在該樹下（asterisk 家目錄）exec bit 會被拔——部署樹搬 `/opt` 已解決樹本身
  （2026-12-10），但 uv 本體仍在轟炸範圍；服務與管理切 root 後 uv 落在 `/root`，
  暴露自然消除。既有部署遷移：uv 複製 `/usr/local/bin`、`UV_PYTHON_INSTALL_DIR` 搬出
  asterisk 家目錄、`chown -R root:root`（`recordings/` **除外**，維持 asterisk 可寫——
  Asterisk daemon 的 `Record()`／`MixMonitor()` 寫入點，chown root＝錄音失敗）。
  同步改：`docs/deploy.md`（前提表、帳號段擁有權矩陣、clone／權限步驟、遷移四步）、
  `docs/operations.md`（systemd `User=root`、`.env` owner、啟停帳號）、
  兩份 README 快速開始。對指標零影響（純部署面變更）。

### Fixed

- OpenRouter 批次 STT 補送 `language=zh`（multipart 從 `file`＋`model` 擴為三欄位）。
  兩輪實撥證明不自報語言時，模型的自動偵測會把**短音**幻聽成跨語言同音詞：
  「阿明」被 `cohere/transcribe-2` 轉成阿拉伯文 `آمين`、`microsoft/mai-transcribe-2.5`
  轉成韓文 `아멘`（都是 "amen"）。ElevenLabs 兩路徑（realtime 的 `language_code=zh`、
  批次的 `language="zh"`）本來就固定 zh，此次是把 OpenRouter 路徑補齊 parity。
  注意：OpenRouter models API **沒有任何模型正式宣告** `language`（實測六個模型皆
  200 接受、零 400），屬未文件化 passthrough；`language=None`／空字串可不送。
  `keyterms`／`response_format` 維持不送。對指標的影響：修正 alias 情境
  `alias-unique` 的 hangup 漏接（待實撥 #11 驗證），其餘決策路徑不變。

## 2026-12-12

### Added

- STT provider／模型可切換（正式通話＋離線工具鏈）：
  - `agi_server.py` `--stt-provider {elevenlabs-realtime,elevenlabs-batch,openrouter}`
    （預設 `elevenlabs-realtime`，現行行為零變更）＋`--stt-model`；`.env` 的
    `AGI_STT_PROVIDER`／`AGI_STT_MODEL` 經 `scripts/agi.sh` 轉傳（與 `AGI_PBX_DB` 同款，
    回滾＝拿掉那行重啟）。批次 provider 缺對應 key → 拒絕啟動。
  - 批次模式兩相協議：`start` 只登記 session（不開 WS），`result` 整檔轉錄後走既有
    `handle_turn`——失敗語意零新發明（401→`hangup`、錯誤／空→`retry`、未預期→
    `fallback`）。dialplan 不變；來電者在 processing 播音後多等轉錄時間（批次 HTTP
    逾時 12 秒，低於 AGI handler 25 秒 deadline，上層仍有 `AGISTATUS` 安全網）。
  - `dialname/stt_openrouter.py`：OpenRouter 批次 adapter（OpenAI 相容 multipart、
    只送 `file`＋`model`——任何模型都吃的最小參數集、Bearer `OPENROUTER_API_KEY`；
    401/403→`SttAuthError`、400→`SttRequestError`）；`make_stt_client()` 工廠；
    `stt_batch.py`／`scripts/calls.py` 加 `--stt-provider`／`--stt-model`（OpenRouter
    不支援 keyterms，警告後忽略）。換模型＝改 `AGI_STT_MODEL` 一行，查可用模型：
    `curl -fsS https://openrouter.ai/api/v1/audio/transcriptions/models`。
  - JSONL 逐輪記錄加 `stt.provider`／`stt.model`；批次輪次刻意不寫 `stream` 鍵，
    `calls.py stats` 以此分類並輸出 per-provider 延遲行（實撥 A/B 的量測儀器）。
  - 為什麼：不改程式即可 A/B 其他 ASR 供應商與模型，實撥品質證據直接餵後續決策。
    L0 342 題與決策層不變（251→289 全綠，新增皆為 provider／批次模式測試；
    `core.py`／`decision.py`／dialplan 零改動）。

## 2026-12-10

### Changed

- 部署文件的預設部署樹由 `/var/lib/asterisk/dial-by-name` 改為 `/opt/dial-by-name`
  （`README`、`README.en.md`、`deploy.md`、`calls.md`、`operations.md` 的 systemd 範例、
  dialplan 範例的 `DBN_WAV`）。原因：`/var/lib/asterisk` 是 FreePBX web 帳號（`asterisk`）的
  家目錄，開機時 `freepbx.service` → `fwconsole start` → `fwconsole chown` 會對它遞迴重設權限
  ——目錄 0755、**檔案 0644**（`Chown.class.php` 的 `rdir` 對 `$web['dir']` 套
  `stripExecute()`，即 `mode & ~0111`）。實測：放在那底下的程式碼樹開機後 `scripts/*.sh`
  由 755 變 644，`git pull` 因整批 mode-only 變更被拒絕（`error: Your local changes ...
  would be overwritten`），`.venv/bin/` 的 entry point 也會失效。`/opt` 需 root 建一次目錄
  （`sudo mkdir -p /opt/dial-by-name && sudo chown asterisk:asterisk /opt/dial-by-name`）。
  不改程式行為，342 題指標與 20 通劇本不變。

## 2026-11-28

### Removed

- 語音測試網頁（web voice）相關實作已拆出為獨立專案 `sip-web-phone`（定位 Web SIP Phone）：
  `web_voice/`、`DESIGN.md`、`tests/test_web_voice.py`（48 題）與 `.plan/` 三份計畫／交接文件
  一併移出；G1/G2/G3 開發紀錄詳見新 repo 的 CHANGELOG。本 repo 回到不含 web voice 的
  241 passed 基線；`dialname/`／AGI／dialplan／`core.py` 與既有憑證均未改動。

## 2026-11-26

### Changed

- 文件資訊架構重寫：README 首屏改為決策導向，docs 重整為 10 份單一職責文件（`deploy`／`operations`／
  `architecture`／`decision-logic`／`agi-protocol`／`sounds`／`evaluation` 等）與 `CONTRIBUTING.md`；
  `AGENTS.md` 只留 agent 契約與地圖。部署主線只走 `git clone`，不進版控的資產（音檔、`.env`、
  `aliases.json`）以 `scp` 傳輸或在主機上建立。`CHANGELOG.md` 改為日期分組、不再推進版本號。
  不改程式行為，342 題指標與 20 通劇本不變。

### Security

- `.gitignore` 補上 `data/aliases.json`、`sounds/zh/*.wav`、`sounds/zh/manifest.json`、`recordings/`
  ——正式名冊與音檔含真名／再散布限制，repo 只留範本。

## 2026-11-25

### Added

- 專案封面圖 `assets/cover.html`（中文，骨白 × 硃砂）與 `assets/cover-en.html`（English，深藍底），
  各附 2560×1440 的 `cover.png`／`cover-en.png`。以 diagram-design（type-process 語法）繪製的
  四層 × 五階段流程圖（電話層／AGI 服務／決策核心／名冊 × 收音・轉錄・收斂・決策・執行），
  供簡報與 README 使用；決策層在本機完成的說法以副標呈現，圖中不畫對外模型呼叫。
- README：新增「服務管理與開機自啟」章節——手動 `scripts/agi.sh` 為正式模式（2026-11-25 裁定不實裝 unit），
  另載選用 systemd unit 全文與安裝驗證步驟。
- FastAGI 兩相協議：`AGI(...,start,...)` 登記旁路 session 並立即返回，
  `AGI(...,result,...)` 等 transcript（≤3 秒）、決策、回寫六個 `DBN_*`。
- TTL sweeper：沒走到 `result` 的分支（按 0／掛斷／錄音錯誤／閘滿 stub）在 20 秒後
  close WS 並刪除旁路檔與 `Record` 檔；`out/agi.health.json` heartbeat 供
  `scripts/agi.sh status` 判定 sweeper 存活（含 active session 數與最近 JSONL 時間）。

### Changed

- **文件重構**：README 收斂為唯一部署主線（`git clone` 部署樹＋目錄權限／`.env`／`aliases.json`／
  音檔／dialplan／啟動／冒煙依序成鏈）、`docs/dialplan.md` 只留 dialplan 本體（片段、`DBN_*`、
  按鍵語意、失敗分派）、移除 PoC 驗收清單；人員異動與故障演練移到 README「服務管理與開機自啟」。
  部署以 asterisk 帳號直接執行（免 sudo；`fwconsole` 與 systemd 安裝除外）；開發流程指令以
  `AGENTS.md` §4 為單一來源。
  部署主線改為部署主機單一視角、新增先期條件、目錄／帳號改「建議＋條件」；開發流程獨立成章。
- **STT 改邊錄旁路（Realtime）**：dialplan 只新增三行（`start` AGI、`MixMonitor(,r(...))`、
  無條件 `StopMixMonitor`），`Record(...,4,10,...)` 與 beep／靜音／`#`／按 0 語意不變。
- **401／403 改落總機**（原 PoC 為 `hangup`）：系統故障必須落到人。
  沉默來電（無 commit 且無 partial）仍走 `retry`，不灌總機。
- 通話 wav 在 `result` 或 TTL 到期即刪；JSONL 保留檔名（`eval.py --calls` join key）。
- 文件同步 Phase C：calls.md 收證步驟（wav 即刪下不再拉 `recordings/`）、dialplan.md §3.5
  指向 README、AGENTS/README 狀態標頭（兩相 AGI＋Realtime）、auth 映射維持現狀之註記。

### Removed

- `agi_server.py` 的 `--stt-timeout`／批次 `SttClient` 依賴（離線工具仍用 `handle_turn`）。

### Fixed

- **`normalize()` 的 `PUNCT_RE` 補 ASCII 句點 `.`**：Realtime STT 常輸出
  「呃......徐先生。」「啊......鄭博文。」，`normalize()` 之後殘留「呃......」，
  `_strip_fillers` 剝掉「呃」便停在 `.`，`NOISE_PREFIXES`／稱謂／姓氏前綴全部失效，
  姓名檢索 0 候選（部門偵測是子字串掃描，不受影響）。342 題指標與 20 通劇本不變。

## 2026-11-24（首次公開）

> 當時標記為 `0.1.0`；此後不再推進版本號。

首次公開。這個版本是從內部 PoC 抽取的（來源與範圍見 `docs/provenance.md`），
功能面與 PoC 結案時一致，差別在文件重建與去識別。

### Added

- 中文姓名比對層：NFKC 正規化、OpenCC 簡→繁、漢語拼音（含破音字變體）、模糊音
  （zh/z、n/l、eng/en、ü/u）、六項加權評分、首音節索引桶。
- 決策層：十條固定順序的決策樹、澄清階梯（問部門／請說全名）、alias 政策、
  第二輪 `DBN_CANDS` 收斂、掛線與總機政策。
- FastAGI 單輪處理器（`dialname/agi.py`）與 threaded server（`agi_server.py`，SIGHUP 原子重載）。
- ElevenLabs Scribe v2 STT adapter（`dialname/stt_client.py`）與批次／重播工具（`stt_batch.py`）。
- 正式名冊入口（`dialname/pbx_directory.py`）：FreePBX userman＋`aliases.json` sidecar＋
  `departments.json`，含孤兒檢查（`scripts/check_aliases.py`）。
- 量測工具：`eval.py`（342 題、16 指標、門檻掃描、`--calls` 吃真實通話日誌）、
  單句除錯（`trace.py`）、通話狀態展示（`demo.py`）。
- 劇本回歸工具鏈（`scripts/calls.py`：`table`／`check`／`compare`／`truth-out`／`replay`／`update`）
  與 20 通劇本協議（`docs/calls.md`）。
- 可達面掃描（`scripts/jev_probe.py scan`）：把 `decide()` 的 reason 映射成 L1–L4，
  L4 非空即「是否該重開外部模型」的重開訊號。
- 文件：`docs/design.md`（設計與理由）、`docs/dialplan.md`（部署與手動驗收）、
  `docs/glossary.md`、`docs/io-mapping.md`、`docs/calls.md`、`docs/provenance.md`、`ROADMAP.md`、
  `SECURITY.md`、`AGENTS.md`。
- 授權：AGPL-3.0-or-later。

### Changed

- **決策層零外部模型存取**。原本在「本地收斂不了的多候選」那一段會把候選交給外部分類器；
  可達面掃描顯示該分支在全部現有語料的可達率是 0，委派機制（adapter、payload 契約、
  `--jev-live` 入口）整個移除，行為等價（golden 逐題 hash 未變）。
  理由、證據與重開條件見 `docs/design.md` §4。
- 提示音不再隨 repo 散布：repo 內沒有 `sounds/`，部署位置為
  `/var/lib/asterisk/sounds/dbn/zh/`，清單以 `scripts/check_sounds.py` 的 `EXPECTED` 為準。
- `docs/dialplan.md` 修正音檔部署路徑（原本寫 `/var/lib/asterisk/sounds/zh/`，少一層 `dbn`，
  會導致 `Playback` 全無聲且無明顯報錯）與提示音數量（19）。

### Removed

- 開發日誌（逐日取捨脈絡）、通話劇本的人工紀錄檔與內部計畫：改由 `docs/design.md`＋
  `CHANGELOG.md`＋`docs/calls.md` 承接；逐日脈絡留在維護者的私有 archive。
- 真實通話語料、錄音與 truth.csv：不入公開樹（含個資）。

### Security

- 公開前掃描：API key／密碼／私鑰 0 筆、真實姓名與分機 0 筆、絕對路徑 0 筆。
- `.env`（含 key）與 `data/aliases.json`（含真名）都不入版控；權限 600。
