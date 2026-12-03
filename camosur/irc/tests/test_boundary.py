import ast
import sys
from pathlib import Path

PACKAGE = Path(__file__).parents[1]
OWN = "camosur.irc"


def modules():
    return [path for path in PACKAGE.rglob("*.py") if "tests" not in path.parts]


def imported(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield node.module


def allowed(name):
    root = name.split(".")[0]
    return root in sys.stdlib_module_names or name == OWN or name.startswith(OWN + ".")


def test_irc_package_imports_only_the_standard_library_and_itself():
    found = [
        f"{path.relative_to(PACKAGE)}: {name}"
        for path in modules()
        for name in imported(path)
        if not allowed(name)
    ]
    assert found == []


def test_the_boundary_walk_sees_the_modules():
    assert {path.name for path in modules()} >= {"message.py", "tls.py", "ctcp.py"}
