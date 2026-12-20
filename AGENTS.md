# AGENTS.md

FreePBX／Asterisk 的「說姓名 → 轉分機」Python 參考實作：拼音比對＋部門收斂＋澄清決策，
產生 Asterisk 可執行的決策。**AGI 只做 STT＋decide**；收音、播音、轉接在 dialplan。

## 環境與測試

- Linux、Python 3.11、`uv`。**統一用專案 `.venv`**；依賴唯一來源 `uv.lock`。
- `uv run python -m pytest -q`
- 文件連結：`uv run python scripts/check_docs_links.py`
- API key（`ELEVENLABS_API_KEY`；OpenRouter provider 另需 `OPENROUTER_API_KEY`；Gemini provider
  另需 `GEMINI_API_KEY`；userman 模式 `DBN_MYSQL_*`）放專案根目錄 `.env`：
  權限 600、不加 `export`、不入版控、不隨部署傳輸、不寫進指令歷史。
  key 沒設就停下來回報，不要改成假造回應。

## 判斷規則

- 改 `core.py`／`decision.py` 的評分／門檻／決策順序前**先問**；改完必做完整回歸：
  **`eval.py` 驗語料面**（輸出要可解釋、漂移逐項說明）＋**`trace.py` 驗單句面**
  （觸發案例逐句重現；輸出判讀見 `docs/evaluation.md` §6），兩者都過才算完成。
- **不要為了讓測試過而放寬門檻**：先判斷是規則錯還是測資錯。
- 合成測資的數字**不是準確率**，只是「規則改壞會掉下來」的回歸訊號。
- 入口腳本只 import stdlib 或 `dialname`；要加能力就加到 `core`。
- 完成＝`uv run python -m pytest -q` 全綠、`check_docs_links.py` 0 broken；
  改行為要同步 `CHANGELOG.md`。交付附**實際輸出**，不是「應該會過」。

產品說明從 `README.md` 進去；模組職責在 `docs/architecture.md`，決策規則在
`docs/decision-logic.md`，其餘文件見 `docs/`。

## Agent skills

### Issue tracker

議題在本 repo 的 local markdown（`.scratch/<feature>/`）。見 `docs/agents/issue-tracker.md`。

### Triage labels

五個預設角色標籤（`needs-triage` 等，記在 issue 檔 `Status:` 行）。見 `docs/agents/triage-labels.md`。

### Domain docs

Single-context：根目錄 `GLOSSARY.md`＋`docs/adr/`（有需要才建立）。見 `docs/agents/domain.md`。
