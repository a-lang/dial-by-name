# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** at the repo root: fields, enums, constants, abbreviations. 本 repo 為
  single-context，只有這一份領域詞彙表。
- **`docs/adr/`**: read ADRs that touch the area you're about to work in.

If `docs/adr/` doesn't exist yet, **proceed silently**. Don't flag its absence; don't suggest
creating it upfront. The `/domain-modeling` skill (reached via `/grill-with-docs` and
`/improve-codebase-architecture`) creates it lazily when a decision actually gets recorded.

## File structure

```
/
├── GLOSSARY.md        ← 欄位、列舉、常數與縮寫（本 repo 唯一詞彙表）
├── docs/
│   ├── adr/           ← 決策紀錄（lazy 建立）
│   ├── agents/        ← 本目錄：agent 設定
│   └── *.md           ← 架構、決策邏輯等文件
```

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md`. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal: either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/domain-modeling`).

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0007, but worth reopening because…_
