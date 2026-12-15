"""The game's core imports the standard library and itself, nothing of the host."""

import ast
import sys
from pathlib import Path

GAME = Path(__file__).resolve().parents[1] / "west_marches"
OWN = "camosur.brain.west_marches"
CORE = (
    "campaigns",
    "characters",
    "dice",
    "encounters",
    "expedition",
    "hexmap",
    "intent",
    "journal",
    "loot",
    "memory",
    "repository",
    "roster",
    "rounds",
    "rules",
    "sites",
    "srd",
    "table",
    "text",
    "tools",
    "town",
)


def _modules(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append((node.lineno, node.module))
            if node.module == OWN:
                found += [(node.lineno, f"{OWN}.{a.name}") for a in node.names]
    return found


def _allowed(module: str) -> bool:
    if module.split(".")[0] in sys.stdlib_module_names:
        return True
    return module == OWN or any(module == f"{OWN}.{name}" for name in CORE)


def test_every_core_module_exists():
    assert [n for n in CORE if not (GAME / f"{n}.py").exists()] == []


def test_the_core_imports_only_the_standard_library_and_itself():
    offenders = [
        f"{name}.py:{line} {module}"
        for name in CORE
        if (GAME / f"{name}.py").exists()
        for line, module in _modules(ast.parse((GAME / f"{name}.py").read_text()))
        if not _allowed(module)
    ]
    assert offenders == []
