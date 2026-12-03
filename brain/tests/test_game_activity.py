# ruff: noqa: F401, F811
from brain import llm
from brain.activities import ACTIVITIES
from brain.chat import CHAT
from brain.game import expedition
from brain.game.activity import GAME
from brain.game.characters import Character
from brain.game.store import game_store
from brain.tests.game_support import ScriptedBedrock, away, open_campaign, says
from brain.tests.test_game_turn import BOB, CAROL, PARTY, game_app, start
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
from brain.turn.people import observe
from brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session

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
    return [h.event["text"] for h in GAME.claim(opened, observe(opened, opened.recent))]


def test_game_runs_before_chat():
    chat_idx = ACTIVITIES.index(CHAT)
    assert ACTIVITIES.index(GAME) < chat_idx


def test_dnd_help_replies_via_notice_to_sender(game_app, feed, clock):
    open_campaign(game_app.store)
    deliver(game_app, feed.line(PK, ALICE, "!dnd help"))
    deliver(game_app, feed.line(PK, CAROL, "!dnd"))
    queued = outbox(game_app.store.db)
    assert queued
    assert all(i["kind"] == "notice" for i in queued)
    assert any(i["target"] == "alice" and "character:" in i["text"] for i in queued)
    assert any(i["target"] == "carol" and "character:" in i["text"] for i in queued)


def test_game_claims_dnd_say_and_act_lines_and_leaves_unprefixed_to_chat(
    game_app, here, feed, clock
):
    start(game_app, clock)
    assert claimed(
        game_app, feed, (ALICE, "!dnd I open the door"), (BOB, "unprefixed banter")
    ) == ["!dnd I open the door"]
    assert claimed(game_app, feed, (BOB, "!dnd waves"), kind="act") == [
        "!dnd I open the door",
        "!dnd waves",
    ]


def test_game_claims_dnd_from_guests_and_non_party_in_channel(
    game_app, here, feed, clock, db
):
    start(game_app, clock)
    db.put("MASK", "dave#1", {"handle": "dave", "mask": "*!*dave@192.0.2.1"})
    got = claimed(
        game_app,
        feed,
        (CAROL, "!dnd help"),
        ("dave!~dave@192.0.2.1", "!dnd I sneak in"),
        (ALICE, "just chatting"),
    )
    assert got == ["!dnd help", "!dnd I sneak in"]


def test_game_does_not_claim_unprefixed_lines_or_dms(game_app, here, feed, clock):
    start(game_app, clock)
    assert claimed(game_app, feed, (ALICE, "I open the door")) == []


def test_game_claims_dnd_even_while_camosur_is_away_or_no_expedition(
    game_app, feed, clock
):
    open_campaign(game_app.store)
    assert claimed(game_app, feed, (ALICE, "!dnd help")) == ["!dnd help"]


def test_dnd_lines_reach_game_and_unprefixed_lines_reach_chat(
    game_app, here, feed, clock, monkeypatch
):
    start(game_app, clock)
    seen = []
    monkeypatch.setattr(GAME, "turn", lambda s, h: seen.append(("game", h)))
    monkeypatch.setattr(CHAT, "turn", lambda s, h: seen.append(("chat", h)))
    deliver(
        game_app,
        feed.line(PK, ALICE, "!dnd I open the door"),
        feed.line(PK, CAROL, "camosur: hi"),
    )
    assert [(who, [h.event["text"] for h in heard]) for who, heard in seen] == [
        ("game", ["!dnd I open the door"]),
        ("chat", ["camosur: hi"]),
    ]


def test_tick_plays_the_unanswered_party_dnd_lines(game_app, here, feed, clock, db):
    start(game_app, clock)
    llm.use(ScriptedBedrock(says("The door creaks open.")))
    last = feed.line(PK, ALICE, "!dnd I open the door")
    feed.line(PK, CAROL, "who is that")
    GAME.tick(held(game_app))
    assert [i["text"] for i in outbox(db)] == ["The door creaks open."]
    assert game_app.store.pk_state(PK)["answered"] == last["sk"]
    game_app.store.release_lock(PK, "test")
    GAME.tick(held(game_app))
    assert len(outbox(db)) == 1


def test_tick_leaves_answered_lines_and_an_away_camosur_alone(
    game_app, here, feed, clock, db
):
    start(game_app, clock)
    llm.use(ScriptedBedrock())
    line = feed.line(PK, ALICE, "!dnd I open the door")
    game_app.store.update_pk_state(PK, {"answered": line["sk"]})
    GAME.tick(held(game_app))
    assert outbox(db) == []


def test_tick_in_hard_spend_posts_one_camp_line_a_day_and_marks_answered(
    game_app, here, feed, clock, db
):
    start(game_app, clock)
    game_app.store.update_budget_state({"hard_until": "2026-12-01"})
    llm.use(ScriptedBedrock())
    last = feed.line(PK, ALICE, "!dnd I open the door")
    GAME.tick(held(game_app))
    game_app.store.release_lock(PK, "test")
    feed.line(PK, BOB, "!dnd and I look around")
    GAME.tick(held(game_app))
    assert [i["text"] for i in outbox(db)] == [game_app.persona.camp[0]]
    assert game_app.store.pk_state(PK)["answered"] > last["sk"]


def test_tick_ends_a_timed_out_expedition_and_brings_the_party_home(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 3 * HOUR)
    GAME.tick(session(app))
    gs = game_store(app.store)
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
    GAME.tick(session(app))
    gs = game_store(app.store)
    assert gs.expedition("west", exp.id) == exp
    assert gs.journal("west", 10) == []


def test_tick_ignores_a_channel_with_no_campaign(app, here):
    GAME.tick(session(app))


def test_forget_deletes_the_players_characters(app, here, clock):
    open_campaign(app.store)
    away(app.store, clock.now)
    GAME.forget(app.store, "ada")
    gs = game_store(app.store)
    assert gs.pc_campaigns("ada") == []
    assert gs.pc("west", "bob") != {}


def test_forget_brings_home_a_party_the_handle_was_alone_in(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 600, party=("ada",))
    GAME.forget(app.store, "ada")
    gs = game_store(app.store)
    done = gs.expedition("west", exp.id)
    assert done.status == expedition.DONE
    assert done.party == ()
    (entry,) = gs.journal("west", 10)
    assert entry["author"] == "GM"


def test_forget_leaves_a_shared_expedition_active(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 600)
    GAME.forget(app.store, "ada")
    gs = game_store(app.store)
    kept = gs.expedition("west", exp.id)
    assert (kept.status, kept.party) == (expedition.ACTIVE, ("bob",))
    assert gs.journal("west", 10) == []


def test_game_actions_and_tick_run_while_camosur_is_away(game_app, feed, clock, db):
    start(game_app, clock)
    game_app.store.update_presence(
        "efnet", {"here": False, "until": "2026-11-20T19:00:00"}
    )
    llm.use(ScriptedBedrock(says("The door opens."), says("You see a dusty hall.")))

    deliver(game_app, feed.line(PK, ALICE, "!dnd I open the door"))
    assert [i["text"] for i in outbox(db)] == ["The door opens."]

    feed.line(PK, ALICE, "!dnd I look inside", ago=-1)
    GAME.tick(held(game_app))
    assert [i["text"] for i in outbox(db)] == [
        "The door opens.",
        "You see a dusty hall.",
    ]


def test_game_narration_does_not_mark_chat_session_opened_or_caught_up(
    game_app, here, feed, clock
):
    from brain.chat.marks import CAUGHT_UP, OPENED

    start(game_app, clock)
    llm.use(ScriptedBedrock(says("The door creaks open.")))

    deliver(game_app, feed.line(PK, ALICE, "!dnd I open the door"))

    state = game_app.store.pk_state(PK)
    assert OPENED not in state
    assert CAUGHT_UP not in state


def test_tick_announces_timed_out_expedition(game_app, here, clock, db):
    open_campaign(game_app.store)
    exp = away(game_app.store, clock.now - 12 * 3600)
    GAME.tick(held(game_app))
    lines = [i["text"] for i in outbox(db)]
    assert any(exp.id in line and "timed out" in line for line in lines)


def test_tick_replays_unanswered_dnd_commands_after_batch_failure(
    game_app, feed, clock, db, monkeypatch
):
    start(game_app, clock)
    feed.line(PK, ALICE, "!dnd map", ago=10)
    feed.line(PK, ALICE, "!dnd journal", ago=5)
    sess = held(game_app)
    heard = GAME.claim(sess, observe(sess, sess.recent))

    real_run = GAME._run_command
    calls = {"n": 0}

    def boom_first(s, h, body, step):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient")
        return real_run(s, h, body, step)

    monkeypatch.setattr(GAME, "_run_command", boom_first)
    try:
        GAME.turn(sess, heard)
    except RuntimeError:
        pass
    assert outbox(db) == []

    monkeypatch.setattr(GAME, "_run_command", real_run)
    GAME.tick(sess)
    lines = [i["text"] for i in outbox(db)]
    assert any("journal" in line for line in lines)
