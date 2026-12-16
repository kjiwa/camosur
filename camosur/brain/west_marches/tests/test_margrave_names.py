"""The game and its tests reach margrave only through its public names."""

import ast
import importlib
from pathlib import Path

import margrave

GAME = Path(__file__).resolve().parents[1]


def used_names(path):
    """The (module, name) pairs of margrave that the file imports or reaches by attribute."""
    tree = ast.parse(path.read_text(), str(path))
    modules = {}
    used = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "margrave":
                for alias in node.names:
                    modules[alias.asname or alias.name] = alias.name
                    used.add(("margrave", alias.name))
            elif node.module.startswith("margrave."):
                used.update((node.module, alias.name) for alias in node.names)
        elif isinstance(node, ast.Import):
            used.update(
                (alias.name, "")
                for alias in node.names
                if alias.name.startswith("margrave.")
            )
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in modules
        ):
            used.add((f"margrave.{modules[node.value.id]}", node.attr))
    return used


def offences(module, name):
    root, _, child = module.partition(".")
    if module == "margrave":
        return name not in margrave.__all__
    if child not in margrave.__all__:
        return True
    if not name:
        return False
    public = getattr(importlib.import_module(module), "__all__", ())
    return name not in public


def test_the_game_uses_only_public_margrave_names():
    found = sorted(
        f"{path.relative_to(GAME)}: {module}.{name}"
        for path in GAME.rglob("*.py")
        for module, name in used_names(path)
        if offences(module, name)
    )
    assert found == []
