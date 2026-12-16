"""The game in the channel `!help` activity."""

from camosur.brain.testing import ALICE, PK, deliver, outbox
from camosur.brain.west_marches.tests.support import open_campaign

OWNER = "erin!~erin@2001:db8:754:3c00::1"


def test_bare_help_lists_the_game_among_the_public_commands(app, feed):
    deliver(app, feed.line(PK, ALICE, "!help"))
    texts = [i["text"] for i in outbox(app.store.db)]
    assert any(t.startswith("!dnd <command|action>:") for t in texts)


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
