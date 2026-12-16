import itertools
from decimal import Decimal

from camosur.brain.reflect import stats
from camosur.shared.keys import iso

BASE = 1_800_000_000.0
NICKS = {"alice": "alice", "bob": "bob"}
HANDLES = {"alice!u@h": "alice", "bob!u@h": "bob"}


SEQ = itertools.count(1)


def line(source, text, at=0):
    sk = f"EV#{iso(BASE + at)}#{next(SEQ):06d}"
    return {"sk": sk, "kind": "say", "source": source, "text": text}


def day(events, nicks=NICKS):
    return stats.day(events, HANDLES.get, nicks, lambda nick, sk: True)


def test_lines_and_addressing_others():
    got = day(
        [
            line("alice!u@h", "bob: look at this", 0),
            line("alice!u@h", "anyone around?", 5),
            line("bob!u@h", "yes", 10),
        ]
    )

    assert got["alice"]["lines"] == 2
    assert got["alice"]["addressed_others"] == 1
    assert got["bob"]["lines"] == 1
    assert got["bob"]["addressed_others"] == 0


def test_a_mention_is_answered_only_within_the_thread_window_by_the_named_person():
    got = day(
        [
            line("alice!u@h", "bob: ping", 0),
            line("bob!u@h", "pong", 599),
            line("alice!u@h", "bob: again", 1000),
            line("bob!u@h", "late", 1000 + 841),
            line("alice!u@h", "bob: third", 3000),
            line("carol!u@h", "bob will not see this", 3001),
        ]
    )

    assert got["bob"]["mentions"] == 4
    assert got["bob"]["answered_mentions"] == 1
    assert got["alice"]["mentions"] == 0


def test_bot_mentions_count_and_audience_decides_answers():
    events = [
        {
            **line("camosur!~c@h", "bob: what do you think?", 0),
            "self": True,
            "reply_to": "bob",
        },
        line("bob!u@h", "sounds good", 1500),
        line("carol!u@h", "anyone around?", 1800),
        line("alice!u@h", "bob: ping", 2000),
        line("bob!u@h", "carol: hey", 2005),
        line("alice!u@h", "bob: still there?", 3000),
        line("bob!u@h", "yep", 3005),
    ]
    got = stats.day(
        events, HANDLES.get, NICKS, lambda nick, sk: True, bot_nicks=("camosur",)
    )

    assert got["bob"]["mentions"] == 3
    assert got["bob"]["answered_mentions"] == 2


def test_bot_line_breaks_longest_run():
    events = [
        line("alice!u@h", "one", 0),
        line("alice!u@h", "two", 1),
        {**line("camosur!~c@h", "hi", 2), "self": True},
        line("alice!u@h", "three", 3),
    ]
    got = stats.day(
        events, HANDLES.get, NICKS, lambda nick, sk: True, bot_nicks=("camosur",)
    )
    assert got["alice"]["longest_run"] == 2


def test_naming_yourself_is_not_a_mention():
    got = day([line("bob!u@h", "bob here", 0)])

    assert got["bob"]["mentions"] == 0


def test_longest_run_is_broken_by_another_speaker_including_unresolved_ones():
    got = day(
        [
            line("alice!u@h", "one", 0),
            line("alice!u@h", "two", 1),
            line("alice!u@h", "three", 2),
            line("carol!u@h", "hm", 3),
            line("alice!u@h", "four", 4),
            line("bob!u@h", "ok", 5),
        ]
    )

    assert got["alice"]["longest_run"] == 3
    assert got["bob"]["longest_run"] == 1


def test_speakers_without_a_handle_get_no_counts():
    assert set(day([line("carol!u@h", "hi")])) == {"alice", "bob"}
    assert day([line("carol!u@h", "hi")])["alice"]["lines"] == 0


def counts(lines=0, mentions=0, answered=0, run=0):
    return {
        "lines": lines,
        "mentions": mentions,
        "answered_mentions": answered,
        "longest_run": run,
    }


def test_summary_needs_twenty_lines():
    assert stats.summary([counts(lines=19)]) is None
    assert stats.summary([counts(lines=10), counts(lines=10)]) == "20 lines (14 d)"


def test_summary_reports_the_answer_rate_over_the_window():
    days = [counts(lines=15, mentions=6, answered=1), counts(lines=15, mentions=4)]

    assert stats.summary(days) == "30 lines, answers about 1 in 10 mentions (14 d)"


def test_summary_phrases_for_extreme_answer_rates_and_runs():
    never = stats.summary([counts(lines=30, mentions=10)])
    most = stats.summary([counts(lines=30, mentions=10, answered=8, run=7)])
    few = stats.summary([counts(lines=30, mentions=9, answered=0)])

    assert never == "30 lines, never answers mentions (14 d)"
    assert most == "30 lines, answers most mentions, runs of up to 7 lines (14 d)"
    assert few == "30 lines (14 d)"


def test_summary_reads_decimal_counts_from_the_table():
    row = {
        "lines": Decimal(25),
        "mentions": Decimal(10),
        "answered_mentions": Decimal(2),
    }

    assert stats.summary([row]) == "25 lines, answers about 1 in 5 mentions (14 d)"
