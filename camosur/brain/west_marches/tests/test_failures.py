"""An action that raises reaches the host's error log, whichever path ran it."""

import ast
import logging
from dataclasses import replace
from pathlib import Path

from margrave import actions

from camosur.brain.west_marches import log_failure
from camosur.brain.west_marches.tests.support import make

GAME = Path(__file__).resolve().parents[1]


def _loads(path: Path) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) in ("table.load", "table.Table")
    ]


def test_every_table_the_game_opens_reports_failures():
    offenders = [
        f"{path.relative_to(GAME)}:{call.lineno}"
        for path in GAME.rglob("*.py")
        if "tests" not in path.parts
        for call in _loads(path)
        if "on_failure" not in {k.arg for k in call.keywords}
    ]
    assert offenders == []


def test_an_action_that_raises_is_logged_with_its_traceback(monkeypatch, caplog):
    def broken(table, args):
        raise KeyError("surprise")

    monkeypatch.setitem(actions.EXECUTORS, "roll", broken)
    board = replace(make(), on_failure=log_failure)
    _, made = actions.call(board, "roll", {"dice": "1d4"})
    assert made.line == "error: the tool failed"
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.name == "brain"
    assert record.getMessage() == "west_marches tool failed: roll"
    assert record.exc_info is not None and record.exc_info[0] is KeyError
