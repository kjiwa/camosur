import logging

import pytest

from camosur.brain import appraise, llm
from camosur.brain.regard import EVIDENCE

TRANSCRIPT = [
    {"kind": "say", "source": f"{nick}!u@h", "text": f"line {i}", "self": False}
    for i, nick in enumerate(["ada", "bob"] * 6)
]


def _reply(text):
    return llm.Reply(text, 5, 1, "end_turn", (), text)


def test_the_verdicts_are_the_evidence_kinds_in_the_prompt_order():
    assert set(appraise.KINDS) == set(EVIDENCE)
    positions = [appraise.PROMPT.index(f"\n{kind}:") for kind in appraise.KINDS]
    assert positions == sorted(positions)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("putdown", "putdown"),
        ("STOP", "stop"),
        (" Sorry.", "sorry"),
        ("warm\nbecause", "warm"),
        ("talk", "talk"),
        ("stopping", None),
        ("do not say stop", None),
        ("maybe", None),
        ("", None),
    ],
)
def test_parse_takes_a_leading_verdict_word(text, expected):
    assert appraise.parse(text) == expected


def test_prompt_names_the_nick_and_ends_on_the_speakers_lines():
    lines = [TRANSCRIPT[3], TRANSCRIPT[5]]

    system, messages = appraise.prompt(TRANSCRIPT, lines, "bob", "carol")
    content = messages[0]["content"]

    assert "carol" in system and "{nick}" not in system
    assert content.index("line 11") < content.index("Lines from bob")
    assert content.count("line 0") == 0
    tail = content.split("Lines from bob", 1)[1]
    assert "line 3" in tail and "line 5" in tail
    assert content.rstrip().endswith("Verdict?")


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (_reply("stop"), "stop"),
        (_reply("talk"), "talk"),
        (_reply("unclear"), None),
        (None, None),
    ],
)
def test_appraise_is_the_parsed_verdict_or_none(monkeypatch, caplog, answer, expected):
    monkeypatch.setattr(appraise.guard, "ask", lambda *args: answer)

    got = appraise.appraise(
        None, None, None, None, TRANSCRIPT, TRANSCRIPT[:1], "ada", "c"
    )

    assert got == expected
    assert (f"appraise verdict={expected}" in caplog.text) == (expected is not None)


def test_appraise_is_none_and_logs_when_the_call_fails(monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(appraise.guard, "ask", broken)

    got = appraise.appraise(
        None, None, None, None, TRANSCRIPT, TRANSCRIPT[:1], "ada", "c"
    )

    assert got is None
    assert "appraise_call result=error" in caplog.text
    assert caplog.records[-1].levelno == logging.WARNING
