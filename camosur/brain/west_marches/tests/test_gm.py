from dataclasses import replace
from random import Random
from types import SimpleNamespace

import pytest
from margrave import actions, rounds, table
from margrave.characters import build
from margrave.testing import ScriptedRng

from camosur.brain import context, guard, llm
from camosur.brain.config import Route
from camosur.brain.testing import ALICE, FRIDAY_8PM
from camosur.brain.west_marches import gm
from camosur.brain.west_marches.commands import TEXT
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import (
    CAMPAIGN,
    ScriptedBedrock,
    away,
    calls,
    hire,
    make,
    open_campaign,
    says,
)
from camosur.brain.west_marches.tests.test_turn import PARTY, told, turn

pytestmark = pytest.mark.usefixtures("west_marches_app")


@pytest.fixture
def clock(clock):
    clock.now = FRIDAY_8PM.timestamp()
    return clock


ROUTE = Route("model.a", True, 400, 1.0, 4.0)
START = [{"role": "user", "content": "Lines to answer: open the door"}]


@pytest.fixture(autouse=True)
def restore_client(monkeypatch):
    monkeypatch.setattr(llm, "_model", None)


def play(bedrock, board=None, ask=None):
    llm.use(bedrock)
    seen = []

    def default_ask(system, messages):
        seen.append(messages)
        return llm.converse(ROUTE, system, messages, 0.8, actions.SPECS)

    played = gm.play(board or make(), "sys", START, ask or default_ask)
    return played, seen


def test_a_turn_without_tools_returns_the_text():
    played, _ = play(ScriptedBedrock(says("The door holds.")))
    assert (played.text, played.calls, played.asked, played.stopped) == (
        "The door holds.",
        (),
        1,
        False,
    )


def test_tool_results_reach_the_next_call_and_change_the_table():
    bedrock = ScriptedBedrock(
        calls(("roll", {"dice": "1d20", "reason": "door"})), says("It gives way.")
    )
    played, _ = play(bedrock, make(ScriptedRng(14)))

    public = "roll 1d20: 14 = 14"
    line = f"{public} (door)"
    assert played.text == "It gives way."
    assert [(c.name, c.ok, c.line, c.public) for c in played.calls] == [
        ("roll", True, line, public)
    ]
    assert played.table.expedition.log == (public,)
    first, second = bedrock.requests
    assert first["toolConfig"]["tools"] == [
        llm._converse_tool(t) for t in actions.SPECS
    ]
    assert second["messages"][1]["role"] == "assistant"
    assert second["messages"][1]["content"][0]["toolUse"]["name"] == "roll"
    (result,) = second["messages"][2]["content"]
    assert result["toolResult"] == {
        "toolUseId": "t0",
        "content": [{"text": line}],
        "status": "success",
    }
    assert "toolConfig" in second


def test_a_refusal_after_calls_that_worked_does_not_make_the_result_an_error():
    bedrock = ScriptedBedrock(calls(("nope", {})), says("Hm."))
    llm.use(bedrock)

    def run(board, name, args):
        board, rolled = actions.call(board, "roll", {"dice": "1d20"})
        board, refused = actions.call(board, name, args)
        return board, [rolled, refused]

    def ask(system, messages):
        return llm.converse(ROUTE, system, messages, 0.8, actions.SPECS)

    board = replace(make(), rng=Random(1))

    gm.play(board, "sys", START, ask, run=run)

    result = bedrock.requests[1]["messages"][2]["content"][0]["toolResult"]
    assert result["status"] == "success"
    assert "error: no tool" in result["content"][0]["text"]


def test_a_rejected_call_is_reported_to_the_model_as_an_error():
    bedrock = ScriptedBedrock(
        calls(("nope", {}), ("roll", {"dice": "1d7"})), says("Hm.")
    )
    played, _ = play(bedrock)

    assert [c.ok for c in played.calls] == [False, False]
    results = bedrock.requests[1]["messages"][2]["content"]
    assert [r["toolResult"]["status"] for r in results] == ["error", "error"]
    assert played.table.expedition.log == ()


def test_three_rounds_then_a_last_call_whose_tool_calls_are_ignored():
    roll = calls(("roll", {"dice": "1d4"}))
    bedrock = ScriptedBedrock(roll, roll, roll, roll)
    played, _ = play(bedrock, make(ScriptedRng(1, 2, 3, 4)))

    assert played.asked == gm.MAX_ROUNDS + 1 == len(bedrock.requests)
    assert len(played.calls) == gm.MAX_ROUNDS
    assert played.text == ""
    assert not played.stopped
    last = bedrock.requests[-1]["messages"][-1]["content"]
    assert last[-1] == {"text": gm.LAST_CALL}
    assert all("toolResult" in block for block in last[:-1])
    earlier = bedrock.requests[2]["messages"][-1]["content"]
    assert all("toolResult" in block for block in earlier)


def test_no_budget_for_the_first_call_changes_nothing():
    board = make()
    played, _ = play(None, board, ask=lambda system, messages: None)
    assert (played.stopped, played.asked, played.calls) == (True, 0, ())
    assert played.table is board


def test_no_budget_midway_keeps_what_the_tools_did():
    llm.use(ScriptedBedrock(calls(("roll", {"dice": "1d4"}))))
    answers = iter([llm.converse(ROUTE, "s", START, 0.8, actions.SPECS), None])
    played = gm.play(make(ScriptedRng(3)), "sys", START, lambda s, m: next(answers))

    assert played.stopped and played.asked == 1
    assert played.table.expedition.log == ("roll 1d4: 3 = 3",)


def test_a_number_nobody_gave_the_model_is_not_grounded():
    played = gm.Call("roll", {}, True, "roll 1d20: 14 = 14", "roll 1d20: 14 = 14")
    known = gm.known_numbers("DC 15 is moderate", START, (played,))
    assert {"15", "14", "20", "1"} <= known
    assert gm.grounded("You roll 14 against DC 15.", known)
    assert not gm.grounded("A blow for 99 damage.", known)
    assert gm.grounded("The door holds.", known)


@pytest.mark.parametrize(
    "line",
    [
        "The chest holds 1,500 silver",
        "you roll 14, 9",
        "goblins 2, 3",
        "12,000 cp",
    ],
)
def test_numbers_that_are_not_hexes_are_not_places(line):
    assert gm.placed(line, frozenset())


@pytest.mark.parametrize("line", ["You're at 0,2", "at (-1,1)", "moved to 3,-4"])
def test_a_hex_outside_the_allowed_ones_is_refused(line):
    assert not gm.placed(line, frozenset({(0, 0)}))


@pytest.mark.parametrize("speaker, saves", [("ada", ["hire:1"]), ("bob", [])])
def test_a_dying_hireling_saves_only_when_its_hirer_speaks(store, speaker, saves):
    open_campaign(store)
    exp = hire(store, away(store, 0.0), hp=0, status="dying")
    board = table.load(
        campaign_store(store),
        CAMPAIGN,
        exp,
        rng=ScriptedRng(12),
        now=0.0,
        actors=frozenset({speaker}),
        policy=TEXT,
    )
    _, made = rounds.begin_free(board, frozenset({speaker}))
    assert [c.args["pc"] for c in made] == saves


def test_a_turn_mark_left_when_the_fight_ends_closes_no_round(store):
    open_campaign(store)
    exp = away(store, 0.0)
    exp = replace(exp, spent=(f"{actions.TURN}ada",))
    exp = hire(store, exp, class_="Cleric")
    board = table.load(
        campaign_store(store),
        CAMPAIGN,
        exp,
        rng=Random(1),
        now=0.0,
        actors=frozenset({"ada"}),
        policy=TEXT,
    )
    fallen = replace(board.pcs["bob"], hp=0, status="dying")
    board = replace(board, pcs={**board.pcs, "bob": fallen})
    args = {"pc": "ada", "test": "str", "dc": 10}

    _, made = rounds.free_call(board, "check", args, frozenset({"ada"}))

    assert [c.name for c in made] == ["check"]


def test_the_turn_that_ends_the_expedition_keeps_what_happened_to_the_hireling(store):
    open_campaign(store)
    exp = hire(store, away(store, 0.0))
    board = table.load(
        campaign_store(store),
        CAMPAIGN,
        exp,
        rng=ScriptedRng(),
        now=0.0,
        actors=frozenset({"ada"}),
        policy=TEXT,
    )
    hurt = replace(board.pcs["hire:1"], hp=1)
    board = replace(board, pcs={**board.pcs, "hire:1": hurt}, ending=True)
    session = SimpleNamespace(store=store, now=1.0, nick="GM")
    call = gm.Call("end_expedition", {}, True, "the expedition ends", "")

    assert gm._settle(session, gm.Played("", board, (call,), 1, False)) == "ok"

    saved = campaign_store(store).expedition(CAMPAIGN, exp.id)
    assert saved.status == "done"
    assert saved.hirelings["hire:1"]["hp"] == 1


def party_of(**members):
    return {
        handle: build(handle.title(), race, class_)
        for handle, (race, class_) in members.items()
    }


def test_the_fighter_becomes_the_name():
    pcs = party_of(ada=("Human", "Fighter"), bo=("Hill Dwarf", "Cleric"))
    epithets = gm._epithets(make(pcs=pcs))

    assert gm.named("The fighter swings at the cleric.", epithets) == (
        "Ada swings at Bo."
    )
    assert gm.named("You grab THE CLERIC's cloak.", epithets) == "You grab Bo's cloak."
    assert gm.named("The fighter in the mud.", epithets) == "Ada in the mud."


def test_a_name_followed_by_its_epithet_is_not_doubled():
    pcs = party_of(ada=("Human", "Fighter"), bo=("Hill Dwarf", "Cleric"))
    epithets = gm._epithets(make(pcs=pcs))

    assert gm.named("Ada the fighter swings.", epithets) == "Ada swings."
    assert gm.named("Bo the fighter swings.", epithets) == "Bo the fighter swings."


def test_scenery_that_shares_a_class_or_race_word_is_left():
    pcs = party_of(ada=("Human", "Fighter"), bo=("Hill Dwarf", "Wizard"))
    line = "The human remains lie by the wizard tower and the dwarf-made door."

    assert gm.named(line, gm._epithets(make(pcs=pcs))) == line
    assert gm.named("the fighter-pit", gm._epithets(make(pcs=pcs))) == "the fighter-pit"


def test_an_epithet_two_members_share_is_left():
    pcs = party_of(ada=("Human", "Fighter"), bo=("Human", "Fighter"))
    line = "The fighter waves."

    assert gm.named(line, gm._epithets(make(pcs=pcs))) == line


def test_an_epithet_in_a_foe_name_is_left():
    pcs = party_of(ada=("Hill Dwarf", "Fighter"))
    board = make(pcs=pcs, foes=({"name": "Pit Fighter"},))
    line = "The fighter lurches."

    assert gm.named(line, gm._epithets(board)) == line


def test_a_typed_turn_story_names_the_character(west_marches_app, feed, db, clock):
    open_campaign(west_marches_app.store)
    away(
        west_marches_app.store,
        clock.now - 600,
        party=PARTY,
        classes={"bob": "Cleric"},
    )

    turn(
        west_marches_app,
        feed,
        ScriptedBedrock(says("The fighter swings.")),
        (ALICE, "!dnd short rest"),
    )

    assert told(db)[-1] == "alice swings."


@pytest.mark.parametrize(
    "copy",
    ["Result: a hit", "*Next*: !dnd go se", "_RESULT: a miss_", "1. Result: a hit"],
)
def test_a_copy_of_a_line_code_writes_is_recognised(copy):
    assert gm.BY_CODE.match(copy)


def test_the_game_cue_shares_the_real_life_rules_and_keeps_the_fiction():
    assert guard.REAL_LIFE in guard.PROMPT and guard.REAL_LIFE in gm.GUARD_CUE
    assert "wounds, death" in gm.GUARD_CUE
    assert "real people only" in gm.GUARD_CUE
    assert "wounds, death" not in guard.PROMPT
    system, _ = guard.prompt(["x"], [], [], "camosur", gm.GUARD_CUE)
    assert system == context.named(gm.GUARD_CUE, "camosur")
