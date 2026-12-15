import random
import re
from zoneinfo import ZoneInfo

import pytest

from camosur.brain import outbox
from camosur.brain.context import render_transcript
from camosur.brain.outbox import Line
from camosur.shared.events import ACT, SAY
from camosur.shared.keys import iso


def test_parse_reply_cases():
    assert outbox.parse_reply("") == []
    assert outbox.parse_reply("  \n ") == []
    assert outbox.parse_reply("(silence)") == []
    assert outbox.parse_reply("hello") == [Line("say", "hello")]
    assert outbox.parse_reply("a\n\nb\nc") == [
        Line("say", "a"),
        Line("say", "b"),
    ]


@pytest.mark.parametrize(
    "text",
    ["/me waves", "/ME waves", "/me", "*waves*", "*nods, half-listening*"],
)
def test_narration_never_becomes_a_line(text):
    assert outbox.parse_reply(text) == []
    assert outbox.parse_reply(f"{text}\nhello") == [Line("say", "hello")]


def test_a_star_correction_or_a_lone_star_is_a_message():
    assert outbox.parse_reply("*their") == [Line("say", "*their")]
    assert outbox.parse_reply("**") == [Line("say", "**")]


@pytest.mark.parametrize("marker", ["(silence)", "(Silence)", " (SILENCE) \n\n"])
def test_the_marker_alone_is_silence(marker):
    assert outbox.parse_reply(marker) == []


def test_the_marker_among_real_lines_is_not_silence():
    assert outbox.parse_reply("(silence)\nhello") == [Line("say", "hello")]
    assert outbox.parse_reply("hello\n(silence)") == [Line("say", "hello")]


def test_delays_are_monotonic_and_include_read_and_type_time():
    lines = [Line("say", "x" * 60), Line("say", "y" * 30)]
    times = outbox.delays("r" * 250, lines, random.Random(3), outbox.CHAT_PACE)
    assert times == sorted(times)
    assert times[0] >= 2 + 10 + 10
    assert times[1] - times[0] == 30 / 6


def test_chat_pace_keeps_the_numbers_chat_always_had():
    assert outbox.CHAT_PACE == outbox.Pace((2, 8), 25, 6, True)


def test_every_command_step_is_the_one_in_outbox():
    import camosur.brain.activities  # noqa: F401 - breaks the help import cycle
    from camosur.brain.help import activity as help_activity
    from camosur.brain.turn import owner
    from camosur.brain.west_marches import post

    for module in (owner, help_activity, post):
        assert module.COMMAND_STEP is outbox.COMMAND_STEP


def test_delays_cap_each_line():
    lines = [Line("say", "x" * 5000), Line("say", "y" * 5000)]
    times = outbox.delays("r" * 9000, lines, random.Random(3), outbox.CHAT_PACE)
    assert times == [90, 180]


def test_delays_for_no_lines():
    assert outbox.delays("hi", [], random.Random(1), outbox.CHAT_PACE) == []


def test_pace_leaves_times_alone_under_the_allowance():
    assert outbox.pace([5.0, 9.0], 0, 10) == [5.0, 9.0]
    assert outbox.pace([5.0, 9.0], 8, 10) == [5.0, 9.0]


def test_pace_delays_without_dropping():
    times = [5.0, 9.0, 12.0]
    paced = outbox.pace(times, 9, 10)
    assert len(paced) == 3
    assert paced[0] == 5.0
    assert paced[1] == 9.0 + 360
    assert paced[2] == 12.0 + 720
    assert all(p >= t for p, t in zip(paced, times, strict=True))
    assert paced == sorted(paced)


def test_pace_when_the_hour_is_full():
    paced = outbox.pace([1.0, 2.0], 10, 10)
    assert paced == [1.0 + 360, 2.0 + 720]


def test_items_have_sortable_unique_sk_and_fields():
    lines = [Line("say", "hi"), Line("act", "waves")]
    built = outbox.items("efnet", "##chan", lines, [3.0, 7.5], 1_800_000_000.0)
    assert [i["kind"] for i in built] == ["say", "act"]
    assert [i["text"] for i in built] == ["hi", "waves"]
    assert all(i["target"] == "##chan" and i["network"] == "efnet" for i in built)
    for item, offset in zip(built, [3.0, 7.5], strict=True):
        stamp, _, ident = item["sk"].partition("#")
        assert stamp == iso(1_800_000_000.0 + offset)
        assert re.fullmatch(r"[0-9a-f]{32}", ident)
    assert built[0]["sk"] < built[1]["sk"]
    assert (
        outbox.items("efnet", "##c", lines[:1], [1.0], 0.0)[0]["sk"]
        != (outbox.items("efnet", "##c", lines[:1], [1.0], 0.0)[0]["sk"])
    )


def test_parse_reply_strips_echoed_speaker_tag():
    assert outbox.parse_reply("<camosur> hello") == [Line("say", "hello")]
    assert outbox.parse_reply("<camosur> /me waves") == []
    assert outbox.parse_reply("<camosur> (silence)") == []


def test_parse_reply_drops_lines_empty_after_tag_strip():
    assert outbox.parse_reply("<camosur>\nhello") == [Line("say", "hello")]
    assert outbox.parse_reply("<camosur> ") == []


def test_parse_reply_keeps_angle_bracket_text_that_is_not_a_speaker_tag():
    assert outbox.parse_reply("<3 love it") == [Line("say", "<3 love it")]
    assert outbox.parse_reply("<https://x.example> is down") == [
        Line("say", "<https://x.example> is down")
    ]


def test_parse_reply_caps_lines_after_stripping():
    text = "<camosur>\na\nb\nc"
    assert outbox.parse_reply(text) == [Line("say", "a"), Line("say", "b")]


@pytest.mark.parametrize(
    "text", ["sorry (silence)", "(silence) - glad you got it", "a\nb (Silence)"]
)
def test_a_line_containing_the_marker_is_never_sent(text):
    assert all("silence" not in x.text for x in outbox.parse_reply(text))


def test_marker_lines_are_dropped_and_a_reply_left_empty_is_silent():
    assert outbox.parse_reply("sorry (silence)") == []
    assert outbox.parse_reply("hello\nsorry (silence)") == [Line("say", "hello")]


def test_emphasis_inside_a_line_is_not_narration():
    assert outbox.parse_reply("that is *really* good") == [
        Line("say", "that is *really* good")
    ]
    assert outbox.parse_reply("*sigh* fine *sigh*") == [
        Line("say", "*sigh* fine *sigh*")
    ]
    assert outbox.parse_reply("*this* is it") == [Line("say", "*this* is it")]


@pytest.mark.parametrize("tz", [None, ZoneInfo("America/Los_Angeles")])
@pytest.mark.parametrize(
    ("kind", "wanted"), [(SAY, [Line("say", "hi there")]), (ACT, [])]
)
def test_the_parser_inverts_every_prefix_the_transcript_writes(tz, kind, wanted):
    event = {
        "kind": kind,
        "self": True,
        "source": "camosur!bot@host",
        "text": "hi there" if kind == SAY else "waves",
        "sk": "EVENT#2026-11-20T11:09:00+00:00#1",
    }

    rendered = render_transcript([event], "camosur", tz=tz)

    assert outbox.parse_reply(rendered) == wanted


@pytest.mark.parametrize("text", ["<3 you", "<https://example.com> neat", "12:30 pub?"])
def test_a_lead_that_is_not_a_speaker_tag_stays_a_message(text):
    assert not outbox.echoed(text)
    assert outbox.parse_reply(text) == [Line("say", text)]


def test_parse_reply_unwraps_inline_known_nicks_only():
    nicks = ("daVE|", "alice", "camosur")
    assert outbox.parse_reply(
        "What would you like to roll for, <daVE|>?", nicks=nicks
    ) == [Line("say", "What would you like to roll for, daVE|?")]
    assert outbox.parse_reply(
        "<camosur> hey <dave|>, ask <alice> and <3 <https://x.example>",
        nicks=nicks,
    ) == [
        Line(
            "say",
            "hey daVE|, ask alice and <3 <https://x.example>",
        )
    ]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<response>hello there</response>", [Line("say", "hello there")]),
        ("hello there</response>", [Line("say", "hello there")]),
        ("<reply>\nline one\n</reply>", [Line("say", "line one")]),
        ("14:22 <camosur> hello", [Line("say", "hello")]),
        ("14:22 <other_nick> hi", [Line("say", "hi")]),
        ("hp < 5 and ac > 10", [Line("say", "hp < 5 and ac > 10")]),
    ],
)
def test_parse_reply_strips_xml_tags_and_clock_echoes(raw, expected):
    assert outbox.parse_reply(raw) == expected


def test_nicks_in_extracts_human_nicks_only():
    from camosur.brain.lines import nicks_in

    events = [
        {"kind": "say", "source": "daVE|!u@h", "text": "hi"},
        {"kind": "act", "source": "alice!u@h", "text": "waves"},
        {"kind": "JOIN", "source": "bob!u@h"},
        {"kind": "say", "source": "", "text": "self", "self": True},
    ]
    assert nicks_in(events) == {"daVE|", "alice"}


def test_items_carries_reply_to_when_set():
    lines = [Line("say", "hi")]
    with_reply = outbox.items("efnet", "#c", lines, [1.0], 0.0, reply_to="frank")
    without_reply = outbox.items("efnet", "#c", lines, [1.0], 0.0)
    assert with_reply[0]["reply_to"] == "frank"
    assert "reply_to" not in without_reply[0]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Grace: hey DAVE|", "grace: hey daVE|"),
        ("Ask <dave|> about it", "Ask daVE| about it"),
        ("Grace's rig is fast", "grace's rig is fast"),
        ("Grace2 and my_grace stay", "Grace2 and my_grace stay"),
        ("https://example.com/Grace/status", "https://example.com/Grace/status"),
    ],
)
def test_parse_reply_restores_canonical_nick_case(raw, expected):
    nicks = ("grace", "daVE|", "camosur")
    assert outbox.parse_reply(raw, nicks=nicks) == [Line("say", expected)]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("</daVE|>", []),
        ("The door opens.</daVE|>", [Line("say", "The door opens.")]),
        ("<zed|>The door opens.</zed|>", [Line("say", "The door opens.")]),
        (
            "- The door opens.\n- It is dark.",
            [Line("say", "The door opens."), Line("say", "It is dark.")],
        ),
        ("* hp: 5\n* ac: 12", [Line("say", "hp: 5"), Line("say", "ac: 12")]),
        (
            "1. The door opens.\n12. It is dark.",
            [Line("say", "The door opens."), Line("say", "It is dark.")],
        ),
        (
            "1990. that was the year it came out",
            [Line("say", "1990. that was the year it came out")],
        ),
        ("- 5 outside right now", [Line("say", "- 5 outside right now")]),
        ("* hp: 5", [Line("say", "* hp: 5")]),
        (
            "- see you\nthat was fun",
            [Line("say", "- see you"), Line("say", "that was fun")],
        ),
        ("---", []),
        ("***", []),
        ("___", []),
        ("* * *", []),
        (
            "The door opens.\n---\nIt is dark.",
            [Line("say", "The door opens."), Line("say", "It is dark.")],
        ),
        ("camosur: The door opens.", [Line("say", "The door opens.")]),
        ("Camosur:  The door opens.", [Line("say", "The door opens.")]),
        (
            "- camosur: The door opens.\n- It is dark.",
            [Line("say", "The door opens."), Line("say", "It is dark.")],
        ),
        ("camosur, the door opens.", [Line("say", "camosur, the door opens.")]),
        ("camosurs: the door opens.", [Line("say", "camosurs: the door opens.")]),
    ],
)
def test_no_line_leaves_parse_reply_carrying_scaffolding(raw, expected):
    assert outbox.parse_reply(raw, nicks=("daVE|",), self_nick="camosur") == expected


@pytest.mark.parametrize(
    "text",
    [
        "<3",
        "I <3 this door",
        "a < b",
        "hp < 5 and ac > 10",
        "-5 hp",
        "2.5 gold",
        "a - b",
        "*their",
        "**",
        "--",
    ],
)
def test_legitimate_text_survives_the_scaffolding_strip(text):
    assert outbox.parse_reply(text, self_nick="camosur") == [Line("say", text)]


def test_a_bullet_never_turns_dropped_narration_into_a_sent_line():
    assert outbox.parse_reply("* camosur waves", self_nick="camosur") == []
    assert outbox.parse_reply("* The door creaks open.") == []
    assert outbox.parse_reply("* camosur waves\n- hello") == [Line("say", "hello")]


def test_narration_kept_when_allowed_is_not_unbulleted():
    assert outbox.parse_reply("* camosur waves", narration=True) == [
        Line("say", "* camosur waves")
    ]


@pytest.mark.parametrize(
    "echo", ["!dnd move se", "`!dnd explore`", "!slap alice", "!8ball rain"]
)
def test_a_model_line_that_is_a_command_is_never_said(echo):
    lines = outbox.parse_reply(f"{echo}\nThe mud holds.\nBirds scatter.", 2)

    assert [line.text for line in lines] == ["The mud holds.", "Birds scatter."]


def test_an_exclamation_is_still_said():
    assert [line.text for line in outbox.parse_reply("!!! run")] == ["!!! run"]


def test_a_dropped_pattern_is_matched_past_scaffolding_and_before_the_limit():
    text = "<camosur> Result: one\ncamosur: Result: two\nThe mud holds."

    lines = outbox.parse_reply(text, 1, self_nick="camosur", drop=re.compile("Result:"))

    assert [line.text for line in lines] == ["The mud holds."]
