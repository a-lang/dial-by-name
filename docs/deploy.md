# 部署：從 clone 到第一通電話

本檔從 `git clone` 走到第一通電話：先期條件、部署樹、`.env`、音檔、dialplan、啟動與更新。開始前需要 FreePBX 22+、可 SSH 的 `root` 帳號，以及 19 支提示音（repo 不含音檔）。

全程在**部署主機**上、cwd 一律部署樹；每一步的產物就是後續步驟引用的路徑。
本檔預設以 `root` 執行：部署樹管理與 AGI 服務**同一帳號**（文件帳號＝服務帳號，
避免雙帳號檔案歸屬打架）。唯一例外是 `recordings/`——Asterisk daemon（`asterisk`
帳號）的寫入點，**維持 asterisk 可寫**；音檔目錄 `/var/lib/asterisk/sounds`、`/etc/asterisk`
本為 asterisk 所有，root 皆可讀寫，不需動。
決策層沒綠的版本不要接電話；開發端回歸見 [`CONTRIBUTING.md`](../CONTRIBUTING.md)。

<a id="prereq"></a>
## 先期條件

開工前這九項要先成立。缺哪一項，對應那一步就會失敗——不是「先做，之後再補」。

| # | 條件 | 說明 |
|---|---|---|
| 1 | FreePBX＋Asterisk 22+ | dialplan 貼 `extensions_custom.conf`；名冊走 FreePBX userman（`AGI_PBX_DB=1`＋`AGI_SOURCE_DIRECTORY`） |
| 2 | `git`＋`uv` | `git --version && uv --version`。缺 `uv`：`curl -LsSf https://astral.sh/uv/install.sh \| sh`（裝完重開 shell） |
| 3 | 服務帳號 | **`root`**（部署樹管理與 AGI 服務同帳號）；`recordings/` 例外維持 asterisk 可寫，見下節矩陣 |
| 4 | 操作帳號＝`root` | 部署全程以 root 直接操作；`fwconsole` 本來就只有 root 能跑 |
| 5 | 對外 443（`elevenlabs-realtime` 走 WSS 到 `api.elevenlabs.io`；批次 provider 只走 HTTPS：`elevenlabs-batch` 到 `api.elevenlabs.io`、`openrouter` 到 `openrouter.ai`、`gemini` 到 `generativelanguage.googleapis.com`） | 唯一外部依賴；連不出去＝每通 `fallback` → **總機**（不是掛線）；批次 provider 啟動探測失敗則拒絕啟動，期間來電經 dialplan `AGISTATUS` 安全網送總機 |
| 6 | 本機 `127.0.0.1:4573` | Asterisk→AGI 走 loopback、僅本機；不必開防火牆，也不要對外 listen |
| 7 | DB 唯讀存取 | `/etc/freepbx.conf` 可讀（root 恆可讀），或 `.env` 補齊 `DBN_MYSQL_*` 四鍵；兩邊都不成＝拒絕啟動 |
| 8 | FreePBX 設定面 | `DBN_OPERATOR` 的落點（總機分機／ring group）、Inbound Route／Custom Destination；貼法見 [`dialplan.md#snippet`](dialplan.md#snippet) |
| 9 | `ELEVENLABS_API_KEY`（批次 provider 另依所選備 `OPENROUTER_API_KEY`／`GEMINI_API_KEY`） | 只寫進部署樹的 `.env`（第 4 步），不進指令行、不進版控 |

<a id="account"></a>
## 部署目錄與服務帳號

**目錄：`/opt/dial-by-name`**。**不要**放在 `/var/lib/asterisk` 底下：那是 FreePBX web 帳號
（`asterisk`）的家目錄，開機時 `freepbx.service` → `fwconsole start` → `fwconsole chown`
會對它**遞迴重設權限**——目錄 0755、**檔案 0644**（實作見
`/var/www/html/admin/libraries/Console/Chown.class.php`：`$home = $web['dir']` 以 `rdir` 套
`stripExecute()`，即 `mode & ~0111`）。放進去的程式碼樹每次重開機就被拔掉 exec bit：
`scripts/agi.sh` 不能執行、`.venv/bin/` 的 entry point 失效，`git pull` 還會因為整批
mode-only 變更而被拒絕合併。

`/opt/dial-by-name` 可以換，但四條要同時成立：

1. AGI 服務（root）對部署樹可讀可執行——root 恆成立，免設定；
   `recordings/` 維持 **asterisk 可寫**（Asterisk daemon 的唯一寫入點）；
2. 不在 Asterisk／FreePBX 自管路徑（`sounds/`、`moh/`）底下——那兩棵 FreePBX 會重寫；
3. 不在 `/var/lib/asterisk`（web 帳號家目錄）底下——理由見上一段；
4. `DBN_SOUND`／`DBN_OPERATOR`／`DBN_WAV` 等 dialplan 變數的地點對得上。

**帳號：`root`**。部署樹管理與 AGI 服務同一帳號（文件帳號＝服務帳號）；服務以 root
讀寫 `out/`、讀刪 Asterisk 寫進 `recordings/` 的暫存 wav，零權限工程。擁有權矩陣：

| 路徑 | 寫入者 | 擁有權定案 |
|---|---|---|
| `recordings/` | Asterisk daemon（`Record()`／`MixMonitor()`） | **維持 asterisk 可寫，不可 chown root**（chown root＝錄音失敗） |
| `out/`（log／pid／health／jsonl） | AGI 服務 | root |
| `.env`、`data/aliases.json` | 服務只讀 | root、600 |
| `/var/lib/asterisk/sounds/dbn/zh/` | Asterisk 只讀 Playback | 644 可讀即可，owner 無所謂 |
| 部署樹其餘 | root（git／uv sync） | root |

**uv 的位置**：`fwconsole chown` 的轟炸範圍是 `/var/lib/asterisk` 整棵樹——部署樹搬 `/opt`
解決了樹本身（前科見 CHANGELOG 2026-12-10），但 **uv 本體若裝在該樹下**（asterisk 家目錄的
`~/.local/bin`）exec bit 一樣會被拔。以 root 部署後 uv 落在 `/root`，暴露自然消除；既有
asterisk 帳號建置的部署切換 root 時：

1. uv 複製到 `/usr/local/bin`（離開轟炸範圍，root／其他帳號共用）。
2. `.venv` 若指向 uv 管的 Python（`~asterisk/.local/share/uv/python/…`）：設
   `UV_PYTHON_INSTALL_DIR` 搬到 root 家目錄外（如 `/opt/uv-python`），重跑 `uv sync` 重建。
3. `chown -R root:root /opt/dial-by-name`，**但 `recordings/` 除外**：
   `chown asterisk:asterisk recordings`（維持 daemon 可寫）。
4. `.env`／`data/aliases.json` 確認 owner root、權限 600。

## 部署主線（10 步）

<a id="clone"></a>
### 1. 部署樹：`git clone`

```bash
mkdir -p /opt/dial-by-name
git clone <repo-url> /opt/dial-by-name
cd /opt/dial-by-name
git checkout <tag-or-commit>   # 選用：鎖版本，部署可重現
```

- 目標目錄必須**不存在或為空**（`git clone` 不進非空目錄）。
- 樹屬於 root（本帳號 clone）：服務與部署管理同帳號，不需 `chown`；`recordings/` 例外見第 3 步。
- `scripts/agi.sh` 用腳本位置推算根目錄，不依賴 cwd。

### 2. 依賴：`uv sync`

```bash
cd /opt/dial-by-name
uv sync     # 產部署樹的 .venv/（依 pyproject.toml + uv.lock；不入版控）
```

`uv` 裝在 `~/.local/bin` 而 PATH 找不到時：`~/.local/bin/uv sync`（或先
`export PATH="$HOME/.local/bin:$PATH"`）。之後 `pyproject.toml`／`uv.lock` 有動就要重跑這一步再
`restart`，見第 10 步。

<a id="dirs"></a>
### 3. 執行目錄與權限

```bash
cd /opt/dial-by-name
mkdir -p recordings out/calls
chown asterisk:asterisk recordings   # 唯一例外：Asterisk daemon 的寫入點
chmod 0770 recordings
chmod -R 0770 out
sudo -u asterisk touch recordings/.probe   # recordings：Asterisk daemon（asterisk）寫入點
touch out/calls/.probe                     # out/：AGI 服務（root）寫入點
rm -f recordings/.probe out/calls/.probe
```

- Asterisk 的 `Record()`／`MixMonitor()` **不會自建目錄**：`recordings/` 不存在＝錄音失敗
  （`RECORD_STATUS=ERROR` → `retry` → 掛線）。
- `recordings/` 維持 **asterisk 可寫**（擁有權矩陣唯一例外）；AGI 服務跑 root，
  讀刪 daemon 寫進去的暫存 wav 不受影響。
- `recordings/` 只放通話中的暫存 wav：走到 `result` 即刪，其餘由 sweeper 在 20 秒內清；
  靜止時必須是空的（有殘檔＝sweeper 沒在跑）。
- `out/calls/` 是 JSONL 落點（`AGI_LOGS` 預設）；`out/` 另有 `agi.log`／`agi.pid`／`agi.health.json`。
- probe 各以**實際寫入者**的身分驗：`recordings/` 用 asterisk、`out/` 用 root；
  失敗＝該寫入者寫不進去。

<a id="env"></a>
### 4. `.env`

```bash
cd /opt/dial-by-name
tee .env >/dev/null <<'EOF'
ELEVENLABS_API_KEY=
AGI_PBX_DB=1
AGI_SOURCE_DIRECTORY="Test Directory"
DBN_MYSQL_HOST=127.0.0.1
DBN_MYSQL_USER=dbn_ro
DBN_MYSQL_PASS=
DBN_MYSQL_DB=asterisk
OPENROUTER_API_KEY=
GEMINI_API_KEY=
AGI_STT_PROVIDER=
AGI_STT_MODEL=
EOF
chmod 600 .env
```

- 金鑰不進指令行：先建檔再用編輯器填 `ELEVENLABS_API_KEY`。只寫 `KEY=value`，**不要加 `export`**
  （`scripts/agi.sh` 用 `set -a` 載入，值有空格要加引號）。
- `AGI_PBX_DB=1`＋`AGI_SOURCE_DIRECTORY`（換成你的 userman 目錄名，值要加引號）＝正式名冊；
  拿掉這兩行則退回 `data/people.json` 示範名冊（40 人，僅供離線開發）。
- `DBN_MYSQL_*` 四鍵全有才用；缺任一 fallback `/etc/freepbx.conf`（root 恆可讀），
  兩邊都不齊或連線失敗 → 拒絕啟動。
- `AGI_STT_PROVIDER`＝正式通話的 STT（不設或空＝`elevenlabs-realtime` 預設行為；可設
  `elevenlabs-batch`／`openrouter`／`gemini`）；`AGI_STT_MODEL` 僅批次 provider 有意義。
  四 provider 矩陣、定案模型建議、切換與回滾語法見 [`stt.md`](stt.md)。
- `OPENROUTER_API_KEY` 僅 `AGI_STT_PROVIDER=openrouter` 時必填（缺了拒絕啟動）；
  同 provider 的 `AGI_STT_MODEL` 也必填（openrouter 無預設模型，缺了拒絕啟動）。
  啟動時另走啟動探測（`/api/v1/key` 驗 key＋模型清單驗模型），任何失敗拒絕啟動。
- `GEMINI_API_KEY` 僅 `AGI_STT_PROVIDER=gemini` 時必填（缺了拒絕啟動）；
  同 provider 的 `AGI_STT_MODEL` 也必填（gemini 無預設模型，缺了拒絕啟動；建議
  `gemini-transcribe-1`）。切成 Gemini：`AGI_STT_PROVIDER=gemini`＋
  `AGI_STT_MODEL=gemini-transcribe-1`＋`GEMINI_API_KEY`。啟動時另以啟動探測驗模型／
  key／網路，任何失敗拒絕啟動（見第 8 步）。
- `ELEVENLABS_API_KEY` 於 `AGI_STT_PROVIDER=elevenlabs-batch` 時必填（缺了拒絕啟動；
  `AGI_STT_MODEL` 可省略＝`scribe_v2`）；啟動時另以一次 200ms 靜音 WAV 轉錄請求做啟動
  探測，驗 key 與模型，任何失敗拒絕啟動（見第 8 步）。`elevenlabs-realtime` 不做啟動探測。

<a id="aliases"></a>
### 5. `data/aliases.json`（userman 名冊的別名 sidecar）

```bash
cd /opt/dial-by-name
cp data/aliases.example.json data/aliases.json
chmod 600 data/aliases.json
```

改成你的 `source_directory`（逐字等於 userman 目錄名）與 `user_id → 小名`。repo 刻意不含正式檔：
含真名，隱私。稀疏登記即可；離職未刪的孤兒 `user_id` 會讓 reload 永遠失敗。欄位與驗證規則見
[`decision-logic.md`](decision-logic.md)（alias 政策）。

<a id="sounds"></a>
### 6. 提示音 19 支 → `/var/lib/asterisk/sounds/dbn/zh/`

音檔是這條主線**唯一的外部輸入**：repo 不含、也無法由前面的步驟生成——在**開發端**錄製或合成
（每支要念什麼、何時播見 [`sounds.md`](sounds.md)），驗完格式再傳上部署主機。

```bash
# 開發端先驗格式（8 kHz／mono／16-bit、檔名 ASCII、19 支齊全）
uv run scripts/check_sounds.py <你的音檔目錄>

# 部署主機：目標目錄要先存在
mkdir -p /var/lib/asterisk/sounds/dbn/zh

# 開發端：上傳（音檔不進 repo，只能檔案傳輸）
scp <你的音檔目錄>/*.wav root@<pbx>:/var/lib/asterisk/sounds/dbn/zh/
```

驗收：`check_sounds.py` 印 `OK: 19 個音檔齊全且格式正確`；
`ls /var/lib/asterisk/sounds/dbn/zh/*.wav | wc -l` 回 `19`。

**`dbn/` 這層必須與 dialplan 的
`DBN_SOUND` 逐字一致**：少一層＝`Playback` 全無聲、且沒有明顯報錯。

<a id="dialplan"></a>
### 7. dialplan：貼上與 reload

片段本文、逐行語意與 GUI 接入在 [`dialplan.md#snippet`](dialplan.md#snippet)。
`[dbn-main]`／`[dbn-play-speech]` 貼進 Admin → Config Edit → `extensions_custom.conf`，然後：

```bash
asterisk -rx 'dialplan reload'
```

（若透過 FreePBX GUI 貼上，按 GUI 的 Apply Config 亦可；`fwconsole` 需要 root，`asterisk -rx`
以 asterisk 身分即可。）**不要**放進 `[from-internal-custom]`：它永遠被 include 進 `from-internal`，
`exten => s` 會變成內部分機可撥。

<a id="start-canary"></a>
### 8. 啟動 FastAGI＋金絲雀

```bash
cd /opt/dial-by-name
scripts/agi.sh start
tail -n 5 out/agi.log
```

金絲雀必須看到 `roster: source='…' people=N aliases=M departments=D`，且 `people=N` 對上名冊真實人數。
批次 provider（`elevenlabs-batch`／`openrouter`／`gemini`）啟動時會先做啟動探測：
`elevenlabs-batch` 打 `POST https://api.elevenlabs.io/v1/speech-to-text`（`xi-api-key`、
200ms 靜音 WAV、`model_id`）直接驗 key＋模型——ElevenLabs 的 `GET /v1/models` 只回
TTS 模型、不含 scribe，STT 沒有清單端點；`openrouter` 先打 `GET https://openrouter.ai/api/v1/key`
（Bearer）驗 key，再免 key 打 `GET https://openrouter.ai/api/v1/audio/transcriptions/models`
驗模型在清單；`gemini` 打免費 metadata
`GET https://generativelanguage.googleapis.com/v1beta/models/{model}`（`x-goog-api-key`）。
任何失敗（key 無效 401/403、模型無效／不在清單、對外網路不通、其他非 200）都**拒絕啟動**
——`agi.log` 印出具體原因（401/403／模型問題指向 `.env` 的對應 key 或 `AGI_STT_MODEL`，
連線失敗指向對外 HTTPS 443），server 不 bind 4573；探測通過才出現 `FastAGI listening`。
**探測在名冊載入之前**：探測失敗時 `out/agi.log` 不會有 `roster:` 行，日誌最後是
`--stt-provider <provider> startup probe failed: …`，別誤判成名冊問題。
`elevenlabs-realtime` 不做啟動探測，維持運行期 `auth` → `fallback` → 總機語意
（故障演練見 [`operations.md`](operations.md)）。運行期故障照舊 fallback→總機。啟停細節、
`status` 判定與人員異動見 [`operations.md`](operations.md)。

<a id="smoke"></a>
### 9. 冒煙一通

先跑 [`dialplan.md`](dialplan.md) §3.8 的兩項檢查（STT 對外、決策管線，不必撥號），
再用 Local channel 撥 `s@dbn-main`；正式進線走 Custom Destination／Inbound Route。
判讀看 JSONL 的 `decision.action`／`decision.reason`。之後照 [`calls.md`](calls.md) 撥 20 通劇本。

<a id="update"></a>
### 10. 更新既有部署

```bash
cd /opt/dial-by-name
git pull
scripts/agi.sh restart    # 改過程式碼／依賴／.env
scripts/agi.sh reload     # 只改名冊（userman／aliases.json）
```

- 依賴有變（`pyproject.toml`／`uv.lock` 有動）→ **先重跑第 2 步**再 `restart`。
  `.venv` 與 `uv.lock` 不一致時進程會 import 失敗，log 只看得到 traceback。
- 只改 `aliases.json`／`departments.json` → `reload` 就夠（SIGHUP 原子重載名冊，進行中的 session 不重置）。

<a id="faq"></a>
## FAQ：常見部署問題

主線走完卻不對勁，先對下面條目快速定位；分流的權威在各連結的章節，這裡不重複。

### 服務起不來：`out/agi.log` 沒有 `FastAGI listening`

看日誌**最後一行**分流：

- `--stt-provider <provider> startup probe failed: …`——批次 provider 啟動硬閘門擋下：
  401/403＝`.env` 對應 key 無效、模型無效＝`AGI_STT_MODEL` 有誤、`network error`＝對外
  HTTPS 443 不通。改好 `.env`（或網路）後 `scripts/agi.sh restart`。完整分流見第 8 步與
  [`operations.md#logs`](operations.md#logs) 排障第 7 點。
- Python `Traceback`（import 失敗）＝`.venv` 與 `uv.lock` 不一致——更新後沒重跑
  `uv sync`。重跑（第 2 步）再 `restart`（第 10 步）。

### 撥進去錄音失敗、通話直接掛線

九成是 `recordings/`：目錄不存在，或被 chown 成 root（Asterisk daemon 寫不進去）。
以第 3 步的 probe 用**實際寫入者**驗：

```bash
sudo -u asterisk touch recordings/.probe && rm -f recordings/.probe
```

失敗 → `chown asterisk:asterisk recordings && chmod 0770 recordings`，再撥一通。
`recordings/` 是擁有權矩陣唯一的例外，**不可以**隨部署樹 `chown -R root`
（見[「部署目錄與服務帳號」](#account)）。

### `roster:` 人數不對，或 reload 一直失敗

- 人數不對：`AGI_SOURCE_DIRECTORY` 沒**逐字**等於 userman 目錄名（大小寫、空格都要對）。
  改 `.env` 後 `scripts/agi.sh restart`。
- `reload failed`：先 `uv run scripts/check_aliases.py --source-directory '<你的 directory 名>'`
  ——最常見是 `aliases.json` 有離職未刪的孤兒 `user_id`；修好再 `reload`（第 5 步、
  [`operations.md#logs`](operations.md#logs) 排障第 2／3 點）。
