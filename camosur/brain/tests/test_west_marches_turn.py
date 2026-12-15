# ruff: noqa: F401, F811
import logging
from dataclasses import replace
from random import Random

import pytest
from botocore.exceptions import ClientError

from camosur.brain import llm
from camosur.brain.config import Route
from camosur.brain.outbox import COMMAND_STEP, outbox_epoch
from camosur.brain.store import LOCK_SECONDS, LockBusy
from camosur.brain.testing import ALICE, BOB, PK, Feed, logged, outbox
from camosur.brain.tests.test_handler import app, clock, feed, here
from camosur.brain.tests.west_marches_support import (
    CAMPAIGN,
    ScriptedBedrock,
    ScriptedRng,
    away,
    calls,
    hire,
    open_campaign,
    says,
)
from camosur.brain.turn.people import observe
from camosur.brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session
from camosur.brain.west_marches import (
    ACTIVITY,
    camp_lines,
    campaigns,
    expedition,
    gm,
    guide,
    hexmap,
    sites,
    tools,
    town,
)
from camosur.brain.west_marches.activity import WEST_MARCHES
from camosur.brain.west_marches.characters import Character
from camosur.brain.west_marches.store import campaign_store
from camosur.shared.keys import iso

CAROL = "carol!~carol@192.0.2.9"
PARTY = ("alice", "bob")


@pytest.fixture(autouse=True)
def west_marches_app(app, db, monkeypatch):
    monkeypatch.setattr(llm, "_model", None)
    route = Route("model.a", True, 400, 1.0, 4.0)
    app.config = app.config.__class__(
        **{
            **app.config.__dict__,
            "routes": {**app.config.routes, "west_marches": route},
        }
    )
    db.put("MASK", "bob#1", {"handle": "bob", "mask": "*!*bob@198.51.100.7"})
    return app


def start(app, clock):
    open_campaign(app.store)
    return away(app.store, clock.now - 600, party=PARTY, xp=300)


def sent(db):
    return [i["text"] for i in outbox(db)]


def told(db):
    """The queued lines without the closing `Next:` line."""
    lines = sent(db)
    return lines[:-1] if lines and lines[-1].startswith("Next: ") else lines


def turn(app, feed, bedrock, *lines):
    llm.use(bedrock)
    for source, text in lines:
        feed.line(PK, source, text, ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    app.store.acquire_lock(PK, "test")
    session.holder = "test"
    heard = [h for h in observe(session, session.recent) if h.who.handle in PARTY]
    gm.turn(session, heard)
    return session


def test_a_turn_runs_tools_saves_them_and_queues_the_guarded_narration(
    west_marches_app, feed, db, clock, caplog
):
    caplog.set_level(logging.INFO, logger="brain")
    exp = start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("check", {"pc": "alice", "test": "Stealth", "dc": 10})),
        says("You slip past the sleeping guard."),
    )

    session = turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))

    ledger, story = told(db)
    assert ledger.startswith("Result: alice Stealth: d20 ")
    assert story == "You slip past the sleeping guard."
    assert {i["target"] for i in outbox(db)} == {"#lobby"}
    (log,) = campaign_store(west_marches_app.store).expedition(CAMPAIGN, exp.id).log
    assert log.startswith("alice Stealth: d20 ")
    assert len(bedrock.guard_requests) == 1
    assert "Result:" not in str(bedrock.guard_requests)
    assert "west_marches turn rounds=2 tools=1 lines=2 result=ok" in logged(caplog)
    assert west_marches_app.store.pk_state(PK)["answered"] == session.recent[-1]["sk"]


def test_only_the_speakers_may_act(west_marches_app, feed, db, clock):
    exp = start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("check", {"pc": "bob", "test": "Stealth", "dc": 10})), says("Hm.")
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "bob sneaks past the guard"))

    assert campaign_store(west_marches_app.store).expedition(CAMPAIGN, exp.id).log == ()
    refusal = bedrock.requests[1]["messages"][2]["content"][0]["toolResult"]
    assert refusal["status"] == "error"


def test_a_number_the_tools_did_not_give_is_not_sent(west_marches_app, feed, db, clock):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("A blow for 99 damage.\nThe guard stirs."))

    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    assert told(db) == ["The guard stirs."]


def test_a_drop_from_the_guard_retries_then_falls_back_to_summary(
    west_marches_app, feed, db, clock, caplog
):
    caplog.set_level(logging.INFO, logger="brain")
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        says("Roll well."), says("Still bad."), guard="DROP: bad joke"
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    lines = told(db)
    assert len(lines) == 1
    assert "state unchanged" in lines[0]
    assert len(bedrock.requests) == 2
    assert "bad joke" in str(bedrock.requests[1]["messages"][-1])
    assert "result=fallback" in logged(caplog)


def test_at_most_two_story_lines_go_out(west_marches_app, feed, db, clock):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        says("\n".join(["one", "two", "three", "four", "five", "six"]))
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    assert told(db) == ["one", "two"]


def test_no_budget_makes_no_call_and_changes_nothing(
    west_marches_app, feed, db, clock, caplog
):
    caplog.set_level(logging.INFO, logger="brain")
    exp = start(west_marches_app, clock)
    west_marches_app.store.update_budget_state({"hard_until": "2026-12-01"})
    bedrock = ScriptedBedrock()

    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    assert bedrock.requests == []
    assert sorted(sent(db)) == sorted([camp_lines(west_marches_app.persona)[0], NEXT])
    assert campaign_store(west_marches_app.store).expedition(CAMPAIGN, exp.id).log == ()
    assert "result=budget" in logged(caplog)
    assert west_marches_app.store.pk_state(PK)["answered"] != ""


def test_a_persona_without_camp_lines_closes_the_table_with_its_signoff(
    west_marches_app, feed, db, clock
):
    west_marches_app.persona = replace(west_marches_app.persona, activities={})
    start(west_marches_app, clock)
    west_marches_app.store.update_budget_state({"hard_until": "2026-12-01"})
    turn(west_marches_app, feed, ScriptedBedrock(), (ALICE, "I open the door"))
    assert set(west_marches_app.persona.signoff) & set(sent(db))


def test_the_camp_line_goes_out_once_a_day(west_marches_app, feed, db, clock):
    start(west_marches_app, clock)
    west_marches_app.store.update_budget_state({"hard_until": "2026-12-01"})
    turn(west_marches_app, feed, ScriptedBedrock(), (ALICE, "I open the door"))
    west_marches_app.store.release_lock(PK, "test")
    turn(west_marches_app, feed, ScriptedBedrock(), (BOB, "I look around"))
    assert sent(db).count(camp_lines(west_marches_app.persona)[0]) == 1


def test_ending_the_expedition_brings_the_party_home_with_a_journal_entry(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    bedrock = ScriptedBedrock(calls(("end_expedition", {})), says("Back to town."))

    turn(west_marches_app, feed, bedrock, (ALICE, "we head home"))

    done = campaign_store(west_marches_app.store).expedition(CAMPAIGN, exp.id)
    assert done.status == expedition.DONE
    assert (
        Character.from_item(
            campaign_store(west_marches_app.store).pc(CAMPAIGN, "bob")
        ).expedition
        is None
    )
    assert (
        Character.from_item(
            campaign_store(west_marches_app.store).pc(CAMPAIGN, "bob")
        ).xp
        == 150
    )
    (entry,) = campaign_store(west_marches_app.store).journal(CAMPAIGN, 5)
    assert entry["expedition"] == exp.id
    assert sent(db) == [
        "Result: the expedition ends; the party heads home",
        "Back to town.",
        "Expedition 0001: find the tower. 2 in the party, 1 log entries, 300 xp.",
    ]


def test_the_gm_never_sees_life_notes_but_the_guard_does(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    db.put(
        "PERSON#alice",
        "NOTES",
        {
            "life": [{"text": "took up pottery", "channel": "efnet##lobby"}],
            "style": [],
        },
    )
    bedrock = ScriptedBedrock(says("The door creaks open."))

    turn(west_marches_app, feed, bedrock, (ALICE, "!dnd I open the door"))

    (request,) = bedrock.requests
    sent = str(request["system"]) + str(request["messages"])
    assert "took up pottery" not in sent
    assert "took up pottery" in str(bedrock.guard_requests[0]["messages"])


def test_the_prompt_holds_only_the_expeditions_own_talk(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("Noted."))

    turn(
        west_marches_app,
        feed,
        bedrock,
        (CAROL, "anyone seen my keys"),
        (BOB, "!dnd careful in there"),
        (ALICE, "!dnd I open the door"),
    )

    prompt = bedrock.requests[0]["messages"][0]["content"][0]["text"]
    assert "careful in there" in prompt and "anyone seen my keys" not in prompt


def test_a_channel_with_no_active_expedition_is_left_alone(
    west_marches_app, feed, db, clock, caplog
):
    caplog.set_level(logging.INFO, logger="brain")
    open_campaign(west_marches_app.store)
    bedrock = ScriptedBedrock()

    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    assert bedrock.requests == [] and outbox(db) == []
    assert "west_marches turn result=idle" in logged(caplog)


def throttled():
    return ClientError(
        {"Error": {"Code": "ThrottlingException", "Message": "x"}}, "Converse"
    )


def test_a_busy_model_gets_a_reply_and_the_line_is_not_replayed(
    west_marches_app, feed, db, clock, caplog
):
    caplog.set_level(logging.INFO, logger="brain")
    exp = start(west_marches_app, clock)

    session = turn(
        west_marches_app,
        feed,
        ScriptedBedrock(throttled()),
        (ALICE, "I open the door"),
    )

    assert told(db) == [gm.BUSY_LINE]
    assert campaign_store(west_marches_app.store).expedition(CAMPAIGN, exp.id).log == ()
    assert west_marches_app.store.pk_state(PK)["answered"] == session.recent[-1]["sk"]
    assert "west_marches turn result=busy" in logged(caplog)


def test_a_busy_model_midway_changes_nothing_and_says_so(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("check", {"pc": "alice", "test": "Stealth", "dc": 10})), throttled()
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))

    assert told(db) == [gm.BUSY_LINE]
    assert campaign_store(west_marches_app.store).expedition(CAMPAIGN, exp.id).log == ()


def test_a_busy_model_at_the_redraft_keeps_the_ledger(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("check", {"pc": "alice", "test": "Stealth", "dc": 10})),
        says("Alice slips by with 99 grace."),
        throttled(),
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))

    assert [t for t in told(db) if t.startswith("Result: ")]
    assert gm.BUSY_LINE not in told(db)


def test_a_stop_after_the_tools_ran_still_marks_the_lines_answered(
    west_marches_app, feed, db, clock, monkeypatch, caplog
):
    caplog.set_level(logging.INFO, logger="brain")
    exp = start(west_marches_app, clock)
    llm.use(
        ScriptedBedrock(calls(("check", {"pc": "alice", "test": "Stealth", "dc": 10})))
    )
    route = Route("model.a", True, 400, 1.0, 4.0)
    answers = iter([llm.converse(route, "s", [], 0.8, gm.tools.SPECS), None])
    monkeypatch.setattr(gm, "_ask", lambda session, specs: lambda s, m: next(answers))

    session = turn(
        west_marches_app, feed, ScriptedBedrock(), (ALICE, "I sneak past the guard")
    )

    assert (
        len(campaign_store(west_marches_app.store).expedition(CAMPAIGN, exp.id).log)
        == 1
    )
    assert west_marches_app.store.pk_state(PK)["answered"] == session.recent[-1]["sk"]
    assert sorted(t.split()[0] for t in sent(db)) == sorted(
        ["Result:", "Next:", camp_lines(west_marches_app.persona)[0].split()[0]]
    )
    assert "result=budget" in logged(caplog)


def test_a_turn_that_lost_its_lock_saves_and_sends_nothing(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("check", {"pc": "alice", "test": "Stealth", "dc": 10})),
        says("You slip past."),
    )
    taken = {"n": 0}
    store = west_marches_app.store
    renew = store.renew_lock

    def stolen(pk, holder):
        taken["n"] += 1
        if taken["n"] == 2:
            clock.now += LOCK_SECONDS + 1
            store.acquire_lock(pk, "other")
        return renew(pk, holder)

    store.renew_lock = stolen

    with pytest.raises(LockBusy):
        turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))

    assert campaign_store(west_marches_app.store).expedition(CAMPAIGN, exp.id).log == ()
    assert outbox(db) == []


def test_model_written_text_stays_out_of_the_ledger_but_reaches_the_redraft(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("roll", {"dice": "1d4", "reason": "ZZMARKER"})),
        says("Roll well."),
        says("It lands."),
        guard="DROP: bad",
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    (ledger,) = told(db)
    assert ledger.startswith("Result: roll 1d4: ") and "ZZMARKER" not in ledger
    assert "ZZMARKER" in str(bedrock.requests[-1]["messages"])


def alice_hp(app):
    return Character.from_item(campaign_store(app.store).pc(CAMPAIGN, "alice")).hp


def test_a_lock_lost_during_the_story_keeps_the_ledger_and_never_replays_the_tools(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    hurt = ("damage", {"pc": "alice", "dice": "1d4"})
    bedrock = ScriptedBedrock(
        calls(hurt), says("A bolt strikes you."), guard="DROP: bad"
    )
    store = west_marches_app.store
    renew = store.renew_lock
    renewals = {"n": 0}

    def stolen(pk, holder):
        renewals["n"] += 1
        if renewals["n"] == 3:
            clock.now += LOCK_SECONDS + 1
            store.acquire_lock(pk, "other")
        return renew(pk, holder)

    store.renew_lock = stolen
    full = alice_hp(west_marches_app)

    with pytest.raises(LockBusy):
        turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    store.renew_lock = renew
    store.release_lock(PK, "other")
    after_turn = alice_hp(west_marches_app)
    assert after_turn < full
    assert told(db)[0].startswith("Result: alice takes ")
    assert len(outbox(db)) == 1
    assert store.pk_state(PK)["answered"] != ""

    again = ScriptedBedrock(calls(hurt), says("Again."))
    llm.use(again)
    later = open_session(west_marches_app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    store.acquire_lock(PK, "test")
    later.holder = "test"
    WEST_MARCHES.tick(later)
    assert again.requests == []
    assert alice_hp(west_marches_app) == after_turn


def test_every_line_of_a_turn_is_queued_at_command_spacing(
    west_marches_app, feed, db, clock
):
    west_marches_app.config = replace(
        west_marches_app.config,
        budget=replace(west_marches_app.config.budget, lines_per_hour=1),
    )
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(
            ("check", {"pc": "alice", "test": "Stealth", "dc": 10}),
            ("check", {"pc": "alice", "test": "Athletics", "dc": 10}),
        ),
        says("one\ntwo\nthree"),
    )
    session = turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))
    offsets = [outbox_epoch(i["sk"]) - session.now for i in outbox(db)]
    assert len(offsets) == 5
    assert offsets == pytest.approx([COMMAND_STEP * n for n in range(5)], abs=1e-3)
    assert [i["text"][:7] for i in outbox(db)][:2] == ["Result:"] * 2
    assert [i["sk"] for i in session.queued] == [i["sk"] for i in outbox(db)]


def test_west_marches_reply_unwraps_inline_nick_brackets(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("What would you like to roll for, <alice>?"))
    turn(west_marches_app, feed, bedrock, (ALICE, "Roll"))
    assert told(db) == ["What would you like to roll for, alice?"]


def test_provider_filter_redrafts_and_sends_the_ledger_alone(
    west_marches_app, feed, db, clock, caplog
):
    caplog.set_level(logging.INFO, logger="brain")
    start(west_marches_app, clock)

    class FilteredModel:
        def __init__(self):
            self.calls = 0

        def complete(
            self, route, system, messages, temperature=llm.TEMPERATURE, tools=None
        ):
            self.calls += 1
            if self.calls == 1:
                return llm.Reply(
                    "",
                    10,
                    5,
                    "end_turn",
                    (
                        llm.ToolUse(
                            "t1",
                            "check",
                            {"pc": "alice", "test": "Athletics", "dc": 10},
                        ),
                    ),
                    "",
                )
            return llm.Reply("", 10, 5, "content_filtered", (), "blocked")

    llm.use(FilteredModel())
    feed.line(PK, ALICE, "I smash the door", ago=5)
    session = open_session(west_marches_app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    west_marches_app.store.acquire_lock(PK, "test")
    session.holder = "test"
    heard = [h for h in observe(session, session.recent) if h.who.handle in PARTY]
    gm.turn(session, heard)

    (line,) = told(db)
    assert line.startswith("Result: alice Athletics: d20 ")
    assert "result=fallback" in logged(caplog)


def test_hp_change_is_in_the_ledger_line_before_the_story(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("damage", {"pc": "alice", "dice": "1d4", "damage_type": "slashing"})),
        says("The trap slices across Alice."),
    )
    turn(west_marches_app, feed, bedrock, (ALICE, "I step on the plate"))
    ledger, story = told(db)
    assert ledger.startswith("Result: alice takes ")
    assert " slashing; alice hp " in ledger and ledger.endswith("/12")
    assert story == "The trap slices across alice."


def test_talk_resolves_account_handle(west_marches_app, feed, db, clock):
    open_campaign(west_marches_app.store)
    exp = away(west_marches_app.store, clock.now - 600, party=("erin", "bob"), xp=300)
    west_marches_app.store.update_auth("efnet", {"owner_accounts": ["erin_acct"]})
    feed.event(
        PK,
        "say",
        "erin_alt!~u@other.host",
        ago=10,
        attrs={"text": "!dnd I check the lock", "account": "erin_acct"},
    )
    session = open_session(west_marches_app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    talk = gm._talk(session, exp, None)
    assert len(talk) == 1
    assert talk[0]["text"] == "I check the lock"


def fall(app, handle="alice"):
    gs = campaign_store(app.store)
    down = {"hp": 0, "status": "dying", "death_successes": 0, "death_failures": 0}
    gs.put_pc(CAMPAIGN, handle, {**gs.pc(CAMPAIGN, handle), **down})


def test_a_dying_speakers_free_text_gets_one_code_rolled_death_save(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    fall(west_marches_app)
    bedrock = ScriptedBedrock(
        calls(("death_save", {"pc": "alice"})), says("Alice clings to life.")
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I try to stand up"))

    gs = campaign_store(west_marches_app.store)
    (log,) = gs.expedition(CAMPAIGN, exp.id).log
    assert "death save" in log
    assert "death_save" not in tool_names(bedrock.requests[0])
    refusal = bedrock.requests[1]["messages"][2]["content"][0]["toolResult"]
    assert refusal["status"] == "error"
    ledger, story = told(db)
    assert ledger.startswith("Result: alice death save ")
    assert story == "alice clings to life."


def test_west_marches_narration_restores_canonical_nick_case(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("BOB, watch the door."))
    turn(west_marches_app, feed, bedrock, (BOB, "I listen at the door"))

    lines = told(db)
    assert lines == ["bob, watch the door."]


def test_the_redraft_sees_every_successful_result_and_keeps_the_system_prompt(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(
            ("check", {"pc": "alice", "test": "Stealth", "dc": 10}),
            ("check", {"pc": "bob", "test": "Stealth", "dc": 10}),
            ("check", {"pc": "alice", "test": "Nonsense", "dc": 10}),
        ),
        says("Roll well."),
        says("Better."),
        guard="DROP: bad joke",
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))

    first, _, redraft = bedrock.requests
    results = bedrock.requests[1]["messages"][2]["content"]
    ok_lines = [
        r["toolResult"]["content"][0]["text"]
        for r in results
        if r["toolResult"]["status"] != "error"
    ]
    assert len(ok_lines) == 1
    assert redraft["system"] == first["system"]
    assert "toolConfig" not in redraft
    first_user, prior, note = redraft["messages"]
    assert first_user["role"] == "user"
    (block,) = first_user["content"]
    assert block["text"].startswith(first["messages"][0]["content"][0]["text"])
    assert "Results this turn:" in block["text"]
    assert all(line in block["text"] for line in ok_lines)
    assert all(set(b) == {"text"} for m in redraft["messages"] for b in m["content"])
    assert "bad joke" in note["content"][0]["text"]


def test_a_redraft_after_a_turn_with_no_results_adds_nothing(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("Roll well."), says("Better."), guard="DROP: bad")

    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    first, redraft = bedrock.requests
    assert redraft["messages"][0] == first["messages"][0]
    assert "Results this turn" not in str(redraft)


CHECK = ("check", {"pc": "alice", "test": "Stealth", "dc": 10})
LEDGER = "Result: alice Stealth: d20 "


def test_the_ledger_is_sent_in_call_order_before_the_story(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(
            CHECK,
            ("check", {"pc": "alice", "test": "Nonsense", "dc": 10}),
            ("check", {"pc": "bob", "test": "dex save", "dc": 10}),
        ),
        says("The guard sleeps on."),
    )
    turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))
    first, second, story = told(db)
    assert first.startswith(LEDGER)
    assert second.startswith("Result: bob dex save: d20 ")
    assert story == "The guard sleeps on."


def test_a_guard_drop_then_a_redraft_sends_the_ledger_once_then_the_redraft(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(calls(CHECK), says("Roll well."), says("You slip by."))
    answers = iter(["DROP: no", "KEEP"])
    original = bedrock.converse

    def converse(**request):
        if request["modelId"] == "model.g":
            bedrock.guard = next(answers)
        return original(**request)

    bedrock.converse = converse
    turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))
    ledger, story = told(db)
    assert ledger.startswith(LEDGER) and story == "You slip by."


def test_an_empty_reply_sends_the_ledger(west_marches_app, feed, db, clock):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(calls(CHECK), says(""), says(""))
    turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))
    (ledger,) = told(db)
    assert ledger.startswith(LEDGER)


def test_a_narration_that_stays_empty_after_the_redraft_sends_only_the_ledger(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(CHECK), says("Roll well."), says("Still bad."), guard="DROP: bad"
    )
    turn(west_marches_app, feed, bedrock, (ALICE, "I sneak past the guard"))
    (ledger,) = told(db)
    assert ledger.startswith(LEDGER)


def test_a_turn_with_no_ledger_and_no_story_says_the_state_is_unchanged(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says(""), says(""))
    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))
    (line,) = told(db)
    assert "state unchanged" in line


def test_a_failed_call_is_not_in_the_ledger(west_marches_app, feed, db, clock):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("check", {"pc": "alice", "test": "Nonsense", "dc": 10})),
        says("Nothing happens."),
    )
    turn(west_marches_app, feed, bedrock, (ALICE, "I try"))
    assert told(db) == ["Nothing happens."]


def test_a_move_ledger_line_says_where_the_party_went(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("Onward."))
    turn(west_marches_app, feed, bedrock, (ALICE, "we go east"))
    ledger, _ = told(db)
    assert ledger.startswith("Result: moved e to 1,0: ")


def test_a_second_attack_in_one_reply_is_refused_and_not_in_the_ledger(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    gs = campaign_store(west_marches_app.store)
    campaigns.save_expedition(
        gs,
        CAMPAIGN,
        replace(exp, foes=({"id": "ogre-1", "name": "Ogre", "hp": 59, "hp_max": 59},)),
        {},
    )
    swing = (
        "attack",
        {"pc": "alice", "weapon": "Longsword", "foe": "ogre-1"},
    )
    bedrock = ScriptedBedrock(calls(swing, swing), says("Steel rings."))
    turn(west_marches_app, feed, bedrock, (ALICE, "I hit it twice"))
    ledger, story = told(db)
    assert ledger.startswith("Result: alice Longsword vs ogre-1")
    assert story == "Steel rings."
    refusal = bedrock.requests[1]["messages"][2]["content"][1]["toolResult"]
    assert refusal["status"] == "error"
    assert "no action left" in refusal["content"][0]["text"]


NEXT = "Next: !dnd go <dir|home> | !dnd expedition end"


def _drop_then_keep(bedrock):
    answers = iter(["DROP: no", "KEEP"])
    original = bedrock.converse

    def converse(**request):
        if request["modelId"] == "model.g":
            bedrock.guard = next(answers)
        return original(**request)

    bedrock.converse = converse
    return bedrock


DELIVERY = {
    "narrated with a ledger": lambda: ScriptedBedrock(
        calls(CHECK), says("You slip by.")
    ),
    "narrated alone": lambda: ScriptedBedrock(says("The guard stirs.")),
    "redrafted": lambda: _drop_then_keep(
        ScriptedBedrock(calls(CHECK), says("Roll well."), says("You slip by."))
    ),
    "fallback after a ledger": lambda: ScriptedBedrock(
        calls(CHECK), says("Roll well."), says("Still bad."), guard="DROP: bad"
    ),
    "empty after a ledger": lambda: ScriptedBedrock(calls(CHECK), says(""), says("")),
    "unchanged": lambda: ScriptedBedrock(says(""), says("")),
}


@pytest.mark.parametrize("path", DELIVERY)
def test_every_delivery_path_ends_with_one_next_line_after_the_story(
    west_marches_app, feed, db, clock, path
):
    start(west_marches_app, clock)
    session = turn(
        west_marches_app, feed, DELIVERY[path](), (ALICE, "I sneak past the guard")
    )
    lines = sent(db)
    assert lines[-1] == NEXT
    assert not any(line.startswith("Next: ") for line in lines[:-1])
    offsets = [outbox_epoch(i["sk"]) - session.now for i in outbox(db)]
    assert offsets == pytest.approx(
        [COMMAND_STEP * n for n in range(len(lines))], abs=1e-3
    )
    assert [i["sk"] for i in session.queued] == [i["sk"] for i in outbox(db)]


def test_a_turn_that_ends_the_expedition_has_no_next_line(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(calls(("end_expedition", {})), says("Back to town."))
    turn(west_marches_app, feed, bedrock, (ALICE, "we head home"))
    assert not any(line.startswith("Next: ") for line in sent(db))


def test_the_next_line_reads_the_state_the_turn_left(west_marches_app, feed, db, clock):
    exp = start(west_marches_app, clock)
    gs = campaign_store(west_marches_app.store)
    campaigns.save_expedition(gs, CAMPAIGN, replace(exp, target=(2, -1)), {})
    bedrock = ScriptedBedrock(says("Onward."))
    turn(west_marches_app, feed, bedrock, (ALICE, "we go east"))
    assert sent(db)[-1] == "Next: !dnd go ne"


def test_the_next_line_names_the_foes_the_turn_left_standing(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(calls(("move", {"direction": "e"}), ("encounter", {})))
    bedrock.responses.append(says("Something stirs."))
    turn(west_marches_app, feed, bedrock, (ALICE, "we go east and look"))
    foes = campaign_store(west_marches_app.store).expedition(CAMPAIGN, "0001").foes
    assert foes
    assert sent(db)[-1] == "Next: " + " | ".join(f"!dnd attack {f['id']}" for f in foes)


@pytest.mark.parametrize(
    ("line", "heading", "where"),
    [
        ("!dnd go sw", "sw", "-1,2"),
        ("!dnd go southwest", "sw", "-1,2"),
        ("!dnd flee", "nw", "0,0"),
    ],
)
def test_a_travel_line_moves_the_party_before_the_gm_plays(
    west_marches_app, feed, db, clock, line, heading, where
):
    exp = start(west_marches_app, clock)
    gs = campaign_store(west_marches_app.store)
    campaigns.save_expedition(gs, CAMPAIGN, replace(exp, hex=(0, 1)), {})
    bedrock = ScriptedBedrock(says("The party sets off."))

    turn(west_marches_app, feed, bedrock, (ALICE, line))

    ledger, story = told(db)[:2]
    assert ledger.startswith(f"Result: moved {heading} to ")
    assert story == "The party sets off."
    q, r = (int(n) for n in where.split(","))
    assert gs.expedition(CAMPAIGN, exp.id).hex == (q, r)
    assert "moved" in bedrock.requests[0]["messages"][0]["content"][0]["text"]


def tool_names(request):
    return [t["toolSpec"]["name"] for t in request["toolConfig"]["tools"]]


def on_the_road(app, clock):
    exp = start(app, clock)
    gs = campaign_store(app.store)
    campaigns.save_expedition(gs, CAMPAIGN, replace(exp, hex=(0, 1)), {})
    return exp


def test_after_a_code_move_the_gm_is_told_what_happened(
    west_marches_app, feed, db, clock
):
    on_the_road(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("The party reaches the ridge."))

    turn(west_marches_app, feed, bedrock, (ALICE, "!dnd go sw"))

    (request,) = bedrock.requests
    text = request["messages"][0]["content"][0]["text"]
    assert "Done by code this turn, before you answer:" in text
    assert "- moved sw to " in text


def test_every_call_of_a_turn_with_a_code_move_lacks_move(
    west_marches_app, feed, db, clock
):
    exp = on_the_road(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("move", {"direction": "se"})), says("The party reaches the ridge.")
    )

    turn(
        west_marches_app,
        feed,
        bedrock,
        (ALICE, "!dnd go sw"),
        (BOB, "!dnd I look around"),
    )

    assert len(bedrock.requests) == 2
    for request in bedrock.requests:
        assert "move" not in tool_names(request)
        assert "check" in tool_names(request)
    gs = campaign_store(west_marches_app.store)
    assert gs.expedition(CAMPAIGN, exp.id).hex == (-1, 2)


def test_a_turn_with_no_travel_order_still_offers_move(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("The door creaks."))

    turn(west_marches_app, feed, bedrock, (ALICE, "I open the door"))

    (request,) = bedrock.requests
    assert "move" in tool_names(request)
    assert "Done by code" not in request["messages"][0]["content"][0]["text"]


def test_a_due_north_line_gets_a_code_reply_and_leaves_the_gm_unasked(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock()

    turn(west_marches_app, feed, bedrock, (ALICE, "!dnd go north"))

    assert bedrock.requests == []
    assert told(db) == ["There is no due north here: !dnd go nw or !dnd go ne"]
    assert west_marches_app.store.pk_state(PK)["answered"]


def test_a_story_that_places_the_party_elsewhere_is_redrafted(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    gs = campaign_store(west_marches_app.store)
    campaigns.save_expedition(gs, CAMPAIGN, replace(exp, hex=(0, 1)), {})
    gs.put_hex(CAMPAIGN, 0, 1, hexmap.hex_item(7, 0, 1, "2026-11-20", exp.id))
    bedrock = ScriptedBedrock(
        says("You arrive at 0,2 and the road ends."),
        says("The road ends in brambles."),
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I look around"))

    assert told(db) == ["The road ends in brambles."]
    assert "0,1" in bedrock.requests[0]["messages"][0]["content"][0]["text"]


def test_a_story_may_name_the_party_hex_the_target_and_town(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)
    gs = campaign_store(west_marches_app.store)
    campaigns.save_expedition(
        gs, CAMPAIGN, replace(exp, hex=(0, 1), target=(2, -1)), {}
    )
    gs.put_hex(CAMPAIGN, 0, 1, hexmap.hex_item(7, 0, 1, "2026-11-20", exp.id))
    bedrock = ScriptedBedrock(
        says("From 0,1 the tower at 2,-1 is far and 0,0 farther.")
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I look around"))

    assert told(db) == ["From 0,1 the tower at 2,-1 is far and 0,0 farther."]


@pytest.mark.parametrize(
    "line",
    [
        "!dnd attack the nearest goblin",
        "!dnd explore the old tower",
        "!dnd cast a wary eye about",
        "!dnd rest by the fire",
    ],
)
def test_free_text_that_opens_like_a_command_still_reaches_the_gm(
    west_marches_app, feed, db, clock, line
):
    start(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("The wind answers."))

    play_lines(west_marches_app, feed, bedrock, (ALICE, line))

    assert len(bedrock.requests) == 1
    assert "The wind answers." in sent(db)


def play_lines(app, feed, bedrock, *lines):
    """The activity's turn, which tells a command from free text."""
    llm.use(bedrock)
    for source, text in lines:
        feed.line(PK, source, text, ago=5)
    session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    app.store.acquire_lock(PK, "test")
    session.holder = "test"
    heard = [h for h in observe(session, session.recent) if h.who.handle in PARTY]
    WEST_MARCHES.turn(session, heard)


SITE_HEX = (-1, 1)


TAUNT = ("check", {"pc": "alice", "test": "Intimidation", "dc": 10})


def goblin_fight(app, clock, spent=(), **changes):
    exp = start(app, clock)
    exp = replace(
        exp, hex=(1, 0), foes=(tools.spawn("Goblin", 1),), spent=spent, **changes
    )
    gs = campaign_store(app.store)
    gs.put_hex(CAMPAIGN, 1, 0, hexmap.hex_item(7, 1, 0, "2026-11-20", exp.id))
    assert campaigns.save_expedition(gs, CAMPAIGN, exp, {})
    return exp


def at_a_site(app, clock):
    exp = start(app, clock)
    gs = campaign_store(app.store)
    item = hexmap.hex_item(7, *SITE_HEX, "2026-11-20", exp.id)
    gs.put_hex(CAMPAIGN, *SITE_HEX, {**item, "stage": 0})
    assert campaigns.save_expedition(gs, CAMPAIGN, replace(exp, hex=SITE_HEX), {})
    app.rng = Random(1)
    return exp


def logged_of(app, exp):
    return campaign_store(app.store).expedition(CAMPAIGN, exp.id).log


def test_a_typed_explore_online_posts_results_story_then_next(
    west_marches_app, feed, db, clock
):
    at_a_site(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("Moss hides the old stones."))

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd explore"))

    result, story, then = sent(db)
    name = sites.site(7, *SITE_HEX).name
    assert result.startswith(f"Result: {name} 1/3 approach: alice Perception")
    assert story == "Moss hides the old stones."
    assert then.startswith("Next: !dnd ")


def test_the_results_are_queued_before_the_model_is_asked(
    west_marches_app, feed, db, clock
):
    at_a_site(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("Moss hides the old stones."))
    seen, converse = [], bedrock.converse
    bedrock.converse = lambda **request: seen.append(sent(db)) or converse(**request)

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd explore"))

    assert [line.split()[0] for line in seen[0]] == ["Result:"]


def test_the_scene_aside_reaches_the_narration_prompt(
    west_marches_app, feed, db, clock
):
    at_a_site(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("Moss hides the old stones."))

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd explore"))

    scene = sites.site(7, *SITE_HEX).stages[0]
    assert f"scene: {scene}" in bedrock.requests[0]["messages"][0]["content"][0]["text"]
    assert not any(scene in line for line in sent(db))


def test_a_typed_turn_narration_is_offered_no_tools(west_marches_app, feed, db, clock):
    exp = goblin_fight(west_marches_app, clock)
    west_marches_app.rng = Random(1)
    bedrock = ScriptedBedrock(calls(("encounter", {})))

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd attack goblin-1"))

    (request,) = bedrock.requests
    assert "toolConfig" not in request
    assert len(logged_of(west_marches_app, exp)) == 1
    assert sent(db)[-1].startswith("Next: ")


def test_a_rejected_narration_is_not_redrafted(west_marches_app, feed, db, clock):
    at_a_site(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("Roll well."), guard="DROP: bad")

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd explore"))

    assert len(bedrock.requests) == 1
    assert [line.split()[0] for line in sent(db)] == ["Result:", "Next:"]


def test_a_typed_turn_with_a_busy_model_keeps_results_and_next(
    west_marches_app, feed, db, clock
):
    exp = at_a_site(west_marches_app, clock)

    play_lines(
        west_marches_app, feed, ScriptedBedrock(throttled()), (ALICE, "!dnd explore")
    )

    assert [line.split()[0] for line in sent(db)] == ["Result:", "Next:"]
    assert len(logged_of(west_marches_app, exp)) == 1


def test_a_lock_lost_during_narration_never_replays_a_typed_command(
    west_marches_app, feed, db, clock
):
    exp = at_a_site(west_marches_app, clock)
    store = west_marches_app.store

    def stolen(pk, holder):
        clock.now += LOCK_SECONDS + 1
        store.acquire_lock(pk, "other")
        return False

    store.renew_lock = stolen

    with pytest.raises(LockBusy):
        play_lines(west_marches_app, feed, ScriptedBedrock(), (ALICE, "!dnd explore"))

    assert len(logged_of(west_marches_app, exp)) == 1
    assert store.pk_state(PK)["answered"]
    assert [line.split()[0] for line in sent(db)] == ["Result:"]


def test_death_save_is_typed_and_rolls_once(west_marches_app, feed, db, clock):
    exp = goblin_fight(west_marches_app, clock)
    fall(west_marches_app)
    west_marches_app.rng = ScriptedRng(12)
    bedrock = ScriptedBedrock(says("Alice clings on."))

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd death save"))

    assert len(logged_of(west_marches_app, exp)) == 1
    result, story, then = sent(db)
    assert result.startswith("Result: alice death save 12;")
    assert story == "alice clings on."
    assert then == "Next: !dnd death save"
    assert "toolConfig" not in bedrock.requests[0]


def test_a_second_death_save_ends_the_round(west_marches_app, feed, db, clock):
    exp = goblin_fight(west_marches_app, clock, spent=("turn:alice",))
    fall(west_marches_app)
    west_marches_app.rng = ScriptedRng(2, 12)
    bedrock = ScriptedBedrock(says("The goblin lunges."))

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd death save"))

    attack, save = logged_of(west_marches_app, exp)
    assert attack.startswith("goblin-1 Scimitar vs bob")
    assert save.startswith("alice death save 12;")


def test_foes_attack_when_a_free_text_speaker_closes_the_round(
    west_marches_app, feed, db, clock
):
    exp = goblin_fight(west_marches_app, clock, spent=("turn:bob",))
    west_marches_app.rng = ScriptedRng(15, 2)
    bedrock = ScriptedBedrock(
        calls(TAUNT),
        says("alice jeers at the goblin."),
        says("The goblin lunges and misses."),
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I taunt the goblin"))

    check, attack = logged_of(west_marches_app, exp)
    assert attack.startswith("goblin-1 Scimitar vs alice")
    results = [f"Result: {check}", f"Result: {attack}"]
    assert told(db) == [*results, "The goblin lunges and misses."]
    assert attack in str(bedrock.requests[2]["messages"][-1])
    assert spent_of(west_marches_app, exp) == ()


def spent_of(app, exp):
    return campaign_store(app.store).expedition(CAMPAIGN, exp.id).spent


def test_free_text_that_does_something_in_a_fight_is_the_speakers_turn(
    west_marches_app, feed, db, clock
):
    exp = goblin_fight(west_marches_app, clock)
    bedrock = ScriptedBedrock(calls(TAUNT), says("The goblin watches."))

    turn(west_marches_app, feed, bedrock, (ALICE, "I taunt the goblin"))

    assert spent_of(west_marches_app, exp) == ("turn:alice",)
    assert len(bedrock.requests) == 2


NOTHING = {
    "a question": ("what does the goblin wear?", []),
    "a mistyped foe": ("!dnd attack goblin-3", []),
    "a mistyped spell": ("!dnd cast fierbolt goblin-1", []),
    "a refused call": (
        "I swing at the third one",
        [("attack", {"pc": "alice", "weapon": "Longsword", "foe": "goblin-3"})],
    ),
    "a call for no character": ("I flip a coin", [("roll", {"dice": "1d20"})]),
    "a trap's save": (
        "what was that click?",
        [("check", {"pc": "alice", "test": "dex save", "dc": 10})],
    ),
    "a fall": ("what is below?", [("damage", {"pc": "alice", "dice": "1d4"})]),
}


@pytest.mark.parametrize("spent", [("turn:bob",), ("turn:alice",)])
@pytest.mark.parametrize("path", NOTHING)
def test_a_line_that_does_nothing_in_a_fight_is_no_turn(
    west_marches_app, feed, db, clock, path, spent
):
    line, uses = NOTHING[path]
    exp = goblin_fight(west_marches_app, clock, spent=spent)
    hire(west_marches_app.store, exp, hirer="alice", hp=0, status="dying")
    responses = [calls(*uses)] if uses else []
    bedrock = ScriptedBedrock(*responses, says("The goblin watches."))

    turn(west_marches_app, feed, bedrock, (ALICE, line))

    assert spent_of(west_marches_app, exp) == spent
    assert not any("goblin-1 Scimitar" in x for x in logged_of(west_marches_app, exp))
    assert not any("death save" in x for x in logged_of(west_marches_app, exp))
    assert len(bedrock.requests) == len(responses) + 1


def test_a_second_turn_by_free_text_closes_the_round_before_the_action(
    west_marches_app, feed, db, clock
):
    exp = goblin_fight(west_marches_app, clock, spent=("turn:alice",))
    west_marches_app.rng = ScriptedRng(2, 2)
    swing = ("attack", {"pc": "alice", "weapon": "Longsword", "foe": "goblin-1"})
    bedrock = ScriptedBedrock(calls(swing), says("Steel rings."))

    turn(west_marches_app, feed, bedrock, (ALICE, "I swing at it"))

    foe, own = logged_of(west_marches_app, exp)
    assert foe.startswith("goblin-1 Scimitar vs alice")
    assert own.startswith("alice Longsword vs goblin-1")
    result = bedrock.requests[1]["messages"][2]["content"][0]["toolResult"]
    assert foe in result["content"][0]["text"] and own in result["content"][0]["text"]
    assert told(db) == [f"Result: {foe}", f"Result: {own}", "Steel rings."]
    assert spent_of(west_marches_app, exp) == ("turn:alice",)


def test_a_round_closed_mid_batch_gives_no_speaker_a_second_turn(
    west_marches_app, feed, db, clock
):
    exp = goblin_fight(west_marches_app, clock, spent=("turn:alice",))
    west_marches_app.rng = ScriptedRng(*[2] * 8)
    mine, his = (
        ("attack", {"pc": pc, "weapon": "Longsword", "foe": "goblin-1"}) for pc in PARTY
    )
    bedrock = ScriptedBedrock(calls(his, mine, his), says("Steel rings."))

    turn(
        west_marches_app,
        feed,
        bedrock,
        (ALICE, "I swing at it"),
        (BOB, "I swing too"),
    )

    first, _, second = logged_of(west_marches_app, exp)
    assert first.startswith("bob Longsword") and second.startswith("alice Longsword")
    refused = bedrock.requests[1]["messages"][2]["content"][2]["toolResult"]
    assert refused["status"] == "error"
    assert spent_of(west_marches_app, exp) == ("turn:alice",)


@pytest.mark.parametrize("line", ["!dnd go sw", "!dnd flee", "I lead us away"])
def test_travel_in_a_fight_is_no_turn(west_marches_app, feed, db, clock, line):
    exp = goblin_fight(west_marches_app, clock, spent=("turn:alice",))
    hire(west_marches_app.store, exp, hirer="alice")
    free = line.startswith("I ")
    responses = [calls(("move", {"direction": "sw"}))] if free else []
    bedrock = ScriptedBedrock(*responses, says("You slip away."))

    turn(west_marches_app, feed, bedrock, (ALICE, line))

    (log,) = logged_of(west_marches_app, exp)
    assert log.startswith("moved ")


def test_a_busy_model_at_the_round_end_keeps_the_first_story(
    west_marches_app, feed, db, clock
):
    goblin_fight(west_marches_app, clock, spent=("turn:bob",))
    west_marches_app.rng = ScriptedRng(15, 2)
    bedrock = ScriptedBedrock(
        calls(TAUNT), says("alice jeers at the goblin."), throttled()
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I taunt the goblin"))

    _, result, story, _ = sent(db)
    assert result.startswith("Result: goblin-1 Scimitar vs alice")
    assert story == "alice jeers at the goblin."


@pytest.mark.parametrize(
    "retelling",
    [says(""), says("(silence)"), calls(("roll", {"dice": "1d20"}))],
    ids=["empty", "silent", "tool-only"],
)
def test_a_retelling_with_nothing_to_say_keeps_the_first_story(
    west_marches_app, feed, db, clock, retelling
):
    goblin_fight(west_marches_app, clock, spent=("turn:bob",))
    west_marches_app.rng = ScriptedRng(15, 2)
    bedrock = ScriptedBedrock(
        calls(TAUNT), says("alice jeers at the goblin."), retelling
    )

    turn(west_marches_app, feed, bedrock, (ALICE, "I taunt the goblin"))

    assert told(db)[-1] == "alice jeers at the goblin."
    assert len(bedrock.requests) == 3


def test_free_text_in_a_fight_is_not_offered_foe_attack_or_death_save(
    west_marches_app, feed, db, clock
):
    goblin_fight(west_marches_app, clock)
    bedrock = ScriptedBedrock(says("The goblin watches."))

    turn(west_marches_app, feed, bedrock, (ALICE, "I taunt the goblin"))

    offered = tool_names(bedrock.requests[0])
    assert "attack" in offered
    assert not {"foe_attack", "death_save"} & set(offered)


def test_the_gm_cannot_swing_a_hireling_in_a_fight(west_marches_app, feed, db, clock):
    exp = goblin_fight(west_marches_app, clock)
    hire(west_marches_app.store, exp, hirer="alice")
    swing = ("attack", {"pc": "Bram", "weapon": "Longsword", "foe": "goblin-1"})
    bedrock = ScriptedBedrock(calls(swing), says("Bram holds his ground."))

    turn(west_marches_app, feed, bedrock, (ALICE, "Bram, get it!"))

    refusal = bedrock.requests[1]["messages"][2]["content"][0]["toolResult"]
    assert refusal["status"] == "error"
    assert "when the round ends" in refusal["content"][0]["text"]


def test_a_batch_of_typed_lines_makes_one_narration_call(
    west_marches_app, feed, db, clock
):
    goblin_fight(west_marches_app, clock)
    west_marches_app.rng = ScriptedRng(2, 2, 2)
    bedrock = ScriptedBedrock(says("Steel rings."))

    play_lines(
        west_marches_app,
        feed,
        bedrock,
        (ALICE, "!dnd attack goblin-1"),
        (BOB, "!dnd attack goblin-1"),
    )

    assert len(bedrock.requests) == 1
    lines = sent(db)
    assert [line.split()[1] for line in lines[:3]] == ["alice", "bob", "goblin-1"]
    assert lines[3] == "Steel rings."
    assert lines[4].startswith("Next: ")


def test_a_refused_typed_line_makes_no_model_call(west_marches_app, feed, db, clock):
    exp = start(west_marches_app, clock)
    bedrock = ScriptedBedrock()

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd explore"))

    assert bedrock.requests == [] and bedrock.guard_requests == []
    assert sent(db) == ["there is no site here", NEXT]
    assert logged_of(west_marches_app, exp) == ()
    assert west_marches_app.store.pk_state(PK)["answered"]


def test_offline_a_dying_speakers_second_save_ends_the_round(
    west_marches_app, feed, db, clock
):
    config = west_marches_app.config
    routes = {k: replace(r, model_id=llm.OFFLINE) for k, r in config.routes.items()}
    west_marches_app.config = replace(config, routes=routes)
    exp = goblin_fight(west_marches_app, clock)
    fall(west_marches_app)
    west_marches_app.rng = ScriptedRng(12, 2, 12)

    for _ in range(2):
        play_lines(
            west_marches_app, feed, ScriptedBedrock(), (ALICE, "!dnd death save")
        )
        west_marches_app.store.release_lock(PK, "test")

    first, attack, second = logged_of(west_marches_app, exp)
    assert "alice death save" in first and "alice death save" in second
    assert attack.startswith("goblin-1 Scimitar vs bob")
    assert guide.OFFLINE_NOTE not in sent(db)


def go_offline(app):
    routes = {k: replace(r, model_id=llm.OFFLINE) for k, r in app.config.routes.items()}
    app.config = replace(app.config, routes=routes)


def by_the_town_gate(app, clock):
    """The party one hex east of town with its contract done."""
    exp = start(app, clock)
    exp = replace(exp, hex=(1, 0), target=SITE_HEX, done=True)
    gs = campaign_store(app.store)
    gs.put_hex(CAMPAIGN, 1, 0, hexmap.hex_item(7, 1, 0, "2026-11-20", exp.id))
    assert campaigns.save_expedition(gs, CAMPAIGN, exp, {})
    return exp


def came_home_paid_once(app, db, exp):
    gs = campaign_store(app.store)
    assert gs.expedition(CAMPAIGN, exp.id).status == expedition.DONE
    paid = town.bounty(gm.table.srd(), exp.target)
    for handle in PARTY:
        pc = Character.from_item(gs.pc(CAMPAIGN, handle))
        assert (pc.expedition, pc.xp) == (None, (300 + paid.xp) // 2)
    assert len(gs.journal(CAMPAIGN, 5)) == 1
    assert sent(db)[-1].startswith("Expedition 0001: find the tower. ")
    assert not any(line.startswith("Next: ") for line in sent(db))


TRAVEL_HOME = ("!dnd go w", "!dnd go home", "!dnd flee", "!dnd we return to town")


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("line", TRAVEL_HOME)
def test_entering_town_ends_the_expedition_and_pays(
    west_marches_app, feed, db, clock, line, offline
):
    if offline:
        go_offline(west_marches_app)
    exp = by_the_town_gate(west_marches_app, clock)
    bedrock = ScriptedBedrock(*([] if offline else [says("The gates open.")]))

    play_lines(west_marches_app, feed, bedrock, (ALICE, line))

    story = [] if offline else ["The gates open."]
    assert sent(db)[:-1] == ["Result: moved w to town; the expedition ends", *story]
    came_home_paid_once(west_marches_app, db, exp)


def test_the_gms_move_into_town_ends_the_expedition(west_marches_app, feed, db, clock):
    exp = by_the_town_gate(west_marches_app, clock)
    bedrock = ScriptedBedrock(
        calls(("move", {"direction": "w"}), ("rest", {"pc": "alice"})),
        says("The gates open."),
    )

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd lead us back, friends"))

    assert sent(db)[:-1] == [
        "Result: moved w to town; the expedition ends",
        "The gates open.",
    ]
    came_home_paid_once(west_marches_app, db, exp)


@pytest.mark.parametrize("offline", [False, True])
def test_nothing_more_is_played_once_the_party_is_home(
    west_marches_app, feed, db, clock, offline
):
    if offline:
        go_offline(west_marches_app)
    exp = by_the_town_gate(west_marches_app, clock)
    gs = campaign_store(west_marches_app.store)
    bob = Character.from_item(gs.pc(CAMPAIGN, "bob"))
    gs.put_pc(CAMPAIGN, "bob", replace(bob, hp=0, status="dying").item())
    bedrock = ScriptedBedrock(*([] if offline else [says("The gates open.")]))

    play_lines(
        west_marches_app,
        feed,
        bedrock,
        (ALICE, "!dnd flee"),
        (ALICE, "!dnd short rest"),
        (BOB, "!dnd I groan"),
    )

    results = [line for line in sent(db) if line.startswith("Result: ")]
    assert results == ["Result: moved w to town; the expedition ends"]
    assert "the expedition has ended" in sent(db)
    assert sent(db).count(gm.UNPLAYED.format("bob")) == 1
    assert guide.OFFLINE_NOTE not in sent(db)
    for request in bedrock.requests:
        assert "toolConfig" not in request
        assert "I groan" not in str(request["messages"])
    assert Character.from_item(gs.pc(CAMPAIGN, "bob")).status == "alive"
    came_home_paid_once(west_marches_app, db, exp)


def test_a_busy_model_on_arrival_still_tells_the_summary(
    west_marches_app, feed, db, clock
):
    exp = by_the_town_gate(west_marches_app, clock)
    busy = ClientError({"Error": {"Code": "ThrottlingException"}}, "Converse")
    bedrock = ScriptedBedrock(busy, busy, busy, busy)

    play_lines(
        west_marches_app, feed, bedrock, (ALICE, "!dnd flee"), (BOB, "!dnd I cheer")
    )

    assert gm.BUSY_LINE not in sent(db)
    assert gm.UNPLAYED.format("bob") in sent(db)
    came_home_paid_once(west_marches_app, db, exp)


@pytest.mark.parametrize("offline", [False, True])
def test_a_typed_long_rest_afield_is_played_by_code(
    west_marches_app, feed, db, clock, offline
):
    if offline:
        go_offline(west_marches_app)
    exp = at_a_site(west_marches_app, clock)
    bedrock = ScriptedBedrock(*([] if offline else [says("The fire burns low.")]))

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd long rest"))

    assert sent(db)[0].startswith("Result: alice long rest in camp; alice hp ")
    assert sent(db)[-1].startswith("Next: ")
    gs = campaign_store(west_marches_app.store)
    assert gs.expedition(CAMPAIGN, exp.id).camped == ("alice",)


@pytest.mark.parametrize("down", ["dying", "stable"])
@pytest.mark.parametrize(("slots", "heals"), [([2], True), ([0], False)])
def test_a_hireling_with_a_healing_slot_heals_the_fallen_at_the_rounds_end(
    west_marches_app, feed, db, clock, down, slots, heals
):
    exp = goblin_fight(west_marches_app, clock)
    hire(west_marches_app.store, exp, hirer="alice", class_="Cleric", slots=slots)
    gs = campaign_store(west_marches_app.store)
    gs.put_pc(CAMPAIGN, "bob", {**gs.pc(CAMPAIGN, "bob"), "hp": 0, "status": down})
    west_marches_app.rng = ScriptedRng(2, 8 if heals else 2, 2)
    bedrock = ScriptedBedrock(says("Steel rings."))

    play_lines(west_marches_app, feed, bedrock, (ALICE, "!dnd attack goblin-1"))

    log = logged_of(west_marches_app, exp)
    assert any(x.startswith("Bram casts Cure Wounds heals bob") for x in log) == heals
    assert any(x.startswith("Bram Mace vs ") for x in log) != heals
    bob = Character.from_item(gs.pc(CAMPAIGN, "bob"))
    assert (bob.hp > 0) == heals


def last_turn(app, exp):
    return campaign_store(app.store).expedition(CAMPAIGN, exp.id).last_turn


def test_a_typed_turn_stamps_last_turn(west_marches_app, feed, db, clock):
    exp = start(west_marches_app, clock)

    turn(
        west_marches_app,
        feed,
        ScriptedBedrock(says("You rest a while.")),
        (ALICE, "!dnd short rest"),
    )

    assert last_turn(west_marches_app, exp) == clock.now


def test_a_free_text_turn_stamps_last_turn(west_marches_app, feed, db, clock):
    exp = start(west_marches_app, clock)

    turn(
        west_marches_app,
        feed,
        ScriptedBedrock(
            calls(("check", {"pc": "alice", "test": "Athletics", "dc": 10})),
            says("The door holds."),
        ),
        (ALICE, "I open the door"),
    )

    assert last_turn(west_marches_app, exp) == clock.now


def test_a_question_the_gm_plays_nothing_for_is_not_a_turn(
    west_marches_app, feed, db, clock
):
    exp = start(west_marches_app, clock)

    turn(
        west_marches_app,
        feed,
        ScriptedBedrock(says("Still here.")),
        (ALICE, "!dnd anyone there?"),
    )

    assert last_turn(west_marches_app, exp) is None


def test_a_refused_command_is_not_a_turn(west_marches_app, feed, db, clock):
    exp = start(west_marches_app, clock)

    turn(west_marches_app, feed, ScriptedBedrock(), (ALICE, "!dnd death save"))

    assert last_turn(west_marches_app, exp) is None


def test_a_story_that_copies_the_results_keeps_only_the_story(
    west_marches_app, feed, db, clock
):
    start(west_marches_app, clock)
    copied = "Result: alice short rest\n- Next: !dnd go se\nThe fire burns low.\nNobody stirs."

    turn(
        west_marches_app,
        feed,
        ScriptedBedrock(says(copied)),
        (ALICE, "!dnd short rest"),
    )

    assert told(db)[1:] == ["The fire burns low.", "Nobody stirs."]


def test_the_gm_is_not_shown_its_own_result_lines(west_marches_app, feed, db, clock):
    start(west_marches_app, clock)
    for text in ("Result: an old roll", "Next: !dnd go se", "The wind drops."):
        attrs = {"text": text, "self": True, "activity": ACTIVITY}
        feed.event(PK, "say", "camosur!~c@192.0.2.1", 30, attrs)
    bedrock = ScriptedBedrock(says("You wait."))

    turn(west_marches_app, feed, bedrock, (ALICE, "I wait"))

    prompt = str(bedrock.requests[0])
    assert "The wind drops." in prompt
    assert "an old roll" not in prompt
    assert "Next: !dnd go se" not in prompt
