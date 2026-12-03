import pytest

from scripts import corpus


def raw(*rows):
    return "\n".join(rows) + "\n"


def context(count=corpus.CONTEXT_LINES):
    return [f"[10:00] <ctx> filler {n}" for n in range(count)]


def test_parse_raw_marks_system_lines_and_keeps_every_index():
    lines = corpus.parse_raw(
        raw("[10:00] <ann> hi bob", "[10:01] === bob has joined #x", "[10:02] <bob> yo")
    )
    assert [line.nick for line in lines] == ["ann", None, "bob"]
    assert lines[0].text == "hi bob"
    assert lines[2].seconds - lines[0].seconds == 120


def test_parse_raw_rolls_over_midnight():
    lines = corpus.parse_raw(raw("[23:59] <ann> a", "[00:01] <bob> b"))
    assert lines[1].seconds - lines[0].seconds == 120


def test_parse_raw_keeps_indices_on_odd_separators():
    assert len(corpus.parse_raw(raw("[10:00] <ann> a\x0bb", "[10:00] <bob> c"))) == 2


def test_parse_links_reads_parent_then_child():
    assert corpus.parse_links("998 1004 -\n1002 1002 -\n") == [
        (998, 1004),
        (1002, 1002),
    ]


def test_linked_pairs_skips_context_self_links_and_system_children():
    rows = [*context(), "[10:01] <ann> a", "[10:03] <bob> b", "[10:04] === x quit"]
    lines = corpus.parse_raw(raw(*rows))
    first = corpus.CONTEXT_LINES
    links = [
        (first, first + 1),
        (5, 900),
        (first, first),
        (first + 1, first + 2),
        (first - 1, first),
    ]
    assert corpus.linked_pairs(lines, links) == [
        corpus.Pair(120, 1),
        corpus.Pair(60, 1),
    ]


def test_linked_pairs_gap_spans_midnight():
    rows = [*context(), "[23:59] <ann> a", "[00:02] <bob> b"]
    lines = corpus.parse_raw(raw(*rows))
    first = corpus.CONTEXT_LINES
    assert corpus.linked_pairs(lines, [(first, first + 1)]) == [corpus.Pair(180, 1)]


@pytest.mark.parametrize(
    ("pct", "expected"), [(50, 5), (75, 8), (90, 9), (99, 10), (1, 1)]
)
def test_percentile_is_nearest_rank(pct, expected):
    assert corpus.percentile([10, 9, 8, 7, 6, 5, 4, 3, 2, 1], pct) == expected


def test_share_over_is_strict():
    assert corpus.share_over([1, 3, 4, 9], 3) == 50.0


def test_mentions_counts_recent_speakers_past_context_only():
    rows = [
        *context(),
        "[10:01] <ann> hello ctx",
        "[10:02] <bob> hi ann, you ctx",
        "[10:03] <cy> nobody here",
        "[10:04] <bob> bob talks to himself",
    ]
    assert corpus.mentions(corpus.parse_raw(raw(*rows))) == (2, 4)


def test_report_prints_attribution_once():
    pairs = [corpus.Pair(30, 1), corpus.Pair(90, 5), corpus.Pair(4000, 200)]
    report = corpus.format_report(pairs, 1, 2)
    assert report.count("CC-BY-4.0") == 1
    assert "links used: 3" in report
    assert "gap 60 s: 66.7%" in report
    assert "distance 100: 33.3%" in report
    assert "mention rate: 50.0% of 2 messages" in report
    assert report.isascii()
    assert max(len(row) for row in report.splitlines()) <= 40


def test_main_reports_a_missing_dir(tmp_path, capsys):
    assert corpus.main(["corpus", "--dir", str(tmp_path / "absent")]) == 1
    err = capsys.readouterr().err
    assert "not a directory" in err
    assert "create it and rerun" in err


def test_main_prints_the_report_from_extracted_data(tmp_path, capsys):
    data = tmp_path / corpus.COMMIT
    rows = [*context(), "[10:01] <ann> hi", "[10:02] <bob> ann: yo"]
    first = corpus.CONTEXT_LINES
    for split in corpus.SPLITS:
        (data / split).mkdir(parents=True)
    (data / "dev" / "a.raw.txt").write_text(raw(*rows))
    (data / "dev" / "a.annotation.txt").write_text(f"{first} {first + 1} -\n")
    for split in ("train", "test"):
        (data / split / "b.raw.txt").write_text(raw(*rows))
        (data / split / "b.annotation.txt").write_text(f"{first} {first + 1} -\n")
    assert corpus.main(["corpus", "--dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "links used: 3" in out
    assert "addressee accuracy: 3 lines" in out


def conversation(*rows):
    lines = corpus.parse_raw(raw(*context(), *rows))
    return lines, corpus.CONTEXT_LINES


def test_gold_addressee_is_the_parents_author_or_the_room():
    lines, first = conversation(
        "[10:01] <ann> hi",
        "[10:02] <bob> yo",
        "[10:03] <bob> and again",
        "[10:04] <ann> x",
    )
    links = [(first, first + 1), (first + 1, first + 2), (first + 3, first + 3)]
    assert corpus.gold_addressees(lines, links) == [
        (first + 1, "ann"),
        (first + 2, ""),
        (first + 3, ""),
    ]


def test_gold_addressee_skips_context_system_lines_and_later_parents():
    lines, first = conversation("[10:01] === ann joined", "[10:02] <bob> yo")
    links = [(first, first + 1), (first + 1, first), (5, first - 1), (first + 1, 9999)]
    assert corpus.gold_addressees(lines, links) == []


def test_events_keep_the_order_of_lines_in_one_minute():
    lines, first = conversation("[10:01] <ann> a", "[10:01] <bob> b", "[10:01] === x")
    events = [corpus.event_of(i, line) for i, line in enumerate(lines)]
    assert events[first]["sk"] < events[first + 1]["sk"]
    assert events[first]["source"] == "ann!u@h"
    assert events[first + 2] is None


def test_judge_predicts_a_named_nick_and_a_continued_exchange():
    lines, first = conversation(
        "[10:01] <ann> hello",
        "[10:01] <bob> ann: what's up",
        "[10:02] <bob> the game is on",
        "[10:03] <cy> nobody here",
    )
    links = [(first, first + 1), (first, first + 2), (first + 2, first + 3)]
    verdicts = corpus.judge(lines, links, corpus.PRIOR)
    assert verdicts == [
        corpus.Verdict("ann", "ann"),
        corpus.Verdict("ann", "ann"),
        corpus.Verdict("bob", ""),
    ]
    mentions_only = corpus.judge(lines, links, corpus.MENTIONS_ONLY)
    assert [v.predicted for v in mentions_only] == ["ann", "", ""]


def test_score_gives_precision_recall_and_the_room_share():
    verdicts = [
        corpus.Verdict("ann", "ann"),
        corpus.Verdict("ann", "bob"),
        corpus.Verdict("bob", ""),
        corpus.Verdict("", "ann"),
        corpus.Verdict("", ""),
    ]
    found = corpus.score(verdicts)
    assert found.precision == pytest.approx(100 / 3)
    assert found.recall == pytest.approx(100 / 3)
    assert found.room == 40.0


def test_score_of_nothing_is_zero():
    found = corpus.score([])
    assert (found.precision, found.recall, found.room) == (0.0, 0.0, 0.0)


def test_accuracy_report_is_narrow_ascii_with_both_rows():
    found = corpus.score([corpus.Verdict("ann", "ann"), corpus.Verdict("", "")])
    report = corpus.format_accuracy(found, found)
    assert "audience" in report
    assert "mentions only" in report
    assert report.isascii()
    assert max(len(row) for row in report.splitlines()) <= 40
