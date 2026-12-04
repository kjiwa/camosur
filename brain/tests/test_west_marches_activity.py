# ruff: noqa: F401, F811
from brain import llm
from brain.activities import ACTIVITIES
from brain.chat import CHAT
from brain.tests.test_handler import (
    ALICE,
    PK,
    app,
    clock,
    deliver,
    feed,
    here,
    outbox,
)
from brain.tests.test_west_marches_turn import (
    BOB,
    CAROL,
    PARTY,
    start,
    west_marches_app,
)
from brain.tests.west_marches_support import ScriptedBedrock, away, open_campaign, says
from brain.turn.people import observe
from brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session
from brain.west_marches import expedition
from brain.west_marches.activity import WEST_MARCHES
from brain.west_marches.characters import Character
from brain.west_marches.store import campaign_store

HOUR = 3600.0


def session(app):
    return open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)


def held(app):
    opened = session(app)
    app.store.acquire_lock(PK, "test")
    opened.holder = "test"
    return opened


def claimed(app, feed, *lines, kind="say"):
    for source, text in lines:
        feed.line(PK, source, text, kind=kind)
    opened = session(app)
    return [
        h.event["text"]
        for h in WEST_MARCHES.claim(opened, observe(opened, opened.recent))
    ]


def test_west_marches_runs_before_chat():
    chat_idx = ACTIVITIES.index(CHAT)
    assert ACTIVITIES.index(WEST_MARCHES) < chat_idx


def test_dnd_help_replies_via_notice_to_sender(west_marches_app, feed, clock):
    open_campaign(west_marches_app.store)
    deliver(west_marches_app, feed.line(PK, ALICE, "!dnd help"))
    deliver(west_marches_app, feed.line(PK, CAROL, "!dnd"))
    queued = outbox(west_marches_app.store.db)
    assert queued
    assert all(i["kind"] == "notice" for i in queued)
    assert any(i["target"] == "alice" and "character:" in i["text"] for i in queued)
    assert any(i["target"] == "carol" and "character:" in i["text"] for i in queued)


def test_west_marches_claims_dnd_say_and_act_lines_and_leaves_unprefixed_to_chat(
    west_marches_app, here, feed, clock
):
    start(west_marches_app, clock)
    assert claimed(
        west_marches_app,
        feed,
        (ALICE, "!dnd I open the door"),
        (BOB, "unprefixed banter"),
    ) == ["!dnd I open the door"]
    assert claimed(west_marches_app, feed, (BOB, "!dnd waves"), kind="act") == [
        "!dnd I open the door",
        "!dnd waves",
    ]


def test_west_marches_claims_dnd_from_guests_and_non_party_in_channel(
    west_marches_app, here, feed, clock, db
):
    start(west_marches_app, clock)
    db.put("MASK", "dave#1", {"handle": "dave", "mask": "*!*dave@192.0.2.1"})
    got = claimed(
        west_marches_app,
        feed,
        (CAROL, "!dnd help"),
        ("dave!~dave@192.0.2.1", "!dnd I sneak in"),
        (ALICE, "just chatting"),
    )
    assert got == ["!dnd help", "!dnd I sneak in"]


def test_west_marches_does_not_claim_unprefixed_lines_or_dms(
    west_marches_app, here, feed, clock
):
    start(west_marches_app, clock)
    assert claimed(west_marches_app, feed, (ALICE, "I open the door")) == []


def test_west_marches_claims_dnd_even_while_camosur_is_away_or_no_expedition(
    west_marches_app, feed, clock
):
    open_campaign(west_marches_app.store)
    assert claimed(west_marches_app, feed, (ALICE, "!dnd help")) == ["!dnd help"]


def test_dnd_lines_reach_game_and_unprefixed_lines_reach_chat(
    west_marches_app, here, feed, clock, monkeypatch
):
    start(west_marches_app, clock)
    seen = []
    monkeypatch.setattr(
        WEST_MARCHES, "turn", lambda s, h: seen.append(("west_marches", h))
    )
    monkeypatch.setattr(CHAT, "turn", lambda s, h: seen.append(("chat", h)))
    deliver(
        west_marches_app,
        feed.line(PK, ALICE, "!dnd I open the door"),
        feed.line(PK, CAROL, "camosur: hi"),
    )
    assert [(who, [h.event["text"] for h in heard]) for who, heard in seen] == [
        ("west_marches", ["!dnd I open the door"]),
        ("chat", ["camosur: hi"]),
    ]


def test_tick_plays_the_unanswered_party_dnd_lines(
    west_marches_app, here, feed, clock, db
):
    start(west_marches_app, clock)
    llm.use(ScriptedBedrock(says("The door creaks open.")))
    last = feed.line(PK, ALICE, "!dnd I open the door")
    feed.line(PK, CAROL, "who is that")
    WEST_MARCHES.tick(held(west_marches_app))
    assert [i["text"] for i in outbox(db)] == ["The door creaks open."]
    assert west_marches_app.store.pk_state(PK)["answered"] == last["sk"]
    west_marches_app.store.release_lock(PK, "test")
    WEST_MARCHES.tick(held(west_marches_app))
    assert len(outbox(db)) == 1


def test_tick_leaves_answered_lines_and_an_away_camosur_alone(
    west_marches_app, here, feed, clock, db
):
    start(west_marches_app, clock)
    llm.use(ScriptedBedrock())
    line = feed.line(PK, ALICE, "!dnd I open the door")
    west_marches_app.store.update_pk_state(PK, {"answered": line["sk"]})
    WEST_MARCHES.tick(held(west_marches_app))
    assert outbox(db) == []


def test_tick_in_hard_spend_posts_one_camp_line_a_day_and_marks_answered(
    west_marches_app, here, feed, clock, db
):
    start(west_marches_app, clock)
    west_marches_app.store.update_budget_state({"hard_until": "2026-12-01"})
    llm.use(ScriptedBedrock())
    last = feed.line(PK, ALICE, "!dnd I open the door")
    WEST_MARCHES.tick(held(west_marches_app))
    west_marches_app.store.release_lock(PK, "test")
    feed.line(PK, BOB, "!dnd and I look around")
    WEST_MARCHES.tick(held(west_marches_app))
    assert [i["text"] for i in outbox(db)] == [west_marches_app.persona.camp[0]]
    assert west_marches_app.store.pk_state(PK)["answered"] > last["sk"]


def test_tick_ends_a_timed_out_expedition_and_brings_the_party_home(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 3 * HOUR)
    WEST_MARCHES.tick(session(app))
    gs = campaign_store(app.store)
    done = gs.expedition("west", exp.id)
    assert done.status == expedition.DONE
    assert done.ended == clock.now
    for handle in ("ada", "bob"):
        back = Character.from_item(gs.pc("west", handle))
        assert back.expedition is None
        assert back.xp == 150
    (entry,) = gs.journal("west", 10)
    assert entry["author"] == "camosur"
    assert entry["text"] == expedition.summary(done)
    assert entry["expedition"] == exp.id


def test_tick_leaves_a_recent_expedition_alone(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 2 * HOUR)
    WEST_MARCHES.tick(session(app))
    gs = campaign_store(app.store)
    assert gs.expedition("west", exp.id) == exp
    assert gs.journal("west", 10) == []


def test_tick_ignores_a_channel_with_no_campaign(app, here):
    WEST_MARCHES.tick(session(app))


def test_forget_deletes_the_players_characters(app, here, clock):
    open_campaign(app.store)
    away(app.store, clock.now)
    WEST_MARCHES.forget(app.store, "ada")
    gs = campaign_store(app.store)
    assert gs.pc_campaigns("ada") == []
    assert gs.pc("west", "bob") != {}


def test_forget_brings_home_a_party_the_handle_was_alone_in(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 600, party=("ada",))
    WEST_MARCHES.forget(app.store, "ada")
    gs = campaign_store(app.store)
    done = gs.expedition("west", exp.id)
    assert done.status == expedition.DONE
    assert done.party == ()
    (entry,) = gs.journal("west", 10)
    assert entry["author"] == "GM"


def test_forget_leaves_a_shared_expedition_active(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 600)
    WEST_MARCHES.forget(app.store, "ada")
    gs = campaign_store(app.store)
    kept = gs.expedition("west", exp.id)
    assert (kept.status, kept.party) == (expedition.ACTIVE, ("bob",))
    assert gs.journal("west", 10) == []


def test_west_marches_actions_and_tick_run_while_camosur_is_away(
    west_marches_app, feed, clock, db
):
    start(west_marches_app, clock)
    west_marches_app.store.update_presence(
        "efnet", {"here": False, "until": "2026-11-20T19:00:00"}
    )
    llm.use(ScriptedBedrock(says("The door opens."), says("You see a dusty hall.")))

    deliver(west_marches_app, feed.line(PK, ALICE, "!dnd I open the door"))
    assert [i["text"] for i in outbox(db)] == ["The door opens."]

    feed.line(PK, ALICE, "!dnd I look inside", ago=-1)
    WEST_MARCHES.tick(held(west_marches_app))
    assert [i["text"] for i in outbox(db)] == [
        "The door opens.",
        "You see a dusty hall.",
    ]


def test_west_marches_narration_does_not_mark_chat_session_opened_or_caught_up(
    west_marches_app, here, feed, clock
):
    from brain.chat.marks import CAUGHT_UP, OPENED

    start(west_marches_app, clock)
    llm.use(ScriptedBedrock(says("The door creaks open.")))

    deliver(west_marches_app, feed.line(PK, ALICE, "!dnd I open the door"))

    state = west_marches_app.store.pk_state(PK)
    assert OPENED not in state
    assert CAUGHT_UP not in state


def test_tick_announces_timed_out_expedition(west_marches_app, here, clock, db):
    open_campaign(west_marches_app.store)
    exp = away(west_marches_app.store, clock.now - 12 * 3600)
    WEST_MARCHES.tick(held(west_marches_app))
    lines = [i["text"] for i in outbox(db)]
    assert any(exp.id in line and "timed out" in line for line in lines)


def test_tick_replays_unanswered_dnd_commands_after_batch_failure(
    west_marches_app, feed, clock, db, monkeypatch
):
    start(west_marches_app, clock)
    feed.line(PK, ALICE, "!dnd map", ago=10)
    feed.line(PK, ALICE, "!dnd journal", ago=5)
    sess = held(west_marches_app)
    heard = WEST_MARCHES.claim(sess, observe(sess, sess.recent))

    real_run = WEST_MARCHES._run_command
    calls = {"n": 0}

    def boom_first(s, h, body, step):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient")
        return real_run(s, h, body, step)

    monkeypatch.setattr(WEST_MARCHES, "_run_command", boom_first)
    try:
        WEST_MARCHES.turn(sess, heard)
    except RuntimeError:
        pass
    assert outbox(db) == []

    monkeypatch.setattr(WEST_MARCHES, "_run_command", real_run)
    WEST_MARCHES.tick(sess)
    lines = [i["text"] for i in outbox(db)]
    assert any("journal" in line for line in lines)
