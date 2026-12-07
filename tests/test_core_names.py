"""The core names no job launcher: outside `src/tracker/profiles/`, no identifier, string (routes, JSON
fields, messages) or comment contains a launcher's words. Comments and docstrings may name Slurm as an
example; the config key `slurm_match_window_minutes` stays as the old name of `job_match_window_minutes`.
A lab folder can check that the core names nothing of the lab with `lab_findings`-style tests of its own."""

import ast
import io
import re
import tokenize
from pathlib import Path

PACKAGE = Path(__file__).parent.parent / "src" / "tracker"
LAUNCHER_WORDS = re.compile(r"slurm|sbatch|sacct|hpc", re.IGNORECASE)
NOT_IN_PROSE = re.compile(r"sbatch|sacct|hpc", re.IGNORECASE)  # prose may name Slurm as an example
ALLOWED_STRING = "slurm_match_window_minutes"


def core_files() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py")
                  if "profiles" not in p.relative_to(PACKAGE).parts)


def prose_strings(tree: ast.AST) -> set[int]:
    """The ids of the string constants that are statements of their own: docstrings."""
    return {id(node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)}


def names(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        return [node.attr]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, ast.keyword) and node.arg is not None:
        return [node.arg]
    if isinstance(node, ast.alias):
        return [node.name, node.asname or ""]
    if isinstance(node, ast.ImportFrom):
        return [node.module or ""]
    return []


def findings(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    prose = prose_strings(tree)
    found = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        found += [f"{path.name}:{line}: name {name}" for name in names(node) if LAUNCHER_WORDS.search(name)]
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            pattern = NOT_IN_PROSE if id(node) in prose else LAUNCHER_WORDS
            if pattern.search(node.value.replace(ALLOWED_STRING, "")):
                found.append(f"{path.name}:{line}: string {node.value[:60]!r}")
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT and NOT_IN_PROSE.search(token.string):
            found.append(f"{path.name}:{token.start[0]}: comment {token.string!r}")
    return found


def test_the_check_finds_launcher_words(tmp_path):
    sample = tmp_path / "sample.py"
    sample.write_text('"""Slurm is fine here."""\n# sbatch is not\nslurm_root = 1\n'
                      'route = "/run/slurm_log"\nkey = "slurm_match_window_minutes"\n')
    assert sorted(f.split(": ")[1].split(" ")[0] for f in findings(sample)) == ["comment", "name", "string"]


def test_the_core_names_no_launcher():
    files = core_files()
    assert PACKAGE / "config.py" in files and PACKAGE / "chat" / "approvals.py" in files and not any("profiles" in p.parts for p in files)
    assert [f for path in files for f in findings(path)] == []
