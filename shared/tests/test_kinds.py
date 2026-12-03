import ast
from pathlib import Path

ROOT = Path(__file__).parents[2]
IRC_VERBS = ("PRIVMSG", "ACTION", "NOTICE")
ALLOWED = (ROOT / "relay", ROOT / "camosur" / "irc")


def verb_literals(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Constant) and node.value in IRC_VERBS:
            yield node.lineno, node.value


def test_irc_verbs_are_written_only_in_the_relay_and_camosur_irc():
    sources = [
        path
        for folder in ("brain", "shared", "camosur")
        for path in (ROOT / folder).rglob("*.py")
        if "tests" not in path.parts
        and not any(path.is_relative_to(allowed) for allowed in ALLOWED)
    ]
    found = [
        f"{path.relative_to(ROOT)}:{line} {value!r}"
        for path in sources
        for line, value in verb_literals(path)
    ]
    assert found == []
