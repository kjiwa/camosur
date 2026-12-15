"""The game reaches the host only through its public names."""

import ast
from pathlib import Path

GAME = Path(__file__).resolve().parents[1] / "west_marches"
HOST = "camosur."
OWN = "camosur.brain.west_marches"


def _is_host(module: str | None) -> bool:
    return bool(module) and module.startswith(HOST) and not module.startswith(OWN)


def _private_reaches(tree: ast.AST) -> list[int]:
    """Lines that import a `_name` from a host module, or read one off a host module alias."""
    aliases: set[str] = set()
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and _is_host(node.module):
            for alias in node.names:
                if alias.name.startswith("_"):
                    lines.append(node.lineno)
                else:
                    aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            aliases.update(a.asname or a.name for a in node.names if _is_host(a.name))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and node.attr.startswith("_")
            and not node.attr.startswith("__")
            and isinstance(node.value, ast.Name)
            and node.value.id in aliases
        ):
            lines.append(node.lineno)
    return lines


def test_the_game_uses_no_private_host_name():
    offenders = [
        f"{path.relative_to(GAME).as_posix()}:{line}"
        for path in sorted(GAME.rglob("*.py"))
        if "tests" not in path.parts
        for line in _private_reaches(ast.parse(path.read_text(), filename=str(path)))
    ]
    assert offenders == []
