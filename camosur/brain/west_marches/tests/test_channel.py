import pytest

from camosur.brain.testing import ALICE, FRIDAY_8PM, PK, deliver, outbox
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import with_game_route


@pytest.fixture
def clock(clock):
    clock.now = FRIDAY_8PM.timestamp()
    return clock


def test_west_marches_activity_events_are_isolated_from_banter_and_farewells(
    app, here, feed, bedrock, db, store, clock
):
    from camosur.brain.chat.farewell import farewell_action
    from camosur.brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session

    db.put(
        PK,
        "META",
        {
            "network": "efnet",
            "name": "#lobby",
            "joined": True,
        },
    )
    assert campaign_store(store).create_campaign(
        "pilot", "efnet##lobby", "2026-11-26", 7, "Oakby"
    )
    feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human", ago=60)
    db.put(
        PK,
        "EV#2026-11-20T19:59:30+00:00#0001",
        {
            "kind": "say",
            "source": "camosur!~c@h",
            "text": "Expedition 0001 sets out from Oakby.",
            "self": True,
            "activity": "west_marches",
        },
    )

    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    assert farewell_action(session) == "skip"
    assert bedrock.calls == []

    deliver(app, feed.line(PK, ALICE, "camosur: nice weather today", ago=5))
    (call,) = bedrock.calls
    prompt = call["messages"][0]["content"][0]["text"]
    assert "!dnd character new" not in prompt
    assert "Expedition 0001" not in prompt


def test_in_channel_dnd_commands_leader_start_and_opening_scene(
    app, here, feed, bedrock, db, store
):
    app.config = with_game_route(app.config)
    db.put(
        PK,
        "META",
        {
            "network": "efnet",
            "name": "#lobby",
            "joined": True,
        },
    )
    assert campaign_store(store).create_campaign(
        "pilot", "efnet##lobby", "2026-11-26", 7, "Oakby"
    )

    deliver(app, feed.line(PK, "guest!~g@192.0.2.9", "!dnd help", ago=10))
    assert any("character:" in i["text"] for i in outbox(db))

    deliver(app, feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human", ago=9))
    deliver(app, feed.line(PK, ALICE, "!dnd expedition propose Scout the mill", ago=8))

    bedrock.text = (
        "The mist curls off Oakby's gate as you set out. Which road do you take?"
    )
    prev = {i["sk"] for i in outbox(db)}
    deliver(app, feed.line(PK, ALICE, "!dnd expedition start", ago=6))
    new_items = [i for i in outbox(db) if i["sk"] not in prev]
    assert any("Expedition 0001 sets out from Oakby" in i["text"] for i in new_items)
    assert any("The mist curls off Oakby's gate" in i["text"] for i in new_items)
    assert all(i.get("activity") == "west_marches" for i in new_items)

    # Unprefixed chatter stays banter even while an expedition is active
    bedrock.calls.clear()
    prev = {i["sk"] for i in outbox(db)}
    deliver(app, feed.line(PK, ALICE, "camosur: how's the tea?", ago=5))
    assert len(bedrock.calls) == 1
    banter_items = [i for i in outbox(db) if i["sk"] not in prev]
    assert banter_items and all(not i.get("activity") for i in banter_items)
