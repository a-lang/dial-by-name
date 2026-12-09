"""入口腳本只 import dialname（契約 1），不得自己再實作一份。

把「入口只能 import dialname」從散文變成 AST 檢查：新出現的第三方相依
或從別處複製的實作會在這裡現形，而不是在行為漂移之後。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRIES = ("eval.py", "trace.py", "demo.py", "agi_server.py", "stt_batch.py")

# 明確允許的例外：檔案 → 最上層模組。新增例外要連理由一起寫在這裡。
ALLOWED_THIRD_PARTY = {
    ("stt_batch.py", "rapidfuzz"),  # CER 字元編輯距離，不是姓名比對
}


def _imported_modules(tree: ast.AST) -> list[str]:
    mods: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            mods.append(node.module or "")
    return mods


def test_entry_scripts_import_only_stdlib_and_dialname() -> None:
    problems: list[str] = []
    for name in ENTRIES:
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        for mod in _imported_modules(tree):
            top = mod.split(".")[0]
            if top in sys.stdlib_module_names or top == "dialname":
                continue
            if (name, top) in ALLOWED_THIRD_PARTY:
                continue
            problems.append(f"{name}: imports {mod}")
    assert not problems, (
        "入口腳本只能 import stdlib 或 dialname（例外需登記在 ALLOWED_THIRD_PARTY）：\n"
        + "\n".join(problems)
    )


def test_no_entry_reimplements_core_public_api() -> None:
    """入口不得定義與 core 公開函式同名的實作（抄一份就走了）。"""
    from dialname import core

    public = {n for n in dir(core) if not n.startswith("_") and callable(getattr(core, n))}
    problems: list[str] = []
    for name in ENTRIES:
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in public:
                problems.append(f"{name}:{node.lineno} 重新定義 core.{node.name}")
    assert not problems, "\n".join(problems)
