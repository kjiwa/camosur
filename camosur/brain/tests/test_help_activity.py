"""Tests for the channel `!help` activity."""

# ruff: noqa: F401, F811
from camosur.brain.activities import activities, public_commands
from camosur.brain.help.activity import HELP
from camosur.brain.tests.test_handler import (
    ALICE,
    PK,
    app,
    bedrock,
    clock,
    deliver,
    feed,
    outbox,
)
from camosur.brain.tests.test_west_marches_turn import CAROL
from camosur.brain.tests.west_marches_support import open_campaign

OWNER = "erin!~erin@2001:db8:754:3c00::1"


def test_help_is_registered_and_public():
    assert HELP in activities()
    assert "!help" in public_commands()


def test_bare_help_lists_public_commands_via_notice(app, feed):
    deliver(app, feed.line(PK, ALICE, "!help"))
    queued = outbox(app.store.db)
    assert queued
    assert all(i["kind"] == "notice" and i["target"] == "alice" for i in queued)
    texts = [i["text"] for i in queued]
    assert any(t.startswith("!help [command]:") for t in texts)
    assert any(t.startswith("!dnd <command|action>:") for t in texts)
    assert any(t.startswith("!slap <nick> [with <item>]:") for t in texts)
    assert texts[-1] == '"!help <command>" shows details'


def test_help_for_simple_command_and_unknown_command(app, feed):
    deliver(
        app,
        feed.line(PK, ALICE, "!help slap", ago=2),
        feed.line(PK, CAROL, "!help !slap", ago=1),
        feed.line(PK, CAROL, "!help nonexistent"),
    )
    queued = outbox(app.store.db)
    assert all(i["kind"] == "notice" for i in queued)
    alice = [i["text"] for i in queued if i["target"] == "alice"]
    carol = [i["text"] for i in queued if i["target"] == "carol"]
    assert alice == [
        "!slap <nick> [with <item>]: playfully slap someone in the channel"
    ]
    assert set(carol) == {
        "!slap <nick> [with <item>]: playfully slap someone in the channel",
        'no command "nonexistent"; "!help" lists commands',
    }


def test_help_for_dnd_delegates_to_game_registry_for_player_and_owner(app, feed):
    open_campaign(app.store)
    deliver(app, feed.line(PK, ALICE, "!help dnd"))
    deliver(app, feed.line(PK, OWNER, "!help dnd expedition"))
    queued = outbox(app.store.db)
    assert all(i["kind"] == "notice" for i in queued)
    alice = [i["text"] for i in queued if i["target"] == "alice"]
    owner_lines = [i["text"] for i in queued if i["target"] == "erin"]
    assert any(t.startswith("  character: ") for t in alice)
    assert any(t.startswith("!dnd expedition start") for t in owner_lines)
