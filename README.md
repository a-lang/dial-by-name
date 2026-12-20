# dial-by-name

**中文** | [English](README.en.md)

**「您好，請說出您要找的部門或姓名。」**

[FreePBX](https://osslab.tw/books/asterisk/chapter/freepbx)／[Asterisk](https://osslab.tw/books/asterisk) 的中文「說姓名／部門 → 轉分機」層：在本機用拼音比對收斂候選、必要時只追問一次，
再把決策交給 dialplan 轉到正確分機。Asterisk 內建的 `Directory()` 做不到的正是本專案的
核心難點——中文同音姓名的模糊拼音比對與追問。**名冊與決策完全留在本機**，轉接前
也不播報姓名或號碼。

![封面：四層（電話層／AGI 服務／決策核心／名冊）× 五階段（收音・轉錄・收斂・決策・執行）流程](assets/cover.png)

## 適用與不適用

| 情境 | 支援程度 |
|---|---|
| FreePBX 上「講中文名字／部門 → 分機」 | ✅ 本專案的目標情境 |
| clone 完就能用 | ❌ 參考實作；userman（FreePBX 使用者目錄）／dialplan／19 支音檔要自己接 |
| 英文姓名、多語系 | ❌ 目前只做中文 |
| 語音完全不外送 | ⚠️ 只有語音轉文字（STT）外送（ElevenLabs；`.env` 可切 OpenRouter／Gemini）；決策 100% 本地 |
| 高併發 | ❌ 同時處理上限 4 通、session 20 秒逾時自動清理（見已知限制） |
| 商用整合 | ⚠️ AGPL-3.0-or-later——copyleft 授權（傳染性），商用整合先讀 [`LICENSE`](LICENSE) |

## 系統需求

| 需求 | 說明 |
|---|---|
| FreePBX／Asterisk 22+ | dialplan 貼 `extensions_custom.conf`；名冊走 FreePBX userman |
| `uv`＋Python 3.11 | 部署樹的 `.venv` 由 `uv sync` 產生 |
| 對外 443（`elevenlabs-realtime` 走 WSS 到 `api.elevenlabs.io`；批次只走 HTTPS：`elevenlabs-batch` 到 `api.elevenlabs.io`、`openrouter` 到 `openrouter.ai`、`gemini` 到 `generativelanguage.googleapis.com`） | 唯一外部依賴；連不出去＝每通 `fallback` → 總機。批次 provider 啟動時另驗模型／key／網路，失敗拒絕啟動；期間來電由 dialplan `AGISTATUS` 安全網送總機（見 [`deploy.md`](docs/deploy.md#start-canary) §8） |
| `ELEVENLABS_API_KEY` | 只寫部署樹的 `.env`：權限 600、不入版控 |
| `OPENROUTER_API_KEY` | 僅 `AGI_STT_PROVIDER=openrouter` 時需要；同樣只寫 `.env`、權限 600 |
| `GEMINI_API_KEY` | 僅 `AGI_STT_PROVIDER=gemini` 時需要；同樣只寫 `.env`、權限 600 |
| DB 唯讀存取 | `/etc/freepbx.conf` 可讀，或 `.env` 的 `DBN_MYSQL_*` 四鍵；兩邊都不成＝拒絕啟動 |
| `recordings/` 可寫 | `Record()`／`MixMonitor()` 不會自建目錄；不存在＝錄音失敗 |

## 通話流程

```
1. dialplan 播 welcome、Record() 收音；AGI start 登記 session 後立即返回
2. dialplan 播 processing，AGI result 轉錄：`elevenlabs-realtime`（串流）讀收音結束後的旁路 wav（`MixMonitor` 邊錄副本）尾段；批次 provider（`elevenlabs-batch`／`openrouter`／`gemini`）讀 `Record()` 主檔整檔
3. AGI 把 WAV 送 STT → 逐字稿（唯一外送；ElevenLabs Realtime，`.env` 可切批次 provider）
4. core 在本機做正規化、拼音、模糊音 → 把名冊縮到少數候選（最多保留 20 人進入決策）
5. decide() 給出六種動作：route／route_dept／ask／retry／fallback／hangup
6. dialplan 依 DBN_* 轉接、播下一句或送總機
```

- **AGI（Asterisk Gateway Interface，Asterisk 閘道介面）只做 STT＋決策**：收音、播音、轉接、回合計數全在 dialplan——跨輪狀態只有一處，
  AGI 壞掉時 dialplan 仍有 `AGISTATUS` 安全網。
- **決策不進語言模型**：`decide()` 沒有委派參數；候選清單不外送，
  比對純靠拼音與字串、本地瞬時完成。
- **不猜測**：發音分不開的候選，第一輪先問部門或全名；第二輪仍分不出就轉總機
  （決策順序見 [`docs/decision-logic.md`](docs/decision-logic.md)）。

## 先不上 PBX，本機看看

部署前就能體驗決策層（不需要 PBX、不需要 API key；用 40 人合成名冊）：

```bash
uv run python demo.py       # 固定案例：逐字稿 → 正規化 → 候選 → 決策，一層層印出來
uv run python trace.py "我要找业务部的汪伟"   # 單句除錯：顯示一句話經每層處理後的中間結果
```

輸出符合預期後，再繼續部署。

## 快速開始

在 PBX 上以 `root` 帳號操作；完整指令與失敗排查在 [`docs/deploy.md`](docs/deploy.md)。
以下六步都在部署樹 `/opt/dial-by-name` 內執行。

**1. 取得程式碼**（約 1 分鐘）

```bash
mkdir -p /opt/dial-by-name
git clone <repo-url> /opt/dial-by-name
cd /opt/dial-by-name
```

不要放 `/var/lib/asterisk` 底下：FreePBX 開機會把樹內檔案 chmod 0644（見 [`deploy.md#account`](docs/deploy.md#account)）。
預期：`ls pyproject.toml uv.lock` 兩個檔名都在。

**2. 建 `.venv`**（約 2 分鐘）

```bash
uv sync
```

預期：`.venv/bin/python -V` → `Python 3.11.x`。

**3. 建可寫目錄**（10 秒）

```bash
mkdir -p recordings out/calls
chown asterisk:asterisk recordings   # 唯一例外：Asterisk daemon 寫
chmod 0770 recordings
chmod -R 0770 out
sudo -u asterisk touch recordings/.probe   # recordings 以 asterisk 驗（daemon 寫入點）
touch out/calls/.probe                      # out/ 以 root 驗（AGI 服務寫入點）
rm -f recordings/.probe out/calls/.probe
```

預期：兩個 `touch` 都不報錯；報錯＝對應的寫入者寫不進去。`recordings/` 給 Asterisk
daemon（asterisk 帳號）寫，其餘 root——擁有權矩陣見 [`deploy.md#account`](docs/deploy.md#account)。

**4. 寫 `.env`**（約 1 分鐘）

```bash
tee .env >/dev/null <<'EOF'
ELEVENLABS_API_KEY=
AGI_PBX_DB=1
AGI_SOURCE_DIRECTORY="Test Directory"
EOF
chmod 600 .env
```

`AGI_PBX_DB=1`＝名冊改讀 FreePBX userman；`AGI_SOURCE_DIRECTORY` 填你 userman 裡實際的
目錄名（範例的 `Test Directory` 只是示意）。
`ELEVENLABS_API_KEY` 用編輯器填，不進指令行；含 `DBN_MYSQL_*` 四鍵與 STT provider 切換（`AGI_STT_PROVIDER`）的完整範本見 [`deploy.md#env`](docs/deploy.md#env)。
預期：`ls -l .env` 權限 `-rw-------`。

**5. 放 19 支提示音**（約 5 分鐘）

這 19 支音檔 repo 不含，要**自己錄音或 TTS 合成**（每支該念什麼、何時播見 [`sounds.md`](docs/sounds.md)）；
下面只是把做好的檔案放上去。PBX 上先建目錄：

```bash
mkdir -p /var/lib/asterisk/sounds/dbn/zh
```

在開發機（有 repo 與 `uv` 環境的那台）先驗格式，再上傳：

```bash
uv run scripts/check_sounds.py <音檔目錄>
scp <音檔目錄>/*.wav root@<pbx>:/var/lib/asterisk/sounds/dbn/zh/
```

預期：`OK: 19 個音檔齊全且格式正確`；PBX 上 `ls /var/lib/asterisk/sounds/dbn/zh/*.wav | wc -l` 回 `19`。

**6. 啟動與金絲雀驗證**（10 秒）

```bash
scripts/agi.sh start
tail -n 5 out/agi.log
```

預期：`started pid <pid>  listen 127.0.0.1:4573` 與
`roster: source='…' people=N aliases=M departments=D`。這步即「金絲雀」：以 log 的
`roster:` 行確認名冊載入無誤。

到這裡服務已啟動，但**撥入還不會進到本服務**——dialplan 尚未貼上。收尾三步都在
[`deploy.md`](docs/deploy.md)：userman 模式的 `data/aliases.json`（第 5 步）、dialplan 片段
（第 7 步）、冒煙撥話（第 9 步）。

## STT 模型與 provider

支援四種 STT provider：

- **`elevenlabs-realtime`**——不設＝預設；串流，邊收音邊轉錄
- **`elevenlabs-batch`**——批次；轉完收音再整檔轉錄
- **`openrouter`**——批次；模型必填、無預設
- **`gemini`**——批次；模型必填、無預設（`AGI_STT_MODEL`，建議 `gemini-transcribe-1`）

**建議配置＝`gemini`＋`gemini-transcribe-1`**：對終端類型零假設、聲學保真首要，實測見
[`docs/stt.md`](docs/stt.md)。批次 provider 啟動時先驗模型、金鑰與對外網路，失敗拒絕啟動；
啟動失敗期間來電由 dialplan 的 `AGISTATUS` 安全網送總機（見
[`docs/deploy.md`](docs/deploy.md#start-canary) §8）。
`elevenlabs-realtime` 回應快、辨識準，但需要來電端具備回音消除——傳統話機與外線
沒有，提示音回音會混入辨識甚至轉錯分機，因此**接聽外線時應使用批次 provider**。

支援矩陣、實測比較表、辨識度逐字稿對照、切換語法與測試新模型的 SOP，
見 [`docs/stt.md`](docs/stt.md)。

## 已知限制

- **真實 STT 錯誤率未量測**：8 kHz 電話窄頻上的中文姓名辨識有多準，要靠你自己的錄音驗證——
  repo 內的測試數字全部來自合成測資，只當回歸訊號看。
- **候選姓名不播報**：轉接前念出「您要找的是王偉嗎？」所需的功能尚未提供
  （`disclose_names` 旗標與四支固定提示音未實作，見 [`sounds.md`](docs/sounds.md)）。
- **辨識提示詞（keyterms）未啟用**：把名冊姓名先提供給 STT 作辨識提示的功能還沒開，
  實際效果未經 A/B 驗證。
- **話務量上限**：同時最多 4 通在處理；更多話務會直接落總機（不是掛線）。
- **錄音殘留 20 秒內清除**：session 的暫存 wav 由清理程序自動刪；服務被強制殺死
  （`kill -9`）後沒有外部清理器。

完整清單與失敗觀測面見 [`docs/evaluation.md#limits`](docs/evaluation.md#limits)。

## 文件導覽

- **部署**
  - 先期條件與 10 步主線 [`docs/deploy.md`](docs/deploy.md)
  - dialplan 片段 [`docs/dialplan.md#snippet`](docs/dialplan.md#snippet)
  - 19 支台詞 [`docs/sounds.md`](docs/sounds.md)
- **維運**
  - 啟停與 health [`docs/operations.md`](docs/operations.md)
  - 人員異動 [`operations.md#roster`](docs/operations.md#roster)
  - 日誌檔成長與清理 [`operations.md#logs`](docs/operations.md#logs)
  - 20 通劇本 [`docs/calls.md`](docs/calls.md)
- **理解與改規則**
  - 架構與隱私 [`docs/architecture.md`](docs/architecture.md)
  - 決策順序與門檻 [`docs/decision-logic.md`](docs/decision-logic.md)
  - AGI 契約 [`docs/agi-protocol.md`](docs/agi-protocol.md)
  - 開發環境與回歸紀律 [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **STT provider 與模型**：支援矩陣、實測比較、切換與測試 SOP [`docs/stt.md`](docs/stt.md)
- **查名詞**：欄位、列舉、常數與縮寫 [`GLOSSARY.md`](GLOSSARY.md#abbreviations)

## 授權與來源

AGPL-3.0-or-later（見 [`LICENSE`](LICENSE)）。本 repo 是內部 PoC 的公開抽取版，
名冊與測資都是合成資料。第三方依賴：`pypinyin`／`rapidfuzz`（MIT）、
`opencc-python-reimplemented`（Apache-2.0）、`httpx`（BSD-3-Clause）、
`pymysql`（MIT）。安全回報見 [`SECURITY.md`](SECURITY.md)，變更紀錄在
[`CHANGELOG.md`](CHANGELOG.md)，下一步在 [`ROADMAP.md`](ROADMAP.md)。
