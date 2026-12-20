# 維運：啟停、健康與名冊

本檔說明上線後的啟停、健康判定、名冊異動與故障處理。

正式運行模式是**手動** `scripts/agi.sh`：**重開機不會自動起服務**，
開機後要手動 `scripts/agi.sh start`。systemd 是選用路，見下節，兩者**不可同時跑**（port 衝突）。

部署樹固定在 `/opt/dial-by-name`。**不要**搬回 `/var/lib/asterisk` 底下：那是 FreePBX web 帳號的
家目錄，開機 `fwconsole chown` 會把樹內**檔案** chmod 0644（exec bit 被拔），
`scripts/agi.sh` 與 `.venv/bin/` 的 entry point 會直接失效；原因與條件見
[`deploy.md#account`](deploy.md#account)。

操作帳號＝**root**（部署樹管理與 AGI 服務同帳號）：本檔指令以 root 執行；
`recordings/` 是唯一例外（asterisk 可寫，Asterisk daemon 寫入），擁有權矩陣見
[`deploy.md#account`](deploy.md#account)。

<a id="start"></a>
## 啟停：`scripts/agi.sh`

```bash
cd /opt/dial-by-name

# 啟動／停止／重啟（.env 已含 userman 設定：AGI_PBX_DB=1、AGI_SOURCE_DIRECTORY）
scripts/agi.sh start
scripts/agi.sh restart       # 改程式碼、換 AGI_LOGS、改 .env 後用
scripts/agi.sh reload        # SIGHUP：原子重載名冊（userman／aliases.json 異動後用；不換程式碼）
scripts/agi.sh stop
scripts/agi.sh foreground    # 前景執行，Ctrl+C 停止、log 直接看

# 狀態（可腳本判定：running 但 sweeper 不健康 → 非零退出碼）
scripts/agi.sh status

# 驗收場次專屬日誌（撥打前設置，勿與生產日誌共用）
AGI_LOGS=out/calls/test-YYYYMMDD scripts/agi.sh restart
```

每次啟動／重啟後的金絲雀：

```bash
tail -n 5 out/agi.log   # 必須看到 roster: source='Test Directory' people=N aliases=M departments=D
```

指令之外的語意：

- 背景模式 PID 寫 `out/agi.pid`、log 寫 `out/agi.log`。
- 預設 listen `127.0.0.1:4573`；換埠 `AGI_LISTEN=127.0.0.1:4574 scripts/agi.sh start`。
- 換名冊（臨時驗收）：`AGI_DIRECTORY=/path/to/roster.json scripts/agi.sh start`。
  **systemd 不讀這個變數**——那條路的 `--directory` 寫在 unit 的 `ExecStart`。
- userman 模式：`AGI_PBX_DB=1 AGI_SOURCE_DIRECTORY='<你的 directory 名>' scripts/agi.sh start`
  （`AGI_ALIASES`／`AGI_DEPARTMENTS` 可換路徑）；回滾＝拿掉 `AGI_PBX_DB` 重啟。
- 換 STT provider／模型（正式通話）：`.env` 設 `AGI_STT_PROVIDER`＋`AGI_STT_MODEL`
  （openrouter、gemini 必填、缺了拒絕啟動；elevenlabs-batch 可選、預設 `scribe_v2`），
  `scripts/agi.sh restart`；回滾＝拿掉那行重啟。矩陣與定案建議見 [`stt.md`](stt.md)。
  批次模式來電者在 processing 播音後多等轉錄時間；實撥場次用
  `scripts/calls.py stats` 的 `stt.provider` 行判讀延遲。
- 名冊旗標（手動與 systemd 的 `ExecStart` 同一組）：
  `--pbx-db --source-directory '<你的 directory 名>' --aliases data/aliases.json --departments data/departments.json`。
- `.env` 存在會自動 source（值會蓋掉 inline 環境變數）：key 不進指令行、不進 shell 歷史；
  其他參數原樣傳給 `agi_server.py`（例 `--health out/agi.health.json`）。
- `reload` 只支援 `start` 的背景模式（要有 `out/agi.log`）：送 HUP 後等 10 秒，
  抓最新一筆 `reload ok|failed`；`reload failed` 時服務仍在跑（舊索引），退出碼 1。
  SIGHUP 只換名冊，**進行中的 session 不重置**（`TurnManager` 跨 reload 存活）。

<a id="health"></a>
## 健康判定

`scripts/agi.sh status` 看三件事，但 sweeper 只在有 `out/agi.pid` 時才判：

| 面 | 來源 | 判定 |
|---|---|---|
| 行程 | `out/agi.pid`（只有 `agi.sh start` 會寫） | PID 不存在＝`stopped`；systemd 起的進程在這裡也是 `stopped` |
| 監聽 | `ss -ltnp` 的 4573 | 服務在 listen 才可能接得到 AGI |
| sweeper | `out/agi.health.json`（每 **1 秒**寫一次，原子換檔） | **有 `out/agi.pid` 才判**：heartbeat 超過 **5 秒**沒更新／pid 不符／檔不存在 → `sweeper: DEAD`，退出碼 1；沒有 pid 檔只印 `jsonl:`，不判 sweeper |

**systemd 模式請用 `systemctl status`**：systemd 不寫 `out/agi.pid`，`scripts/agi.sh status`
在那條路上只剩 `jsonl:` 一行。

`sweeper: DEAD` 是硬性失效，不是可忽略的警告：sweeper 死掉時行程與 port 可能都還在，但過期 session 會永佔並發閘
（4 個），之後新話務全落總機。`active` 是當下的 session 數，`jsonl:` 是最新一輪的 `ts`。
`AGI_HEALTH` 可換 heartbeat 路徑（預設 `out/agi.health.json`）。輸出範例：

```text
running: pid 4242  listen 127.0.0.1:4573
LISTEN 0      128                 127.0.0.1:4573       0.0.0.0:*
sweeper: alive  age=0.4s  active=0  last_sweep=2026-11-26T10:00:00+08:00
jsonl: 2026-11-26T09:59:58+08:00  /opt/dial-by-name/out/calls/20261126.jsonl
```

<a id="roster"></a>
## 人員異動（6 步）

1. userman 改人／外部目錄同步：`fwconsole userman --syncall --force`
   （root 操作；AD/LDAP 先拉進 DB）。userman 本身**不需要** Apply Config：
   姓名、部門、分機綁定只寫 `userman_users`，AGI 直接 SELECT。例外是同一批動到分機（Extensions，
   含 Quick Create 建的使用者）、queue、ring group、inbound route，或改了 `extensions_custom.conf`——
   那才需要 reload dialplan（`asterisk -rx 'dialplan reload'` 或 GUI 的 Apply Config），
   漏了它 `Dial(Local/<ext>@from-internal)` 會找不到新分機。
2. 離職：同步刪掉 `data/aliases.json` 裡該 `user_id`（孤兒 alias 會讓 reload 永遠失敗）。
3. `uv run scripts/check_aliases.py --source-directory '<你的 directory 名>'` 退出碼 0。
4. `scripts/agi.sh reload` → 必須看到 `reload ok: people=N aliases=M (was K)`；
   `reload failed`＝服務仍在跑舊索引（排障見下面「日誌位置與排障入口」第 3 點）。
5. `aliases.json`／`departments.json` 一律「寫暫存檔 → `mv` 取代」，避免半寫入碰上 HUP。
6. 金絲雀：`tail -n 5 out/agi.log` 的 `people=N` 要等於變更後的人數。

<a id="key-failure"></a>
## 故障演練：STT key 失效

失效點依 provider 不同，先確認 `.env` 的 `AGI_STT_PROVIDER`：

- `elevenlabs-realtime`（未設＝預設）：啟動不檢查 key；清空 key 後重啟，首通走 `auth` → `fallback` → 總機。
- 批次 provider（`elevenlabs-batch`／`openrouter`／`gemini`）：缺 key、無效 key、模型無效／不在清單、對外網路不通一律在啟動探測拒絕（服務起不來）——做啟動拒絕演練；運行期 fallback 先用有效 key／模型啟動，再停用 key／耗盡額度。

### 串流（`elevenlabs-realtime`）

```bash
cd /opt/dial-by-name
cp -p .env /tmp/dbn.env.bak
sed -i '/^ELEVENLABS_API_KEY=/s/=.*/=/' .env
scripts/agi.sh restart
# 撥一通 → out/calls/YYYYMMDD.jsonl 該輪應見 "decision":{"action":"fallback"} → 總機
#   stt_status："auth"
mv /tmp/dbn.env.bak .env && scripts/agi.sh restart
```

### 批次（`elevenlabs-batch`／`openrouter`／`gemini`）

啟動拒絕演練（缺 key／無效 key／模型無效／網路不通在啟動即拒，服務不 bind 4573）：

```bash
cd /opt/dial-by-name
cp -p .env /tmp/dbn.env.bak
# 依 AGI_STT_PROVIDER 選一行改成無效值（模型同理改 AGI_STT_MODEL）
sed -i '/^ELEVENLABS_API_KEY=/s/=.*/=invalid/' .env   # AGI_STT_PROVIDER=elevenlabs-batch
sed -i '/^OPENROUTER_API_KEY=/s/=.*/=invalid/' .env   # AGI_STT_PROVIDER=openrouter
sed -i '/^GEMINI_API_KEY=/s/=.*/=invalid/' .env       # AGI_STT_PROVIDER=gemini
scripts/agi.sh restart   # 應回非零「啟動失敗」；服務停在未啟動狀態
grep -E 'startup probe failed|network error' out/agi.log | tail -n 5
mv /tmp/dbn.env.bak .env && scripts/agi.sh restart
```

運行期 fallback 演練：用**有效 key 與有效模型** `scripts/agi.sh restart` 啟動後，到各 provider
主控台撤銷／停用該 key（或耗盡額度），再撥一通 → `decision.action:"fallback"` → 總機；
`stt_status` 依上游回應為 HTTP 狀態碼字串（如 `"401"`／`"403"`／`"429"`）或例外名，
`reason` 為 `stt-auth`／`stt-error`。演練完恢復／換回有效 key 後 `scripts/agi.sh restart`。

串流：`auth`（握手 401／403 或缺 key）與 `ws`（WS 事件層錯誤）都落 `fallback` → 總機；
批次：啟動缺 key／無效 key／模型無效／網路不通一律啟動探測 fail-fast（見
[`stt.md`](stt.md) 與下方排障第 7 點），運行期 `SttAuthError`（401／403）與 `SttError`／網路
失敗同樣落 `fallback` → 總機。分類的權威是 [`agi-protocol.md#errors`](agi-protocol.md#errors)。

<a id="systemd"></a>
## 選用：systemd（開機自啟）

```ini
# /etc/systemd/system/dial-by-name-agi.service
[Unit]
Description=dial-by-name FastAGI (Realtime STT, Test Directory roster)
After=network.target

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=/opt/dial-by-name
EnvironmentFile=/opt/dial-by-name/.env
ExecStart=/opt/dial-by-name/.venv/bin/python agi_server.py \
  --pbx-db --source-directory "Test Directory" \
  --logs out/calls --health out/agi.health.json
ExecReload=/bin/kill -HUP $MAINPID
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

安裝與驗證：

```bash
sudo cp dial-by-name-agi.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dial-by-name-agi
systemctl --no-pager status dial-by-name-agi   # 權威：active (running)
scripts/agi.sh status                          # 只有 jsonl 段：沒有 out/agi.pid 就不判 sweeper
sudo journalctl -u dial-by-name-agi --no-pager | grep "roster: source" | tail -1   # 金絲雀：people=N
```

注意事項：

- `EnvironmentFile` 提供所選 provider 的 API key（`ELEVENLABS_API_KEY`／`OPENROUTER_API_KEY`／
  `GEMINI_API_KEY`）與 `DBN_MYSQL_*`（`.env` 權限 600、owner root）；
  名冊模式由 `ExecStart` 的 flag 決定，`AGI_*` 環境變數是 wrapper 專用。
- `ExecReload` SIGHUP＝只換名冊；**改程式碼仍需 restart**（新進程）。
- `Restart=on-failure` 是對無聲死亡的防護，但**不能取代健康判定**——systemd 模式的權威是
  `systemctl status`，手動模式的權威是 `scripts/agi.sh status`。
- DB 連線走 `/etc/freepbx.conf` fallback；要唯讀帳號就補 `DBN_MYSQL_*` 四鍵到 `.env`。
- 裝 systemd 前先 `scripts/agi.sh stop`；裝了之後不要再手動 `start`（兩者不可同時跑，port 衝突）。
- `--source-directory` 是 unit 裡的死值：換 userman 目錄名要改 unit 或加 drop-in，再 `daemon-reload`。

<a id="logs"></a>
## 日誌位置與排障入口

| 位置 | 內容 | 成長與清理 |
|---|---|---|
| `out/agi.log` | 啟動、`roster:`、`reload ok/failed`、traceback | 手動模式 `nohup >>` append-only、跨重啟累積，無自動輪換；清理用 `truncate -s 0 out/agi.log`（`>>` 是 O_APPEND，服務在跑也安全；`rm` 會讓進程續寫已刪的 inode，別用）。選用 systemd 模式 stderr 進 journald、無此檔 |
| `out/calls/*.jsonl` | 每輪逐字稿＋決策（`stt_status`／`stream.status`／`decision.action`／`decision.reason`） | 按日分檔、無自動刪除：`wav` 檔名是 `eval.py`／`calls.py` 的 join key、評測依賴它；屬個資，評測完人工清（`SECURITY.md`） |
| `out/agi.health.json` | sweeper heartbeat（每 1 秒） | 每秒原子覆寫、大小固定，免維護 |
| `out/agi.pid` | 背景模式 PID（只有 `agi.sh start` 會寫） | `start` 寫／`stop` 刪，不會成長 |
| `recordings/` | 通話中暫存 wav；靜止時應為空 | 唯一自動清理：`result` 即刪＋sweeper TTL 20 秒；殘留＝人工清（見下面排障第 4 點） |

**日誌檔不會自動清理**——專案內唯一自動清的是 wav（sweeper）；`agi.log` 與 JSONL 會一直累積，清理時機與作法見上表。

排障順序：

1. **撥了沒反應或落總機**：先看該輪 JSONL 的 `decision.action`／`decision.reason`／`stt_status`；
   `auth`／`ws` 與失敗分派的權威是 [`agi-protocol.md#errors`](agi-protocol.md#errors)。
2. **`roster:` 人數不對**：查 `AGI_SOURCE_DIRECTORY` 是否逐字等於 userman 目錄名、userman 是否已同步。
3. **`reload failed`**：服務還在跑舊索引；先跑 `check_aliases.py`，修好再 reload。
4. **`sweeper: DEAD`**：重啟服務；殘留 wav 不會自己消失，需人工清 `recordings/`。
5. **更新後 import 失敗**：`.venv` 與 `uv.lock` 不一致——重跑 `uv sync` 再 `restart`
   （[`deploy.md#update`](deploy.md#update)）。
6. **要整套驗收**：20 通劇本照 [`calls.md`](calls.md) 撥與判；`eval.py --calls`
   吃 JSONL＋`truth.csv` 算指標，見 [`evaluation.md#call-tests`](evaluation.md#call-tests)。
7. **服務啟動即退出（批次 provider）**：先
   `grep -E 'startup probe failed|network error' out/agi.log | tail -n 5` 判讀。
   探測前的退出訊息：缺 key＝`--stt-provider <provider> requires <KEY>`（`elevenlabs-batch`→
   `ELEVENLABS_API_KEY`、`openrouter`→`OPENROUTER_API_KEY`、`gemini`→`GEMINI_API_KEY`）；
   缺 model＝`--stt-provider <provider> has no default model: set AGI_STT_MODEL`
   （`openrouter`／`gemini`；`elevenlabs-batch` 有預設 `scribe_v2`）。探測失敗外層為
   `--stt-provider <provider> startup probe failed:`，內層分流——401/403＝對應 key 無效、
   模型無效／不在清單＝`AGI_STT_MODEL` 無效或不在清單（`gemini` 404；`openrouter`／
   `elevenlabs-batch` 模型不在清單）、`network error`＝對外 HTTPS 443 不通、其他 HTTP 碼＝
   上游異常；修正 `.env` 或網路後 `scripts/agi.sh restart`。探測在名冊載入之前，失敗時
   `out/agi.log` 不會有 `roster:` 行；探測通過才 bind 4573。`elevenlabs-realtime` 不做
   啟動探測，其 key 問題在運行期走 `auth` → `fallback` → 總機。
