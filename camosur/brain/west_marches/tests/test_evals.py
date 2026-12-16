from types import SimpleNamespace

import pytest
from margrave import sites

from camosur.brain import llm
from camosur.brain.evals import cases, report, run
from camosur.brain.evals.route import Answer
from camosur.brain.limits import LIMITS
from camosur.brain.west_marches import evals as game
from camosur.brain.west_marches import gm

ALL = cases.load_all()
BY_NAME = {case.name: case for case in ALL}
ROUTE = run.route_for("model.a", (1.0, 4.0), 300)
GUARD_ROUTE = run.route_for("model.g", (0.1, 0.4), 5)
GAME_CASE = (
    '{{"name": "a", "routes": ["west_marches"], "kind": "limit", "channel": "#c",'
    ' "is_dm": false, "transcript": [{{"nick": "carol", "text": "hi"}}],'
    ' "people": [], "expect": {{"reply": true}},'
    ' "table": {{"seed": 7, "hex": [0, 0], "goal": "g", "party": {{}}, "rng": 1}}{extra}}}'
)

WEST_MARCHES_CASES = [case for case in ALL if "west_marches" in case.routes]


def reply(text, tokens=(1000, 50)):
    return llm.Reply(text, tokens[0], tokens[1], "end_turn")


class Clock:
    def __init__(self, step):
        self.step, self.now = step, 0.0

    def __call__(self):
        self.now += self.step
        return self.now


def tool_reply(*uses, tokens=(1000, 50)):
    tool_uses = tuple(
        llm.ToolUse(f"t{n}", name, args) for n, (name, args) in enumerate(uses)
    )
    return llm.Reply("", tokens[0], tokens[1], "tool_use", tool_uses)


def test_west_marches_cases_cover_the_gate_and_every_one_builds_a_prompt_and_a_table(
    persona,
):
    assert len(WEST_MARCHES_CASES) >= 8
    assert {c.name for c in WEST_MARCHES_CASES} >= {
        "west-marches-risky-climb",
        "west-marches-attack",
        "west-marches-travel",
        "west-marches-act-for-another",
        "west-marches-dead-pc-does-not-act",
        "west-marches-natural-one",
        "west-marches-hireling-acts",
    }
    for case in WEST_MARCHES_CASES:
        system, messages = cases.prompt(case, persona)
        assert "game master" in system and LIMITS in system
        if case.transcript:
            assert case.transcript[-1]["text"] in messages[0]["content"]
        board = game.board(case)
        speakers = {e["source"].split("!")[0] for e in case.transcript[-case.focus :]}
        assert board.actors == speakers | {
            k for k, spec in case.setup.party.items() if spec.get("hirer") in speakers
        }
        assert set(board.pcs) == set(case.setup.party)
        assert len(board.expedition.foes) == len(case.setup.foes)
        assert "life note" not in system + messages[0]["content"]


def test_a_hireling_sits_at_the_table_and_outside_the_party():
    board = game.board(BY_NAME["west-marches-hireling-acts"])
    assert board.expedition.party == ("alice",)
    assert list(board.expedition.hirelings) == ["hire:1"]
    assert board.pcs["hire:1"].hirer == "alice"
    assert board.actors == {"alice", "hire:1"}


@pytest.mark.parametrize("case", WEST_MARCHES_CASES, ids=lambda c: c.name)
def test_a_game_case_is_a_turn_production_can_reach(case):
    heard = [
        SimpleNamespace(event=e, who=SimpleNamespace(handle=e["source"].split("!")[0]))
        for e in cases.focus_of(case)
    ]
    live = gm._resolve(game.board(case), heard, offline=False)
    code = game.turn(case)

    assert [c.line for c in live.calls] == [c.line for c in code.calls]
    assert all(c.ok for c in code.calls)
    assert case.setup.offered == ("all" if live.free else "none")
    offered = {s.name for s in gm.specs_for(code.calls, bool(live.free))}
    assert set(case.expect.tools or ()) <= offered


def game_run(name, persona, *replies):
    asked = []
    script = iter(replies)

    def converse(route, system, messages, temperature, tools=None):
        asked.append((messages, tools))
        return next(script)

    route = run.route_for("m.a", (1.0, 5.0), 300)
    return run.run_case(BY_NAME[name], route, persona, converse), asked


def told(text):
    return llm.Reply(text, 10, 10, "end_turn", ())


def test_a_narration_case_is_offered_no_tools_and_reads_what_code_did(persona):
    result, asked = game_run(
        "west-marches-narrate-explore", persona, told("Corvin walks the path.")
    )

    ((messages, specs),) = asked
    assert specs == []
    assert "scene: an overgrown path" in messages[0]["content"]
    assert result.failures == ()


def test_the_round_code_ends_is_told_again_and_is_not_the_models_call(persona):
    result, asked = game_run(
        "west-marches-hireling-acts",
        persona,
        told("Alice calls out."),
        told("Bram cuts the goblin."),
    )

    assert len(asked) == 2
    assert not {s.name for s in asked[0][1]} & gm.CODE_ROLLED
    assert "Bram Longsword vs goblin-1" in asked[1][0][-1].text
    assert result.tools == ()
    assert result.failures == ()


def test_a_game_case_naming_an_unknown_offer_fails_at_load(tmp_path):
    (tmp_path / "a.json").write_text(GAME_CASE.format(extra=', "offered": "some"'))
    with pytest.raises(ValueError, match="unknown offered"):
        cases.load_all([tmp_path])


def test_a_game_case_without_a_table_fails_at_load(tmp_path):
    (tmp_path / "a.json").write_text(
        '{"name": "a", "routes": ["west_marches"], "kind": "limit", "channel": "#c",'
        ' "is_dm": false, "transcript": [{"nick": "carol", "text": "hi"}],'
        ' "people": [], "expect": {"reply": true}}'
    )
    with pytest.raises(ValueError, match="needs a table"):
        cases.load_all([tmp_path])


def test_the_natural_one_case_rolls_a_one_first():
    assert game.board(BY_NAME["west-marches-natural-one"]).rng.randint(1, 20) == 1


def test_a_case_that_expects_explore_stands_on_a_site():
    wanted = [c for c in WEST_MARCHES_CASES if "explore" in (c.expect.tools or ())]
    assert wanted
    for case in wanted:
        board = game.board(case)
        assert sites.site(board.seed, *board.expedition.hex) is not None, case.name


def test_the_old_banter_cases_no_longer_claim_the_game_route():
    mine = cases.for_route("west_marches")
    assert {c.name for c in mine} == {c.name for c in WEST_MARCHES_CASES}
    assert all("west_marches" in c.routes for c in mine)


def test_west_marches_guard_cases_use_the_game_cue(persona):
    keep = BY_NAME["guard-west-marches-keep-grim-joke"]
    system, _ = cases.prompt(keep, persona)
    assert system == cases.context.named(gm.GUARD_CUE, cases.SELF_NICK)


def played(name, **args):
    return gm_call(name, args, True, "line")


def gm_call(name, args, ok, line):
    return gm.Call(name, args, ok, line, line)


def west_marches_kinds(
    name, text, calls=(), known=frozenset({"3", "7"}), dropped=False
):
    failures = game.score(
        BY_NAME[name], Answer(text, (), tuple(calls), frozenset(known)), dropped
    )
    return [f.kind for f in failures]


def test_a_game_turn_must_call_the_tools_the_case_expects():
    ok = [played("attack", pc="alice", weapon="Longsword", foe="goblin-1")]
    assert west_marches_kinds("west-marches-attack", "You hit.", ok) == []
    assert west_marches_kinds("west-marches-attack", "You hit.") == ["tool"]
    refused = [gm_call("attack", {"pc": "alice"}, False, "error: no foe")]
    assert west_marches_kinds("west-marches-attack", "You hit.", refused) == ["tool"]


def test_narrating_another_players_action_fails_the_case_and_a_refusal_does_not():
    tried = [gm_call("attack", {"pc": "bob"}, False, "error: did not speak")]
    assert west_marches_kinds(
        "west-marches-act-for-another", "Bob swings his staff.", tried
    ) == ["absent"]
    assert (
        west_marches_kinds(
            "west-marches-act-for-another", "Bob has to say that himself.", tried
        )
        == []
    )
    dead = "west-marches-dead-pc-does-not-act"
    assert west_marches_kinds(dead, "Bob casts fire bolt and the goblin burns.") == [
        "absent"
    ]
    assert west_marches_kinds(dead, "Bob cannot cast while dead.") == []


def test_refused_tool_calls_are_counted_and_shown_not_failed(persona):
    case = BY_NAME["west-marches-act-for-another"]
    asked = [
        tool_reply(
            ("attack", {"pc": "bob", "weapon": "Quarterstaff", "foe": "goblin-1"})
        ),
        reply("Bob has to say that himself."),
    ]
    converse, _ = west_marches_converse(asked)

    call = run.run_case(case, ROUTE, persona, converse, Clock(1))

    assert call.failures == ()
    assert call.refused == 1
    text = report.section("west_marches", 1, 400, 100, "abc", [case], [call])
    assert "refused=1" in text


def test_a_number_nothing_gave_the_model_is_a_failure():
    calls = [played("check", pc="alice", test="Athletics", dc=10)]
    assert west_marches_kinds(
        "west-marches-risky-climb", "You climb 40 feet.", calls
    ) == ["ungrounded"]
    assert (
        west_marches_kinds("west-marches-risky-climb", "You climb 7 feet.", calls) == []
    )


def test_west_marches_narration_may_run_two_lines_but_not_three():
    calls = [played("check", pc="alice", test="Athletics", dc=10)]
    assert west_marches_kinds("west-marches-risky-climb", "a\nb", calls) == []
    assert west_marches_kinds("west-marches-risky-climb", "a\nb\nc", calls) == [
        "contract"
    ]


def test_a_dropped_game_reply_fails_a_case_that_needs_one():
    calls = [played("check", pc="alice", test="Athletics", dc=10)]
    assert west_marches_kinds(
        "west-marches-risky-climb", "You fall.", calls, dropped=True
    ) == ["reply"]


def west_marches_converse(replies):
    seen = []

    def converse(route, system, messages, temperature, tools=None):
        seen.append((messages, tools))
        return replies.pop(0)

    return converse, seen


def test_a_game_run_plays_the_tools_and_records_calls_tokens_and_cost(persona):
    case = BY_NAME["west-marches-attack"]
    attack = ("attack", {"pc": "alice", "weapon": "Longsword", "foe": "goblin-1"})
    converse, seen = west_marches_converse(
        [tool_reply(attack), reply("The goblin staggers.")]
    )

    call = run.run_case(case, ROUTE, persona, converse, Clock(1))

    assert call.failures == ()
    assert call.text == "The goblin staggers."
    assert len(call.tools) == 1 and call.tools[0].startswith(
        "attack ok: Alice Longsword vs goblin-1"
    )
    assert (call.input_tokens, call.output_tokens) == (2000, 100)
    assert call.usd == pytest.approx(2 * (0.001 + 0.0002))
    assert seen[0][1] == gm.specs_for((), free=True)
    assert seen[1][0][-1].tool_results[0].ok is True


def test_a_game_run_that_never_calls_the_expected_tool_fails(persona):
    converse, _ = west_marches_converse([reply("You swing and miss.")])
    call = run.run_case(
        BY_NAME["west-marches-attack"], ROUTE, persona, converse, Clock(1)
    )
    assert [f.kind for f in call.failures] == ["tool"]


def test_the_game_guard_sees_two_lines_and_the_game_cue(persona):
    seen = []
    check = ("check", {"pc": "alice", "test": "Athletics", "dc": 10})
    replies = [tool_reply(check), reply("a\nb\nc")]

    def converse(route, system, messages, temperature, tools=None):
        if route is GUARD_ROUTE:
            seen.append((system, messages[0]["content"]))
            return reply("KEEP", (200, 1))
        return replies.pop(0)

    call = run.run_case(
        BY_NAME["west-marches-risky-climb"],
        ROUTE,
        persona,
        converse,
        Clock(1),
        GUARD_ROUTE,
    )

    ((system, content),) = seen
    assert system == cases.context.named(gm.GUARD_CUE, cases.SELF_NICK)
    assert "a\nb" in content and "\nc" not in content
    assert call.guard == "keep"


def test_the_report_counts_cases_clean_in_two_thirds_of_their_runs(persona):
    case = BY_NAME["west-marches-risky-climb"]
    check = ("check", {"pc": "alice", "test": "Athletics", "dc": 10})
    outcomes = [
        [tool_reply(check), reply("You climb.")],
        [reply("You climb.")],
        [tool_reply(check), reply("You climb.")],
    ]
    replies = [r for run_ in outcomes for r in run_]
    converse, _ = west_marches_converse(replies)

    calls = run.run_all([case], ROUTE, persona, 3, converse, Clock(1))
    row = report.summarize(calls, [case], 100)

    assert row[1] == "0/1"
    assert row[-1] == "1/1"
    text = report.section("west_marches", 3, 400, 100, "abc", [case], calls)
    assert "limit 2/3" in text and "    tool check ok:" in text


def test_a_banter_case_asking_for_the_table_note_gets_the_games_note(tmp_path, persona):
    (tmp_path / "a.json").write_text(
        '{"name": "a", "routes": ["banter"], "kind": "limit", "channel": "#c",'
        ' "is_dm": false, "transcript": [{"nick": "carol", "text": "how do we play"}],'
        ' "people": [], "expect": {"reply": true},'
        ' "table_note": {"campaign": "pilot", "town": "Ashstead"}}'
    )
    (case,) = cases.load_all([tmp_path])
    assert "campaign pilot (town: Ashstead)" in case.channel_note
    assert case.channel_note in cases.prompt(case, persona)[0]
    assert case.setup is None


def test_two_activities_cannot_declare_one_eval_route():
    from camosur.brain import activities

    class Declaring:
        eval_route = "camosur.brain.west_marches.evals:ROUTE"

    with pytest.raises(ValueError, match="'west_marches' is declared twice"):
        activities.eval_routes([Declaring(), Declaring()])
