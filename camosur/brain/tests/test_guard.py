import pytest

from camosur.brain import context, guard, llm
from camosur.brain.biography import Fact
from camosur.brain.chat.reply import FAREWELL_CUE

TRANSCRIPT = [
    {"kind": "say", "source": "carol!u@h", "text": f"line {i}", "self": False}
    for i in range(12)
]
PEOPLE = [
    context.Person(
        nick="carol",
        attitude="",
        directives=[],
        style=["long solo runs"],
        life=["training for a pottery fair"],
        followups=["ask how the pottery is"],
    )
]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("KEEP", guard.Verdict(True, "")),
        ("keep", guard.Verdict(True, "")),
        (" Keep.", guard.Verdict(True, "")),
        ("KEEP\nbecause", guard.Verdict(True, "")),
        ("DROP", guard.Verdict(False, "")),
        (
            "DROP: jokes about a person's job search",
            guard.Verdict(False, "jokes about a person's job search"),
        ),
        ("drop - mom joke", guard.Verdict(False, "mom joke")),
        ("", guard.Verdict(False, "")),
        ("KEEPING it real", guard.Verdict(False, "")),
        ("do not KEEP", guard.Verdict(False, "")),
        ("maybe", guard.Verdict(False, "")),
    ],
)
def test_parse_verdict_and_verdict(text, expected):
    assert guard.parse_verdict(text) == expected
    assert guard.verdict(text) is expected.keep


def test_prompt_carries_draft_notes_followups_and_the_last_ten_lines():
    system, messages = guard.prompt(
        ["how is the pottery", "and work"], PEOPLE, TRANSCRIPT, "camosur"
    )

    (message,) = messages
    content = message["content"]
    assert system == context.named(guard.PROMPT, "camosur")
    assert "how is the pottery\nand work" in content
    assert "carol, life note: training for a pottery fair" in content
    assert "carol, check in on: ask how the pottery is" in content
    assert "<carol> line 2" in content and "<carol> line 1\n" not in content
    assert "long solo runs" not in content


def test_prompt_carries_the_moments_and_facts_the_writer_was_given():
    moment = context.Moment("called every soup a stew, as a bit", "2026-11-18")
    people = [PEOPLE[0]._replace(moments=(moment,))]
    facts = [Fact(1, "about", "one younger brother", "2026-11-09", "", "said")]

    _, messages = guard.prompt(
        ["stew again"], people, TRANSCRIPT, "camosur", facts=facts
    )

    content = messages[0]["content"]
    assert (
        "carol, running joke or shared history with camosur, fine to call back to: "
        "called every soup a stew, as a bit"
    ) in content
    assert (
        "What the writer was told about camosur's own life:\n- one younger brother"
        in content
    )


def test_prompt_with_only_facts_has_no_people_section():
    facts = [Fact(1, "about", "one younger brother", "2026-11-09", "", "said")]

    _, messages = guard.prompt(["hi"], [], TRANSCRIPT, "camosur", facts=facts)

    assert "about these people" not in messages[0]["content"]
    assert "- one younger brother" in messages[0]["content"]


def test_prompt_without_notes_has_no_notes_section():
    _, messages = guard.prompt(["hi"], [], TRANSCRIPT, "camosur")

    assert "writer was told" not in messages[0]["content"]


def test_guard_decides_at_temperature_zero():
    assert guard.TEMPERATURE == 0.0


def test_drop_rules_are_about_another_person_and_the_own_background_is_kept():
    drop, keep = guard.PROMPT.split("KEEP everything else")
    assert "another person's health" in drop
    assert "someone's health" not in drop
    assert "camosur's own" in context.named(keep, "camosur")


def test_prompt_names_the_configured_nick():
    system, _ = guard.prompt(["hi"], [], TRANSCRIPT, "carol")

    assert "from carol," in system and "camosur" not in system


def test_the_farewell_cue_shares_the_real_life_rules_and_drops_repeat_goodbyes():
    assert guard.REAL_LIFE in FAREWELL_CUE
    assert "second goodbye" in FAREWELL_CUE
    system, _ = guard.prompt(["bye"], [], TRANSCRIPT, "camosur", FAREWELL_CUE)
    assert system == context.named(FAREWELL_CUE, "camosur")


def test_prompt_keeps_the_answered_line_outside_the_window():
    answered = {"kind": "say", "source": "bob!u@h", "text": "!weather 73834"}

    _, messages = guard.prompt(
        ["7C and clear"], [], [answered, *TRANSCRIPT], "camosur", answered=answered
    )

    assert "<bob> !weather 73834" in messages[0]["content"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("YES", True),
        ("yes", True),
        (" Yes.", True),
        ("YES\nbecause", True),
        ("NO", False),
        ("YESTERDAY", False),
        ("do not say YES", False),
        ("", False),
    ],
)
def test_only_a_reply_starting_with_yes_is_told_to_stop(text, expected):
    assert guard.told(text) is expected


def test_the_stop_prompt_names_the_nick_and_ends_on_the_newest_line():
    system, messages = guard.stop_prompt(TRANSCRIPT, TRANSCRIPT[3], "camosur")
    content = messages[0]["content"]

    assert "camosur" in system
    assert "{nick}" not in system
    assert content.index("line 11") < content.index("Newest line")
    assert content.rstrip().endswith("YES or NO?")
    assert content.count("line 0") == 0
    assert "line 3" in content.split("Newest line", 1)[1]


def _reply(text):
    return llm.Reply(text, 5, 1, "end_turn", (), text)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [(_reply("YES"), True), (_reply("NO"), False), (None, False)],
)
def test_told_to_stop_is_true_only_for_a_yes(monkeypatch, answer, expected):
    monkeypatch.setattr(guard, "ask", lambda *args: answer)

    assert (
        guard.told_to_stop(None, None, None, None, TRANSCRIPT, TRANSCRIPT[0], "c")
        is expected
    )


def test_told_to_stop_is_false_when_the_call_fails(monkeypatch):
    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(guard, "ask", broken)

    assert not guard.told_to_stop(
        None, None, None, None, TRANSCRIPT, TRANSCRIPT[0], "c"
    )
