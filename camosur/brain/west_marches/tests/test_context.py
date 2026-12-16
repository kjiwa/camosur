from dataclasses import replace

import pytest
from margrave import actions, hexmap, sites
from margrave.tests.test_actions import KOBOLD, make, pc

from camosur.brain.limits import LIMITS
from camosur.brain.west_marches import context, gm
from camosur.brain.west_marches.commands import TEXT

HEARD = [
    {
        "sk": "EV#2026-11-21T04:03:00.000Z#3",
        "kind": "say",
        "source": "ada!u@h",
        "text": "I open the door",
        "self": False,
    }
]
TALK = [
    {
        "sk": "EV#2026-11-21T04:01:00.000Z#1",
        "kind": "say",
        "source": "bob!u@h",
        "text": "careful",
        "self": False,
    },
    {
        "sk": "EV#2026-11-21T04:02:00.000Z#2",
        "kind": "say",
        "source": "",
        "text": "The hall is dark.",
        "self": True,
    },
]


def build(board, persona):
    return context.build(persona, board, HEARD, TALK, "camosur")


def test_the_system_text_carries_the_voice_the_format_the_limits_and_the_rules(persona):
    system, _ = build(make(), persona)
    assert persona.voice.replace(persona.name, "camosur") in system
    assert persona.activity_prompt("west_marches") in system
    assert LIMITS in system
    assert context.RULES in system
    assert "State no numbers" in system


def test_the_message_holds_the_party_the_place_and_the_lines(persona):
    board = make(foes=(KOBOLD,))
    (message,) = build(board, persona)[1]
    text = message["content"]
    assert "Expedition 0001: find the tower" in text
    assert "ada plays Ada" not in text
    assert f"{board.pcs['ada'].name}, Fighter level 1, hp 12/12, AC 19" in text
    assert "carries Chain mail, Longsword" in text
    assert "the town hex, where the map begins" in text
    assert "Around: e unexplored, ne unexplored" in text
    assert "- kobold-1: Kobold hp 5/5, AC 12, attacks: Dagger, Sling" in text
    assert "<bob> careful\n<camosur> The hall is dark." in text
    assert text.endswith("Lines to answer:\n<ada> I open the door")


def test_a_hireling_is_marked_with_its_hirers_name_and_a_player_is_not(persona):
    party = {"ada": pc(name="Ada"), "hire:1": pc(name="Bram", hirer="ada")}
    board = make(pcs=party)
    opening = context.build_opening(persona, board, "Oakby", [])
    for _, (message,) in (build(board, persona), opening):
        text = message["content"]
        assert "- Bram, hireling of Ada, Fighter level 1, hp 12/12" in text
        assert "- Ada, Fighter level 1, hp 12/12" in text


def test_the_rules_have_the_gm_play_the_speakers_hirelings_outside_a_fight():
    assert "for their hirelings, whom you play outside a fight" in context.RULES
    assert "Never decide what a player's character does." in context.RULES


def test_rules_name_characters_by_name():
    assert "Call a player's character by name every time" in context.RULES
    assert "never by race or class" in context.RULES


def test_the_gm_is_told_of_no_roll_that_code_owns():
    offered = gm.specs_for((), free=True)
    texts = [context.RULES, *(s.description for s in offered)]
    for text in texts:
        for name in gm.CODE_ROLLED:
            assert name not in text
        assert "on its turn" not in text
    assert "Code rolls the foes' attacks and the death saves" in context.RULES
    assert "In a fight code acts for the hirelings" in context.RULES
    for spec in actions.SPECS:
        if spec.name in gm.CODE_ROLLED:
            assert "Code rolls" in spec.description


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("attack", {"weapon": "Longsword", "foe": "goblin-1"}),
        ("cast", {"spell": "Fire Bolt", "foes": ["goblin-1"]}),
    ],
)
def test_a_tool_that_refuses_a_hireling_in_a_fight_says_so(name, args):
    party = {"ada": pc(), "hire:1": pc(name="Bram", hirer="ada")}
    board = make(pcs=party, foes=(actions.spawn("Goblin", 1),))
    board = replace(board, actors=frozenset(party))
    _, made = actions.call(board, name, {"pc": "Bram", **args})
    assert "fights when the round ends" in made.line
    (spec,) = (s for s in actions.SPECS if s.name == name)
    assert "While foes stand a hireling is refused" in spec.description


def test_a_hex_the_party_has_entered_shows_its_terrain_feature_and_notes(persona):
    item = {**hexmap.hex_item(7, 1, 0, "2026-11-23", "0001"), "stage": 1}
    item = {**item, "terrain": "F", "feature": "ruins", "notes": ["a cold spring"]}
    board = make(here=(1, 0))
    board = replace(
        board, hexes={(1, 0): item, (2, 0): {**item, "terrain": "M", "notes": []}}
    )
    text = build(board, persona)[1][0]["content"]
    assert "at 1,0: forest, ruins; notes: a cold spring, ring 1 from town." in text
    assert "e mountains" in text


def test_a_site_hex_shows_the_site_name_and_its_stage(persona):
    spot = (-1, 1)
    item = {**hexmap.hex_item(7, *spot, "2026-11-23", "0001"), "stage": 2}
    board = replace(make(here=spot), hexes={spot: item})
    text = build(board, persona)[1][0]["content"]
    assert f"({sites.site(7, *spot).name}, stage 2/3)" in text


def test_the_place_line_says_which_way_town_lies(persona):
    board = make(here=(1, 0))
    board = replace(board, hexes={(1, 0): hexmap.hex_item(7, 1, 0, "2026-11-20", "1")})
    text = build(board, persona)[1][0]["content"]
    assert "Town: 1 hex w." in text
    assert "Town:" not in build(make(), persona)[1][0]["content"]


def test_a_character_shows_the_hit_dice_left(persona):
    board = make(pcs={"ada": replace(pc(), hit_dice=1)})
    text = build(board, persona)[1][0]["content"]
    assert "hit dice 1d10" in text


def test_the_rules_route_investigating_a_site_to_explore():
    assert "explore" in context.RULES


def test_the_rules_leave_travel_and_coordinates_to_code():
    assert "Code moves the party" in context.RULES
    assert "never move the party in the story" in context.RULES
    assert "State no coordinates" in context.RULES


def test_status_slots_and_results_show_when_there_are_any(persona):
    dying = pc(name="bob", hp=0, status="dying")
    wiz = pc("Wizard")
    board = make(pcs={"ada": wiz, "bob": dying}, foes=())
    board = replace(
        board, expedition=replace(board.expedition, log=("roll 1d4: 3 = 3",))
    )
    text = build(board, persona)[1][0]["content"]
    assert "spell slots 2" in text and "spells Fire Bolt" in text
    assert "dying, 0 death saves made and 0 failed" in text
    assert "Foes: none standing." in text
    assert "Results so far:\n- roll 1d4: 3 = 3" in text


def test_only_the_last_ten_results_are_shown(persona):
    board = make()
    log = tuple(f"result {n}" for n in range(15))
    board = replace(board, expedition=replace(board.expedition, log=log))
    text = build(board, persona)[1][0]["content"]
    assert "result 4\n" not in text and "result 5" in text and "result 14" in text
    assert context.LOG_LINES == 10


def test_the_game_prompt_has_no_life_notes_or_directives(persona):
    system, messages = build(make(), persona)
    assert "life note" not in system + messages[0]["content"]
    assert "standing instruction" not in system + messages[0]["content"]
    assert hexmap.TOWN_HEX == (0, 0)


def talk_event(n, source, text, own=False):
    return {
        "sk": f"EV#2026-11-21T04:0{n}:00.000Z#{n}",
        "kind": "say",
        "source": source,
        "text": text,
        "self": own,
    }


def test_a_gm_line_after_the_first_heard_line_reads_before_it_in_the_table_talk(
    persona,
):
    earlier = talk_event(1, "bob!u@h", "careful")
    heard = talk_event(2, "ada!u@h", "I open the door")
    other = talk_event(3, "bob!u@h", "wait for me")
    gm = talk_event(4, "", "The hall is dark.", own=True)

    _, (message,) = context.build(
        persona, make(), [heard], [earlier, heard, other, gm], "camosur"
    )

    block = message["content"].split("Table talk:\n")[1].split("\n\n")[0]
    assert (
        block.index("careful")
        < block.index("The hall is dark.")
        < block.index("I open the door")
        < block.index("wait for me")
    )


def test_max_context_tokens_trims_oldest_table_talk_while_keeping_heard(persona):
    board = make()
    many = [
        {
            "sk": f"EV#2026-11-21T03:{i:02d}:00.000Z#{i}",
            "kind": "say",
            "source": "bob!u@h",
            "text": f"talk{i:02d} " + "y" * 60,
        }
        for i in range(10)
    ]
    system, full = context.build(persona, board, HEARD, many, "camosur")
    full_tokens = (len(system) + len(full[0]["content"])) // 3
    _, capped = context.build(
        persona, board, HEARD, many, "camosur", max_context_tokens=full_tokens - 60
    )
    assert "talk00 " not in capped[0]["content"]
    assert "talk09 " in capped[0]["content"]
    assert "I open the door" in capped[0]["content"]


def test_gm_prompts_include_identity_and_west_marches_but_exclude_chat_style(persona):
    prompts = [
        context.build(persona, make(), HEARD, TALK, "camosur")[0],
        context.build_opening(persona, make(), "Oakhaven", ["wolves"])[0],
    ]
    for system in prompts:
        assert persona.voice.partition(". ")[2] in system
        assert f"About you: {persona.background}" in system
        assert "Never write:" in system
        assert persona.never[0] in system
        assert persona.activity_prompt("west_marches") in system
        for excluded in (
            "Interests:",
            "Typing:",
            "Sample lines:",
            persona.interests[0],
            persona.typing,
            persona.samples[0],
        ):
            assert excluded not in system


def test_no_gm_prompt_or_table_line_carries_a_dnd_placeholder(persona):
    from margrave import expedition

    from camosur.brain.west_marches import guide

    board = make()
    opening = context.build_opening(persona, board, "Oakhaven", ["wolves"])
    turn = context.build(persona, board, HEARD, TALK, "camosur")
    exp = expedition.propose("0001", "ada", "find the tower", [], policy=TEXT)
    texts = [
        opening[0],
        opening[1][0]["content"],
        turn[0],
        turn[1][0]["content"],
        *guide.expedition_started(exp, "Oakhaven"),
    ]
    for text in texts:
        assert "!dnd <" not in text


def test_a_contract_expedition_tells_the_gm_where_its_target_lies_and_what_it_pays(
    persona,
):
    board = make(target=(-1, 1))
    _, messages = context.build(persona, board, HEARD, TALK, "camosur")
    text = messages[0]["content"]
    assert "Contract target: Hollow Shrine at -1,1, 1 hex sw, bounty 200 xp" in text
    _, opening = context.build_opening(persona, board, "Oakhaven", [])
    assert "Contract target: Hollow Shrine at -1,1" in opening[0]["content"]


def test_an_expedition_without_a_contract_has_no_target_line(persona):
    _, messages = context.build(persona, make(), HEARD, TALK, "camosur")
    assert "Contract target" not in messages[0]["content"]


def test_the_opening_introduces_a_contract_only_when_there_is_one(persona):
    def task(board):
        return context.build_opening(persona, board, "Oakhaven", [])[1][0]["content"]

    with_contract = task(make(target=(-1, 1)))
    assert "Introduce the contract as a game master would" in with_contract
    assert f"up to {context.OPENING_LINES} short lines" in with_contract
    assert "Introduce the contract" not in task(make())


def test_the_gm_writes_two_short_lines_and_leaves_rolls_and_numbers_to_the_code(
    persona,
):
    assert context.MAX_LINES == 2
    system, _ = build(make(), persona)
    assert "at most 2 short lines" in system
    assert "prints every roll, damage number and HP total" in system
    assert "never ask a player to roll" in system
    assert "what to roll" not in system
    _, (opening,) = context.build_opening(persona, make(), "Oakby", [])
    assert f"up to {context.OPENING_LINES} short lines" in opening["content"]


def test_what_code_did_this_turn_heads_the_message_and_is_not_to_be_redone(persona):
    _, (message,) = context.build(
        persona,
        make(),
        HEARD,
        TALK,
        "camosur",
        done=["Result: moved sw to -1,2 (a ridge)"],
    )
    text = message["content"]
    assert "Done by code this turn, before you answer:" in text
    assert "- Result: moved sw to -1,2 (a ridge)" in text
    assert "do not repeat or retry it" in text
    assert text.index("Done by code") < text.index("Table talk:")
    assert "Done by code" not in build(make(), persona)[1][0]["content"]


def test_the_rules_say_what_code_did_is_done_and_a_refusal_is_not_restated():
    assert "never restate a refusal" in context.RULES


def test_a_turn_code_resolved_shows_no_earlier_results(persona):
    table = make()
    table = replace(
        table, expedition=replace(table.expedition, log=("an earlier miss",))
    )

    _, (told,) = context.build(persona, table, HEARD, TALK, "camosur", done=["a hit"])
    _, (asked,) = context.build(persona, table, HEARD, TALK, "camosur")

    assert "an earlier miss" not in told["content"]
    assert "Earlier turns are over" in told["content"]
    assert "an earlier miss" in asked["content"]

    _, (mixed,) = context.build(
        persona, table, HEARD, TALK, "camosur", done=["a hit"], playing=True
    )
    assert "an earlier miss" in mixed["content"]
    assert "Earlier turns are over" not in mixed["content"]
