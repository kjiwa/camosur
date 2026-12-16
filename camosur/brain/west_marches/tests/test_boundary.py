"""The game reaches the rest of camosur only through public names, and never its IRC client or relay."""

import ast
from pathlib import Path

GAME = Path(__file__).resolve().parents[1]
HOST = "camosur"
TRANSPORTS = ("camosur.irc", "camosur.relay")


def _sources():
    return [
        (path, ast.parse(path.read_text(), filename=str(path)))
        for path in sorted(GAME.rglob("*.py"))
        if "tests" not in path.parts
    ]


def _is_host(module: str | None) -> bool:
    return module is not None and (module == HOST or module.startswith(f"{HOST}."))


def _host_imports(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and _is_host(node.module):
            found.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            found += [(node.lineno, a.name) for a in node.names if _is_host(a.name)]
    return found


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
        for path, tree in _sources()
        for line in _private_reaches(tree)
    ]
    assert offenders == []


def test_the_game_reaches_neither_the_irc_client_nor_the_relay():
    offenders = [
        f"{path.relative_to(GAME).as_posix()}:{line} {module}"
        for path, tree in _sources()
        for line, module in _host_imports(tree)
        if any(module == t or module.startswith(f"{t}.") for t in TRANSPORTS)
    ]
    assert offenders == []


def test_the_game_imports_no_test_module_of_the_host():
    offenders = [
        f"{path.relative_to(GAME).as_posix()}:{line} {module}"
        for path, tree in _sources()
        for line, module in _host_imports(tree)
        if ".tests" in module
    ]
    assert offenders == []
