import contextlib
from dataclasses import replace

import pytest
from botocore.exceptions import ClientError
from margrave import characters, expedition, roster
from margrave.characters import Character, build

from camosur.brain import llm
from camosur.brain.activities import activities
from camosur.brain.chat import CHAT
from camosur.brain.lines import sk_of
from camosur.brain.outbox import COMMAND_STEP, outbox_epoch
from camosur.brain.store import LockBusy
from camosur.brain.testing import ALICE, FRIDAY_8PM, PK, deliver, outbox
from camosur.brain.turn.people import observe
from camosur.brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session
from camosur.brain.west_marches import gm, guide, paused_lines
from camosur.brain.west_marches.activity import WEST_MARCHES
from camosur.brain.west_marches.commands import TEXT
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import (
    CAMPAIGN,
    ScriptedBedrock,
    away,
    open_campaign,
    propose_in,
    put,
    says,
)
from camosur.brain.west_marches.tests.test_turn import (
    BOB,
    CAROL,
    sent,
    start,
    turn,
)

pytestmark = pytest.mark.usefixtures("west_marches_app")


@pytest.fixture
def clock(clock):
    clock.now = FRIDAY_8PM.timestamp()
    return clock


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
    chat_idx = activities().index(CHAT)
    assert activities().index(WEST_MARCHES) < chat_idx


def texts(db):
    return [i["text"] for i in outbox(db)]


def test_dnd_help_replies_in_the_channel_to_anyone(west_marches_app, feed, db, clock):
    open_campaign(west_marches_app.store)
    deliver(west_marches_app, feed.line(PK, ALICE, "!dnd help"))
    deliver(west_marches_app, feed.line(PK, CAROL, "!dnd help character"))
    queued = outbox(db)
    assert queued
    assert all(i["kind"] == "say" and i["target"] == "#lobby" for i in queued)
    assert any("!dnd help <noun>" in i["text"] for i in queued)
    assert any("!dnd character new" in i["text"] for i in queued)


def test_bare_dnd_and_dnd_status_reply_in_the_channel(
    west_marches_app, feed, db, clock
):
    open_campaign(west_marches_app.store)
    deliver(west_marches_app, feed.line(PK, ALICE, "!dnd"))
    first = outbox(db)
    registered = [i["text"] for i in first]
    deliver(west_marches_app, feed.line(PK, CAROL, "!dnd status"))
    known = {i["sk"] for i in first}
    guest = [i["text"] for i in outbox(db) if i["sk"] not in known]
    assert registered[0] == "Campaign west: town Oakby, 0 hexes explored."
    assert registered[1] == "You have no character yet."
    assert registered[2].startswith("Next: !dnd character new")
    assert guest == [
        "Campaign west: town Oakby, 0 hexes explored.",
        "Next: ask the owner to register your IRC hostmask (person add / mask add)",
    ]
    assert all(i["kind"] == "say" and i["target"] == "#lobby" for i in outbox(db))


@pytest.mark.parametrize(
    "text, word",
    [
        ("!dnd create JohnDoe Fighter Lightfoot Halfling", "create"),
        ("!dnd start", "start"),
        ("!dnd join 1", "join"),
        ("!dnd Create", "Create"),
        ("!dnd " + "x" * 50, "x" * 30),
        ("!dnd \x02bold\x02 text", None),
        ("!dnd caf\u00e9 now", None),
        ("!dnd \x02 hi", None),
    ],
)
def test_an_unrecognised_line_with_no_expedition_names_the_word_and_the_next_step(
    west_marches_app, feed, db, clock, text, word
):
    open_campaign(west_marches_app.store)
    deliver(west_marches_app, feed.line(PK, ALICE, text))
    said = f'"{word}" is' if word else "that is"
    assert texts(db) == [
        f"alice: {said} not a command, and no expedition is running",
        guide.next_step(west_marches_app.store, "west", "alice"),
    ]
    assert "!dnd character new" in texts(db)[1]


def test_an_unrecognised_line_from_an_unknown_hostmask_asks_for_registration(
    west_marches_app, feed, db, clock
):
    open_campaign(west_marches_app.store)
    deliver(west_marches_app, feed.line(PK, CAROL, "!dnd start"))
    assert texts(db) == [
        'carol: "start" is not a command, and no expedition is running',
        guide.next_step(west_marches_app.store, "west", None),
    ]


def test_a_sender_outside_the_party_gets_the_refusal_and_the_next_step(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    db.put("MASK", "dave#1", {"handle": "dave", "mask": "*!*dave@192.0.2.1"})
    deliver(west_marches_app, feed.line(PK, "dave!~dave@192.0.2.1", "!dnd I sneak in"))
    assert texts(db) == [
        f"dave: you are not in expedition {exp.id}",
        guide.next_step(west_marches_app.store, "west", "dave"),
    ]


def test_each_outsider_in_one_batch_gets_their_own_refusal_and_next_step(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    db.put("MASK", "dave#1", {"handle": "dave", "mask": "*!*dave@192.0.2.1"})
    store = west_marches_app.store
    dave = "dave!~dave@192.0.2.1"
    deliver(
        west_marches_app,
        feed.line(PK, CAROL, "!dnd I sneak in", ago=5),
        feed.line(PK, dave, "!dnd I peek", ago=4),
        feed.line(PK, CAROL, "!dnd me too", ago=3),
        feed.line(PK, dave, "!dnd and me", ago=2),
    )
    assert texts(db) == [
        f"carol: you are not in expedition {exp.id}",
        guide.next_step(store, "west", None),
        f"dave: you are not in expedition {exp.id}",
        guide.next_step(store, "west", "dave"),
    ]


def test_two_outsiders_with_no_expedition_each_get_their_own_lines(
    west_marches_app, feed, db, clock
):
    open_campaign(west_marches_app.store)
    db.put("MASK", "dave#1", {"handle": "dave", "mask": "*!*dave@192.0.2.1"})
    store = west_marches_app.store
    deliver(
        west_marches_app,
        feed.line(PK, CAROL, "!dnd hello", ago=5),
        feed.line(PK, "dave!~dave@192.0.2.1", "!dnd hi", ago=4),
    )
    assert texts(db) == [
        'carol: "hello" is not a command, and no expedition is running',
        guide.next_step(store, "west", None),
        'dave: "hi" is not a command, and no expedition is running',
        guide.next_step(store, "west", "dave"),
    ]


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
    assert [i["text"] for i in outbox(db)][0] == "The door creaks open."
    assert west_marches_app.store.pk_state(PK)["answered"] == last["sk"]
    west_marches_app.store.release_lock(PK, "test")
    WEST_MARCHES.tick(held(west_marches_app))
    assert len(outbox(db)) == 2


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
    assert [i["text"] for i in outbox(db)].count(
        paused_lines(west_marches_app.persona)[0]
    ) == 1
    assert west_marches_app.store.pk_state(PK)["answered"] > last["sk"]


def stored(app, exp):
    return campaign_store(app.store).expedition(CAMPAIGN, exp.id)


def test_a_turn_the_budget_stops_leaves_the_expedition_paused(
    west_marches_app, here, feed, clock, db
):
    exp = start(west_marches_app, clock)
    west_marches_app.store.update_budget_state({"hard_until": "2026-12-01"})
    llm.use(ScriptedBedrock())
    feed.line(PK, ALICE, "!dnd I open the door")
    WEST_MARCHES.tick(held(west_marches_app))
    assert paused_lines(west_marches_app.persona)[0] in sent(db)
    assert stored(west_marches_app, exp).paused


def test_an_expedition_never_times_out_while_or_after_the_budget_closed_the_table_until_its_next_turn(
    west_marches_app, here, feed, clock, db
):
    exp = start(west_marches_app, clock)
    west_marches_app.store.update_budget_state({"hard_until": "2026-11-21"})
    WEST_MARCHES.tick(held(west_marches_app))
    assert stored(west_marches_app, exp).paused
    west_marches_app.store.release_lock(PK, "test")

    clock.now += 99 * HOUR
    WEST_MARCHES.tick(held(west_marches_app))
    waiting = stored(west_marches_app, exp)
    assert (waiting.status, waiting.paused) == (expedition.ACTIVE, True)
    assert not any("without a turn" in text for text in sent(db))
    west_marches_app.store.release_lock(PK, "test")

    turn(
        west_marches_app,
        feed,
        ScriptedBedrock(says("You rest a while.")),
        (ALICE, "!dnd short rest"),
    )
    west_marches_app.store.release_lock(PK, "test")
    resumed = stored(west_marches_app, exp)
    assert (resumed.paused, resumed.last_turn) == (False, clock.now)

    clock.now += 3 * HOUR
    WEST_MARCHES.tick(held(west_marches_app))
    assert stored(west_marches_app, exp).status == expedition.DONE
    assert any("without a turn" in text for text in sent(db))


def test_a_tick_with_the_budget_open_does_not_pause_an_expedition(
    west_marches_app, here, clock
):
    exp = start(west_marches_app, clock)
    WEST_MARCHES.tick(held(west_marches_app))
    assert not stored(west_marches_app, exp).paused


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


def test_a_dying_solo_pc_at_timeout_is_ready_for_a_new_expedition(app, here, clock):
    open_campaign(app.store)
    away(app.store, clock.now - 3 * HOUR, party=("ada",))
    gs = campaign_store(app.store)
    dying = replace(
        Character.from_item(gs.pc("west", "ada")), hp=0, status=characters.DYING
    )
    gs.put_pc("west", "ada", dying.item())
    WEST_MARCHES.tick(session(app))
    back = Character.from_item(gs.pc("west", "ada"))
    assert back.expedition is None
    again = propose_in(gs, "ada", goal="again")
    started = roster.start(gs, "west", again, now=clock.now, policy=TEXT)
    assert started is not None and started.status == expedition.ACTIVE


def test_the_tick_uses_the_campaign_pace(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 5 * HOUR)
    gs = campaign_store(app.store)
    gs.set_pace("west", int(48 * HOUR))
    WEST_MARCHES.tick(session(app))
    assert gs.expedition("west", exp.id).status == expedition.ACTIVE
    gs.set_pace("west", int(HOUR))
    WEST_MARCHES.tick(session(app))
    assert gs.expedition("west", exp.id).status == expedition.DONE


def test_an_idle_expedition_does_not_hold_chat(app, here, clock):
    open_campaign(app.store)
    away(app.store, clock.now - HOUR)
    assert not WEST_MARCHES.holds(session(app))


def test_a_recent_party_turn_holds_chat(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - HOUR)
    gs = campaign_store(app.store)
    put(gs, "west", replace(exp, last_turn=clock.now - 60))
    assert WEST_MARCHES.holds(session(app))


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
    assert WEST_MARCHES.forget(app.store, "ada") == ["deleted character ada in west"]
    gs = campaign_store(app.store)
    assert gs.pc_campaigns("ada") == []
    assert gs.pc("west", "bob") != {}


def test_forget_brings_home_a_party_the_handle_was_alone_in(app, here, clock):
    open_campaign(app.store)
    exp = away(app.store, clock.now - 600, party=("ada",))
    assert WEST_MARCHES.forget(app.store, "ada") == [
        "ended expedition 0001 in west: nobody else was in it",
        "deleted character ada in west",
    ]
    gs = campaign_store(app.store)
    done = gs.expedition("west", exp.id)
    assert done.status == expedition.DONE
    assert done.party == ()
    (entry,) = gs.journal("west", 10)
    assert entry["author"] == "GM"


def test_forget_ends_and_reports_a_proposal_the_handle_was_alone_in(app, here):
    open_campaign(app.store)
    gs = campaign_store(app.store)
    gs.create_pc("west", "ada", build("Ada", "Human", "Fighter").item())
    propose_in(gs, "ada")
    assert WEST_MARCHES.forget(app.store, "ada") == [
        "ended expedition 0001 in west: nobody else was in it",
        "deleted character Ada in west",
    ]
    assert gs.expedition("west", "0001").status == expedition.DONE


def test_forget_has_nothing_to_report_for_a_stranger(app, here):
    open_campaign(app.store)
    assert WEST_MARCHES.forget(app.store, "nobody") == []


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
    assert [i["text"] for i in outbox(db)][0] == "The door opens."

    feed.line(PK, ALICE, "!dnd I look inside", ago=-1)
    clock.now += 5
    WEST_MARCHES.tick(held(west_marches_app))
    stories = [i["text"] for i in outbox(db) if not i["text"].startswith("Next: ")]
    assert stories == ["The door opens.", "You see a dusty hall."]


def test_west_marches_narration_does_not_mark_chat_session_opened_or_caught_up(
    west_marches_app, here, feed, clock
):
    from camosur.brain.chat.marks import CAUGHT_UP, OPENED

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
    assert any(
        line.startswith(f"Expedition {exp.id} went 3h without a turn") for line in lines
    )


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


def test_the_opening_scene_follows_the_start_lines_at_command_spacing(
    west_marches_app, feed, db, clock
):
    open_campaign(west_marches_app.store)
    deliver(
        west_marches_app,
        feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human"),
    )
    deliver(
        west_marches_app, feed.line(PK, ALICE, "!dnd expedition propose Scout the mill")
    )
    known = {i["sk"] for i in outbox(db)}
    llm.use(ScriptedBedrock(says("The mist curls off the gate.")))
    deliver(west_marches_app, feed.line(PK, ALICE, "!dnd expedition start"))
    new = [i for i in outbox(db) if i["sk"] not in known]
    assert [i["text"] for i in new][-2] == "The mist curls off the gate."
    assert [i["text"] for i in new][-1].startswith("Next: ")
    assert len(new) == 4
    now = west_marches_app.store.clock()
    offsets = [outbox_epoch(i["sk"]) - now for i in new]
    steps = [(b - a) for a, b in zip(offsets, offsets[1:], strict=False)]
    assert steps == pytest.approx([COMMAND_STEP] * 3, abs=1e-3)
    assert offsets[0] < 1


def test_the_opening_scene_may_run_three_lines_and_no_more(west_marches_app, feed, db):
    open_campaign(west_marches_app.store)
    deliver(
        west_marches_app,
        feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human"),
    )
    deliver(
        west_marches_app, feed.line(PK, ALICE, "!dnd expedition propose Scout the mill")
    )
    known = {i["sk"] for i in outbox(db)}
    llm.use(
        ScriptedBedrock(
            says("The mill creaks.\nA crow watches.\nSmoke rises.\nToo many.")
        )
    )
    deliver(west_marches_app, feed.line(PK, ALICE, "!dnd expedition start"))
    new = [i["text"] for i in outbox(db) if i["sk"] not in known]
    assert new[-4:-1] == ["The mill creaks.", "A crow watches.", "Smoke rises."]
    assert new[-1].startswith("Next: ")


def test_a_busy_model_skips_the_opening_scene_and_keeps_the_start_lines(
    west_marches_app, feed, db
):
    open_campaign(west_marches_app.store)
    deliver(
        west_marches_app,
        feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human"),
    )
    deliver(
        west_marches_app, feed.line(PK, ALICE, "!dnd expedition propose Scout the mill")
    )
    known = {i["sk"] for i in outbox(db)}
    busy = ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": "x"}}, "Converse"
    )
    llm.use(ScriptedBedrock(busy))
    line = feed.line(PK, ALICE, "!dnd expedition start")
    deliver(west_marches_app, line)
    new = [i["text"] for i in outbox(db) if i["sk"] not in known]
    assert new[0].startswith("Expedition 0001 sets out")
    assert new[-1].startswith("Next: ")
    assert west_marches_app.store.pk_state(PK)["answered"] == sk_of(line)


def test_an_expedition_started_with_the_budget_spent_still_posts_next(
    west_marches_app, feed, db
):
    open_campaign(west_marches_app.store)
    deliver(
        west_marches_app,
        feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human"),
    )
    deliver(
        west_marches_app, feed.line(PK, ALICE, "!dnd expedition propose Scout the mill")
    )
    known = {i["sk"] for i in outbox(db)}
    west_marches_app.store.update_budget_state({"hard_until": "2026-12-01"})
    llm.use(ScriptedBedrock())
    deliver(west_marches_app, feed.line(PK, ALICE, "!dnd expedition start"))
    new = [i["text"] for i in outbox(db) if i["sk"] not in known]
    assert new[0].startswith("Expedition 0001 sets out")
    assert any(line.startswith("Next: ") for line in new)


def test_a_lock_lost_during_the_opening_scene_does_not_replay_the_start(
    west_marches_app, feed, db, monkeypatch
):
    open_campaign(west_marches_app.store)
    deliver(
        west_marches_app,
        feed.line(PK, ALICE, "!dnd character new Aldric Fighter Human"),
    )
    deliver(
        west_marches_app, feed.line(PK, ALICE, "!dnd expedition propose Scout the mill")
    )

    def lost(*args):
        raise LockBusy

    monkeypatch.setattr(gm, "open_scene", lost)
    line = feed.line(PK, ALICE, "!dnd expedition start")
    with contextlib.suppress(LockBusy):
        deliver(west_marches_app, line)
    assert west_marches_app.store.pk_state(PK)["answered"] == sk_of(line)


def test_the_timeout_notice_is_queued_without_the_attendance_delay(
    west_marches_app, here, clock, db
):
    open_campaign(west_marches_app.store)
    away(west_marches_app.store, clock.now - 3 * HOUR)
    opened = session(west_marches_app)
    opened.notice = 120.0
    WEST_MARCHES.tick(opened)
    (item,) = outbox(db)
    assert item["text"].startswith("Expedition 0001 went 3h without a turn")
    assert item["text"].endswith("; !dnd status shows how it went.")
    assert outbox_epoch(item["sk"]) - opened.now == pytest.approx(0, abs=1e-3)


@pytest.mark.parametrize(
    ("line", "pipeline"),
    [
        ("!dnd go e", True),
        ("!dnd flee", True),
        ("!dnd explore", True),
        ("!dnd attack goblin-9", True),
        ("!dnd short rest", True),
        ("!dnd rest", True),
        ("!dnd death save", True),
        ("!dnd status", False),
        ("!dnd expedition list", False),
        ("!dnd help", False),
    ],
)
def test_a_play_line_from_the_party_routes_by_registry_section(
    west_marches_app, feed, clock, monkeypatch, line, pipeline
):
    start(west_marches_app, clock)
    seen = []
    monkeypatch.setattr(
        gm, "turn", lambda session, heard, step=0: seen.extend(heard) or step
    )

    deliver(west_marches_app, feed.line(PK, ALICE, line))

    assert bool(seen) is pipeline
