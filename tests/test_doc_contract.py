"""文件與程式碼的契約：文件說的數字／路徑／指令必須和 repo 一致。

為什麼要有這支：文件重述程式碼是最容易腐壞的一種文字。與其靠人記得同步，
不如讓不同步直接紅燈。每個測試都對應一條原本寫在 AGENTS.md／docs 的散文規則。
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from dialname import core

ROOT = Path(__file__).resolve().parents[1]

AGENT_DOCS = [
    p
    for p in (
        ROOT / "AGENTS.md",
        ROOT / "CONTRIBUTING.md",
        ROOT / "README.md",
        ROOT / "SECURITY.md",
        ROOT / "ROADMAP.md",
        *sorted((ROOT / "docs").glob("*.md")),
    )
    if p.is_file()
]

# 部署主機上才有、repo 內刻意不存在的路徑（gitignored 或執行時產生）
DEPLOY_ONLY_PATHS = {
    "data/aliases.json",
}

PATH_RE = re.compile(r"`((?:dialname|docs|scripts|tests|data)/[A-Za-z0-9_.<>-]+(?:\.[a-z]+)?)`")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _shell_lines(path: Path) -> list[tuple[Path, int, str]]:
    """可執行的 shell 脈絡：*.sh 全文，以及 md 內標為 bash/sh/shell 的圍欄。"""
    out: list[tuple[Path, int, str]] = []
    if path.suffix == ".sh":
        for n, line in enumerate(_read(path).splitlines(), 1):
            out.append((path, n, line))
        return out
    in_block = False
    lang = ""
    for n, line in enumerate(_read(path).splitlines(), 1):
        stripped = line.lstrip()
        if stripped.startswith("```"):
            if in_block:
                in_block = False
            else:
                in_block = True
                lang = stripped[3:].strip().lower()
            continue
        if in_block and lang in ("bash", "sh", "shell"):
            out.append((path, n, line))
    return out


def test_no_uv_run_pytest_in_commands() -> None:
    """統一用 `uv run python -m pytest`：`uv run pytest` 會踩到 .venv shebang 問題。"""
    offenders = []
    files = [*AGENT_DOCS, *sorted((ROOT / "scripts").glob("*.sh"))]
    for path in files:
        for _, n, line in _shell_lines(path):
            if re.search(r"\buv run pytest\b", line):
                offenders.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    assert not offenders, "改用 uv run python -m pytest：\n" + "\n".join(offenders)


def test_dependency_count_claim_matches_pyproject() -> None:
    """文件若寫「正式依賴共 N 個」，N 必須等於 pyproject 的 dependencies 數量。"""
    deps = tomllib.loads(_read(ROOT / "pyproject.toml"))["project"]["dependencies"]
    pattern = re.compile(r"正式依賴共\s*(\d+)\s*個")
    for path in AGENT_DOCS:
        for m in pattern.finditer(_read(path)):
            assert int(m.group(1)) == len(deps), (
                f"{path.relative_to(ROOT)} 說 {m.group(1)} 個依賴，"
                f"pyproject.toml 有 {len(deps)} 個"
            )


def test_documented_constants_match_core() -> None:
    """文件裡 `` `CONST` `` 後面第一個數字必須等於 core 的值（單一事實來源）。"""
    expected: dict[str, float] = {
        "MIN_SCORE": core.MIN_SCORE,
        "HOMOPHONE_FLOOR": core.HOMOPHONE_FLOOR,
        "CONFIDENT_SCORE": core.CONFIDENT_SCORE,
        "DEPT_BONUS": core.DEPT_BONUS,
        "DEPT_PENALTY": core.DEPT_PENALTY,
        "TITLE_BONUS": core.TITLE_BONUS,
        "DEPT_SCOPE_MIN": core.DEPT_SCOPE_MIN,
        "PINYIN_EVIDENCE_NO_CHAR": core.PINYIN_EVIDENCE_NO_CHAR,
        "LENGTH_SHRINK_POWER": core.LENGTH_SHRINK_POWER,
    }
    problems = []
    for path in AGENT_DOCS:
        for n, line in enumerate(_read(path).splitlines(), 1):
            for name, value in expected.items():
                if f"`{name}`" not in line:
                    continue
                tail = line.split(f"`{name}`", 1)[1]
                # 只看同一表格欄位；`DEPT_BONUS` / `DEPT_PENALTY` 共用一格，後者是第二個數字
                segment = tail.split("|", 1)[0] if "|" in tail else tail
                numbers = re.findall(r"\d+(?:\.\d+)?", segment)
                if not numbers:
                    continue
                got = float(numbers[-1] if name == "DEPT_PENALTY" else numbers[0])
                if abs(got - value) > 1e-9:
                    problems.append(
                        f"{path.relative_to(ROOT)}:{n}: `{name}` 文件寫 {got}，core 是 {value}"
                    )
    assert not problems, "\n".join(problems)


def test_documented_weights_match_core() -> None:
    """glossary 的 WEIGHTS 列舉必須等於 core.WEIGHTS。"""
    keys = {"char": "char", "partial": "char_partial", "sur": "sur",
            "length": "length", "given": "given", "initials": "initials"}
    text = _read(ROOT / "docs" / "glossary.md") if (ROOT / "docs" / "glossary.md").is_file() else ""
    lines = [line for line in text.splitlines() if "`WEIGHTS`" in line and "char" in line]
    if not lines:
        return  # 這個 repo 佈局沒有 glossary：沒有可對帳的文字
    line = lines[0]
    found = {keys[k]: float(v) for k, v in re.findall(
        r"(char|partial|sur|length|given|initials)\s+\**(\d+\.\d+)", line)}
    assert found == core.WEIGHTS, f"glossary: {found} != core: {core.WEIGHTS}"


def test_weights_sum_to_one() -> None:
    """WEIGHTS 是歸一化的六項加總；改權重不得破壞這一點。"""
    assert abs(sum(core.WEIGHTS.values()) - 1.0) < 1e-9


def test_dept_id_pattern_matches_docs() -> None:
    """文件寫的 dept_id 正規表示式必須就是 core.DEPT_ID_RE。"""
    pattern = core.DEPT_ID_RE.pattern
    needle = re.compile(r"`\^\[a-z\]\[a-z0-9_\]\*\$/`|`\^\[a-z\]\[a-z0-9_\]\*\$`")
    for path in AGENT_DOCS:
        text = _read(path)
        for m in needle.finditer(text):
            assert m.group(0).strip("`") == pattern, (
                f"{path.relative_to(ROOT)} 寫 {m.group(0)}，core 是 `{pattern}`"
            )


def test_inline_code_paths_exist() -> None:
    """文件反引號裡的 repo 路徑必須存在（部署限定路徑除外）。"""
    missing = []
    for path in AGENT_DOCS:
        for n, line in enumerate(_read(path).splitlines(), 1):
            for rel in PATH_RE.findall(line):
                if rel in DEPLOY_ONLY_PATHS:
                    continue
                if not (ROOT / rel).exists():
                    missing.append(f"{path.relative_to(ROOT)}:{n}: {rel}")
    assert not missing, "文件指向不存在的路徑：\n" + "\n".join(missing)


def test_root_instructions_size_budget() -> None:
    """AGENTS.md 每一輪都在 context 裡：用預算當防回漲棘輪，而不是靠自覺。"""
    size = (ROOT / "AGENTS.md").stat().st_size
    assert size <= 7000, f"AGENTS.md {size} bytes 超過 7000；把可測的東西放進測試，不要放回根指令"
