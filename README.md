# dial-by-name

**中文** | [English](README.en.md)

**「您好，請說出您要找的部門或姓名。」**

[FreePBX](https://osslab.tw/books/asterisk/chapter/freepbx)／[Asterisk](https://osslab.tw/books/asterisk) 的中文「說姓名／部門 → 轉分機」層：在本機用拼音比對收斂候選、必要時只追問一次，
再把決策交給 dialplan 轉到正確分機。**電話簿不出機器**，也不播報姓名或號碼。

![封面：四層（電話層／AGI 服務／決策核心／名冊）× 五階段（收音・轉錄・收斂・決策・執行）流程](assets/cover.png)

## 適用與不適用

| 情境 | 支援程度 |
|---|---|
| FreePBX 上「講中文名字／部門 → 分機」 | ✅ 就是這個 |
| clone 完就能用 | ❌ 參考實作；userman／dialplan／19 支音檔要自己接 |
| 英文姓名、多語系 | ❌ 目前只做中文 |
| 語音完全不外送 | ⚠️ 只有語音轉文字（STT）外送（ElevenLabs；`.env` 可切 OpenRouter）；決策 100% 本地 |
| 高併發 | ❌ 並發閘 4、session TTL 20 秒 |

## 通話流程

```
1. dialplan 播 welcome、Record() 收音；AGI start 登記 session 後立即返回
2. dialplan 播 processing，AGI result 收 WAV tail
3. AGI 把 WAV 送 STT → 逐字稿（唯一外送；ElevenLabs Realtime，`.env` 可切批次 provider）
4. core 在本機做正規化、拼音、模糊音 → 候選收斂（top-k，預設 20；毫秒級）
5. decide() 給出 route／route_dept／ask／hangup
6. dialplan 依 DBN_* 轉接、播下一句或送總機
```

- **AGI（Asterisk Gateway Interface，Asterisk 閘道介面）只做 STT＋決策**：收音、播音、轉接、回合計數全在 dialplan——跨輪狀態只有一處，
  AGI 壞掉時 dialplan 仍有 `AGISTATUS` 安全網。
- **決策層零外部呼叫**：`decide()` 沒有委派參數；500 人的候選清單不進模型，
  同音靠發音、字串比對 3 ms 就做完。
- **安全拒猜**：同音兄弟跨部門先問部門、同部門 fallback，第二輪仍拉鋸交總機。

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

`ELEVENLABS_API_KEY` 用編輯器填，不進指令行；含 `DBN_MYSQL_*` 四鍵與 STT provider 切換（`AGI_STT_PROVIDER`）的完整範本見 [`deploy.md#env`](docs/deploy.md#env)。
預期：`ls -l .env` 權限 `-rw-------`。

**5. 放 19 支提示音**（約 5 分鐘）

這 19 支音檔 repo 不含，要**自己錄音或 TTS 合成**（每支該念什麼、何時播見 [`sounds.md`](docs/sounds.md)）；
下面只是把做好的檔案放上去。PBX 上先建目錄：

```bash
mkdir -p /var/lib/asterisk/sounds/dbn/zh
```

開發端先驗格式再上傳：

```bash
uv run scripts/check_sounds.py <音檔目錄>
scp <音檔目錄>/*.wav asterisk@<pbx>:/var/lib/asterisk/sounds/dbn/zh/
```

預期：`OK: 19 個音檔齊全且格式正確`；PBX 上 `ls /var/lib/asterisk/sounds/dbn/zh/*.wav | wc -l` 回 `19`。

**6. 啟動看金絲雀**（10 秒）

```bash
scripts/agi.sh start
tail -n 5 out/agi.log
```

預期：`started pid <pid>  listen 127.0.0.1:4573` 與
`roster: source='…' people=N aliases=M departments=D`。

userman 模式的 `data/aliases.json`、dialplan 貼上與冒煙撥號是 [`deploy.md`](docs/deploy.md) 的第 5、7、9 步。

## 系統需求

| 需求 | 說明 |
|---|---|
| FreePBX／Asterisk 22+ | dialplan 貼 `extensions_custom.conf`；名冊走 FreePBX userman |
| `uv`＋Python 3.11 | 部署樹的 `.venv` 由 `uv sync` 產生 |
| 對外 443（WSS 到 `api.elevenlabs.io`；OpenRouter 模式改 HTTPS 到 `openrouter.ai`） | 唯一外部依賴；連不出去＝每通 `fallback` → 總機（不是掛線） |
| `ELEVENLABS_API_KEY` | 只寫部署樹的 `.env`：權限 600、不入版控 |
| `OPENROUTER_API_KEY` | 僅 `AGI_STT_PROVIDER=openrouter` 時需要；同樣只寫 `.env`、權限 600 |
| DB 唯讀存取 | `/etc/freepbx.conf` 可讀，或 `.env` 的 `DBN_MYSQL_*` 四鍵；兩邊都不成＝拒絕啟動 |
| `recordings/` 可寫 | `Record()`／`MixMonitor()` 不會自建目錄；不存在＝錄音失敗 |

## 量測結果

| 指標 | 數值 |
|---|---|
| 誤轉率（沒澄清且答錯，`silent_wrong`） | 0.000 |
| 疑難查詢 recall@3（同音、只講姓、只講名、部門+姓） | 1.000 |
| 同音＋報了部門 top-1（`homophone_dept_top1`） | 1.000 |

> **342 題是合成測資**：對照表模擬 STT 的同音錯誤，不是真實錄音，**不是準確率**。
> 它只有一個用途——規則改壞時會掉下來。指標定義、消融與效能見 [`docs/evaluation.md`](docs/evaluation.md)。

## STT 模型實測比較（OpenRouter 批次）

2026-12-16 實撥：8 kHz 電話頻帶、20 通劇本（[`docs/calls.md`](docs/calls.md)），
`language=zh` 基線（內建於 code、非 `.env` 選項——沒有它，模型的語言自動偵測會把短音
幻聽成跨語言同音詞，始末見 [`CHANGELOG.md`](CHANGELOG.md) 2026-12-16 節）。

| 模型 | 冒煙 | 實撥 | 短音「阿明」 | 延遲 p50/p95 | 成本 | 判定 |
|---|---|---|---|---|---|---|
| `cohere/transcribe-2` | 全對含標點 | 6/8 快篩 | `阿姨` → hangup | 843/1956ms | ~$0.000025/s | 淘汰：短音聲學保真不足 |
| `microsoft/mai-transcribe-2.5` | 全對含標點 | 18/18 對上劇本、9/9 route 全對 | `阿门` → 0.95 → route 3102 | 680/1490ms | ~$0.000028/s | 定案（觀察期） |

判準三條：

1. **短音是失效熱區**（單姓氏、單別名、澄清回合短答）；長句全模型皆穩。
2. **聽錯成中文同音詞可接受**——決策層的拼音比對會接住（`阿门`→0.95 轉對分機即此例）；
   **跳外語或返回空即淘汰**。
3. 延遲與成本都在每通不到 $0.001 的量級，不構成決策因素；**聲學保真度**才是。

### 測試新模型的 SOP

1. 離線冒煙：`uv run python stt_batch.py --audio sounds/zh/test_8k.wav --stt-provider openrouter --stt-model <id>`
2. 快篩 8 通：#11 #5 #6 #15（失效熱區）＋ #1 #3 #9 #17（control），專屬日誌
   `AGI_LOGS=out/calls/<場次> scripts/agi.sh restart`，台詞照 [`docs/calls.md`](docs/calls.md) §3
3. 全過才排全場 19 通驗收，`scripts/calls.py compare` 判讀
4. 更新本表與 [`CHANGELOG.md`](CHANGELOG.md)

## 已知限制

- **真實 STT 錯誤率未量測**：8 kHz 窄頻＋台灣國語＋姓名的 WER／CER 要靠你自己的錄音。
- **keyterms 未啟用**：ElevenLabs keyterms 的 A/B 還沒做（模型吐簡體，繁體 keyterm 可能白費）。
- **並發閘 4（預設；生產不暴露）**：四個沒走到 `result` 的 session 在 20 秒 TTL 內佔滿閘，期間新話務全落總機。
- **TTL 20 秒＝隱私窗口**：殘留 wav 由 sweeper 在 20 秒內刪；`kill -9` 後沒有外部清理器。
- **`disclose_names=True` 未完整**：念姓名所需四支固定句與 `agi_server.py` 旗標未實作。

完整清單與失敗觀測面見 [`docs/evaluation.md#limits`](docs/evaluation.md#limits)。

## 文件導覽

- **部署**：先期條件與 10 步主線 [`docs/deploy.md`](docs/deploy.md) →
  dialplan 片段 [`docs/dialplan.md#snippet`](docs/dialplan.md#snippet) → 19 支台詞 [`docs/sounds.md`](docs/sounds.md)。
- **維運**：啟停與 health [`docs/operations.md`](docs/operations.md) →
  人員異動 [`operations.md#roster`](docs/operations.md#roster) → 20 通劇本 [`docs/calls.md`](docs/calls.md)。
- **理解與改規則**：架構與隱私 [`docs/architecture.md`](docs/architecture.md) →
  決策順序與門檻 [`docs/decision-logic.md`](docs/decision-logic.md) →
  AGI 契約 [`docs/agi-protocol.md`](docs/agi-protocol.md)；開發環境與回歸紀律見
  [`CONTRIBUTING.md`](CONTRIBUTING.md)。
- **查名詞**：欄位、列舉、常數與縮寫 [`docs/glossary.md`](docs/glossary.md#abbreviations)。

## 授權與來源

AGPL-3.0-or-later（見 [`LICENSE`](LICENSE)）。本 repo 是內部 PoC 的公開抽取版，
名冊與測資都是合成資料。第三方依賴：`pypinyin`／`rapidfuzz`（MIT）、
`opencc-python-reimplemented`（Apache-2.0）、`httpx`（BSD-3-Clause）、
`pymysql`（MIT）。安全回報見 [`SECURITY.md`](SECURITY.md)，變更紀錄在
[`CHANGELOG.md`](CHANGELOG.md)，下一步在 [`ROADMAP.md`](ROADMAP.md)。
