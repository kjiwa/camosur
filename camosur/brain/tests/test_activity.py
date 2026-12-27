# ruff: noqa: F401, F811
import tomllib
from pathlib import Path

import pytest

from camosur.brain import activities
from camosur.brain.chat import CHAT
from camosur.brain.store import LOCK_SECONDS, LockBusy
from camosur.brain.testing import ALICE, PK, deliver, logged, outbox, put_state
from camosur.brain.tests.test_handler import (
    SESSION_STATE,
    app,
    bedrock,
    clock,
    feed,
    here,
    set_chattiness,
)
from camosur.brain.turn.marks import mark_answered
from camosur.brain.turn.serve import serve_batch, tick
from camosur.brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session


class Stub:
    def __init__(self, fail=False, fail_turn=False, holds=False):
        self.fail = fail
        self.fail_turn = fail_turn
        self.held = holds
        self.turns = []

    def claim(self, session, heard):
        return [h for h in heard if h.event["text"].startswith("!stub")]

    def turn(self, session, heard):
        self.turns.append([h.event["text"] for h in heard])
        if self.fail_turn:
            raise RuntimeError("stub turn boom")

    def holds(self, session):
        return self.held

    def tick(self, session):
        if self.fail:
            raise RuntimeError("stub boom")


def test_a_claiming_activity_takes_its_lines_and_the_rest_reach_chat(
    app, here, feed, bedrock, db, monkeypatch
):
    stub = Stub()
    monkeypatch.setattr(activities, "activities", lambda: (stub, CHAT))
    lines = [
        feed.line(PK, ALICE, "!stub roll"),
        feed.line(PK, ALICE, "camosur: hey"),
    ]

    deliver(app, *lines)

    assert stub.turns == [["!stub roll"]]
    (call,) = bedrock.calls
    focus = call["messages"][0]["content"][0]["text"].split("Lines for you")[1]
    assert "camosur: hey" in focus
    assert "!stub roll" not in focus
    assert outbox(db)


def test_an_activity_tick_error_does_not_stop_the_others_and_is_counted(
    app, here, feed, bedrock, db, monkeypatch, caplog
):
    monkeypatch.setattr(activities, "activities", lambda: (Stub(fail=True), CHAT))
    feed.line(PK, ALICE, "camosur: hey", ago=60)

    tick(app)

    assert outbox(db)
    out = logged(caplog)
    assert "RuntimeError: stub boom" in caplog.text
    assert "tick channels=1 busy=0 failed=1" in out


def test_an_activity_turn_error_leaves_chats_turn_run_and_is_reraised(
    app, here, feed, bedrock, db, monkeypatch
):
    stub = Stub(fail_turn=True)
    monkeypatch.setattr(activities, "activities", lambda: (stub, CHAT))
    lines = [
        feed.line(PK, ALICE, "!stub roll"),
        feed.line(PK, ALICE, "camosur: hey"),
    ]

    with pytest.raises(RuntimeError, match="stub turn boom"):
        deliver(app, *lines)

    assert stub.turns == [["!stub roll"]]
    assert outbox(db)


class Marking(Stub):
    def turn(self, session, heard):
        super().turn(session, heard)
        mark_answered(session, heard[-1].event["sk"])


def test_a_later_activitys_mark_does_not_hide_an_earlier_chat_line(
    app, here, feed, bedrock, db, monkeypatch
):
    stub = Marking()
    monkeypatch.setattr(activities, "activities", lambda: (stub, CHAT))
    lines = [
        feed.line(PK, ALICE, "camosur: hey"),
        feed.line(PK, ALICE, "!stub roll"),
    ]

    deliver(app, *lines)

    assert stub.turns == [["!stub roll"]]
    (call,) = bedrock.calls
    assert "camosur: hey" in call["messages"][0]["content"][0]["text"]
    assert outbox(db)


def test_redelivered_answered_lines_reach_no_activity(
    app, here, feed, bedrock, db, monkeypatch
):
    stub = Stub()
    monkeypatch.setattr(activities, "activities", lambda: (stub, CHAT))
    lines = [feed.line(PK, ALICE, "!stub roll"), feed.line(PK, ALICE, "camosur: hey")]
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    mark_answered(session, lines[-1]["sk"])

    deliver(app, *lines)

    assert stub.turns == []
    assert bedrock.calls == []


def test_a_held_turn_has_no_ambient_chat(app, here, feed, bedrock, db, monkeypatch):
    monkeypatch.setattr(activities, "activities", lambda: (Stub(holds=True), CHAT))
    app.rng.value = 0.0

    deliver(app, feed.line(PK, ALICE, "anyone seen the build?"))

    assert bedrock.calls == []
    assert outbox(db) == []


def test_a_held_tick_skips_the_opener(app, feed, bedrock, db, store, monkeypatch):
    put_state(store, SESSION_STATE)
    set_chattiness(db, 5)
    feed.line(PK, ALICE, "morning all", ago=3 * 3600)
    app.rng.value = 0.0
    monkeypatch.setattr(activities, "activities", lambda: (Stub(holds=True), CHAT))

    tick(app)

    assert bedrock.calls == []
    assert outbox(db) == []


def test_a_non_chat_holding_activity_does_not_extend_presence(
    app, feed, bedrock, store, monkeypatch
):
    store.db.delete("SELF", "SCHEDULE")
    put_state(
        store,
        {
            "here": True,
            "until": "2026-11-20T20:00:00",
            "window_end": "2026-11-20T20:00:00",
        },
    )
    monkeypatch.setattr(activities, "activities", lambda: (Stub(holds=True), CHAT))

    tick(app)

    assert store.presence("efnet")["until"] == "2026-11-20T20:00:00"
    assert not store.presence("efnet")["here"]


def test_chat_with_owed_lines_extends_presence(app, feed, bedrock, store):
    store.db.delete("SELF", "SCHEDULE")
    put_state(
        store,
        {
            "here": True,
            "until": "2026-11-20T20:00:00",
            "window_end": "2026-11-20T20:00:00",
        },
    )
    feed.line(PK, ALICE, "camosur: hi", ago=60)

    tick(app)

    assert store.presence("efnet")["until"] == "2026-11-20T20:10:00"


def test_only_chat_and_activities_import_brain_chat():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    forbidden = {
        "camosur.brain.chat",
        "camosur.brain.presence",
        "camosur.brain.schedule",
        "camosur.brain.chattiness",
        "camosur.brain.turn.attendance",
        "camosur.brain.turn.log",
    }
    forbidden_names = {"chat", "presence", "schedule", "chattiness"}
    offenders: list[str] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if (
            rel.parts[0] in ("chat", "tests", "evals", "west_marches")
            or rel.as_posix() == "activities.py"
        ):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in forbidden or alias.name.startswith(
                        "camosur.brain.chat."
                    ):
                        offenders.append(f"{rel.as_posix()}:{alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if (
                    mod in forbidden
                    or mod.startswith("camosur.brain.chat.")
                    or (
                        mod == "camosur.brain"
                        and any(a.name in forbidden_names for a in node.names)
                    )
                ):
                    offenders.append(f"{rel.as_posix()}:{mod}")
    assert offenders == []


def test_a_session_with_an_owed_line_leaves_when_spending_is_hard(
    app, feed, bedrock, store, caplog
):
    store.db.delete("SELF", "SCHEDULE")
    put_state(
        store,
        {
            "here": True,
            "until": "2026-11-20T20:00:00",
            "window_end": "2026-11-20T20:00:00",
        },
    )
    store.update_budget_state({"hard_until": "2026-11-21"})
    feed.line(PK, ALICE, "camosur: hi", ago=60)
    caplog.set_level("INFO")

    tick(app)

    assert store.presence("efnet")["until"] == "2026-11-20T20:00:00"
    assert "presence change=extend" not in logged(caplog)
    assert "presence change=leave" in logged(caplog) or "change=announce" in logged(
        caplog
    )
    assert bedrock.calls == []


def test_renewing_a_lock_fails_for_another_holder(store, clock):
    store.acquire_lock(PK, "one")
    clock.now += LOCK_SECONDS - 1
    assert store.renew_lock(PK, "one")
    clock.now += LOCK_SECONDS - 1
    with pytest.raises(LockBusy):
        store.acquire_lock(PK, "two")
    clock.now += LOCK_SECONDS
    store.acquire_lock(PK, "two")
    assert not store.renew_lock(PK, "one")


def test_load_activities_orders_entry_points_before_chat_and_skips_broken(
    monkeypatch, caplog
):
    from types import SimpleNamespace

    from camosur.brain.activity import CommandSpec
    from camosur.brain.seen import SEEN
    from camosur.brain.slap import SLAP
    from camosur.brain.weather import WEATHER
    from camosur.brain.west_marches.activity import WEST_MARCHES
    from camosur.brain.yomama import YOMAMA

    class Extra:
        commands = (CommandSpec(("!extra",)), CommandSpec(("!secret",), hidden=True))

        def claim(self, session, heard):
            return []

        def turn(self, session, heard):
            pass

        def holds(self, session):
            return False

        def tick(self, session):
            pass

        def forget(self, store, handle):
            return []

        def channel_note(self, session):
            return ""

    extra = Extra()

    class Ep:
        def __init__(self, name, value=None, fail=False):
            self.name = name
            self._value = value
            self._fail = fail

        def load(self):
            if self._fail:
                raise RuntimeError("broken plugin")
            return self._value

    monkeypatch.setattr(
        activities,
        "entry_points",
        lambda group: [
            Ep("broken", fail=True),
            Ep("dup", value=WEST_MARCHES),
            Ep("chat", value=CHAT),
            Ep("extra", value=extra),
        ],
    )
    from camosur.brain.help.activity import HELP

    with caplog.at_level("ERROR", logger="brain"):
        loaded = activities.load_activities()
    assert loaded == (HELP, WEST_MARCHES, SLAP, SEEN, WEATHER, YOMAMA, extra, CHAT)
    assert activities.public_commands(loaded) == (
        "!help",
        "!dnd",
        "!slap",
        "!seen",
        "!weather",
        "!yomama",
        "!extra",
    )
    assert "broken" in caplog.text


def test_chat_claim_respects_ignore_prefixes_and_per_network_override(
    app, here, feed, bedrock, db, monkeypatch
):
    import dataclasses

    class Custom(Stub):
        commands = ()

        def claim(self, session, heard):
            return [h for h in heard if h.event["text"].startswith("!custom")]

    custom = Custom()
    monkeypatch.setattr(activities, "activities", lambda: (custom, CHAT))
    deliver(
        app,
        feed.line(PK, ALICE, "!custom arg"),
        feed.line(PK, ALICE, ".seen bob"),
        feed.line(PK, ALICE, "...anyway"),
        feed.line(PK, ALICE, "camosur: hi"),
    )
    assert custom.turns == [["!custom arg"]]
    (call,) = bedrock.calls
    prompt = call["messages"][0]["content"][0]["text"]
    focus = prompt.split("Lines for you")[1]
    assert ".seen bob" not in focus
    assert "!custom arg" not in focus
    assert "...anyway" in prompt

    bedrock.calls.clear()
    bedrock.text = "hey"
    net = dataclasses.replace(app.config.networks["efnet"], ignore_prefixes=())
    app.config = dataclasses.replace(app.config, networks={"efnet": net})
    deliver(app, feed.line(PK, ALICE, ".seen bob"))
    assert len(bedrock.calls) == 1


def test_pyproject_entry_points_match_the_default_list():
    pyproject = Path(__file__).parents[3] / "pyproject.toml"
    declared = tomllib.loads(pyproject.read_text())["project"]["entry-points"]
    assert (
        tuple(declared[activities.ENTRY_POINT_GROUP].items())
        == activities.DEFAULT_ENTRY_POINTS
    )
