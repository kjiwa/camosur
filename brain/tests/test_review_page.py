import re

from brain.review import page
from brain.review.properties import LABELS, TALKED_OVER
from brain.tests.review_support import ADA, document, finding, own, say


def run_document(run="2026-12-14", rate=1.5, bot_lines=40, **fields):
    items = fields.pop("findings", [])
    doc = document(items, run=run, bot_lines=bot_lines)
    doc["channels"]["efnet/#lobby"]["share"] = {
        "bot": 0.09,
        "median": 0.05,
        "low": 0.03,
        "high": 0.07,
        "people": 6,
    }
    doc["rates"] = {TALKED_OVER: rate, "repeat": 0.0}
    doc["proposals"] = []
    doc["agreement"] = {
        TALKED_OVER: {"answers": 19, "agree": 17, "rate": 0.89, "trusted": False}
    }
    return {**doc, **fields}


def text_of(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_no_runs_says_so_and_keeps_the_page_shape():
    html = page.render_page([])

    assert "No review has run yet." in html
    assert "<h1" in html
    assert "<script>" in html


def test_the_page_has_each_section_with_a_caption_for_its_numbers():
    slip = finding(TALKED_OVER, "slip", 100, reason="cut in on ada")
    html = page.render_page([run_document(findings=[slip])])

    for title in ("Today", "Trend", "Thermostat", "Slips", "Judge", "Models"):
        assert f">{title}</h2>" in html
    flat = text_of(html)
    assert "my lines in the run window" in flat.lower()
    assert "per 100 of my lines" in flat
    assert "typical person" in flat
    assert "2026-12-13" in flat and "2026-12-14" in flat
    assert "No model replays yet." in html


def test_today_counts_the_newest_run_per_channel():
    slip = finding(TALKED_OVER, "slip", 100)
    check = finding(TALKED_OVER, "check", 200)
    older = run_document(run="2026-12-13", bot_lines=999)
    html = page.render_page([older, run_document(findings=[slip, check])])

    section = html[html.index(">Today</h2>") : html.index(">Trend</h2>")]
    flat = text_of(section)
    assert "#lobby" in flat
    assert "40" in flat
    assert "999" not in flat


def test_slips_show_the_excerpt_and_the_reason_quoted_and_escaped():
    slip = finding(
        TALKED_OVER,
        "slip",
        100,
        reason='<b>cut in</b> & "talked" over',
        events=[
            say(90, "ev<il!e@host", "<script>alert(1)</script>"),
            own(100, "haha"),
        ],
    )
    html = page.render_page([run_document(findings=[slip])])

    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<b>cut in" not in html
    assert "&lt;b&gt;cut in&lt;/b&gt;" in html
    assert "ev&lt;il" in html
    assert html.count("<script>") == 1
    assert LABELS[TALKED_OVER] in html


def test_a_malformed_run_is_skipped_and_counted():
    html = page.render_page([{"run": "2026-12-12"}, run_document()])

    assert "2026-12-14" in html
    assert "2026-12-12" not in html
    assert "1 run could not be read and was skipped" in text_of(html)


def test_unreadable_earlier_runs_are_counted_in_the_footer():
    html = page.render_page([run_document()], unreadable=2)

    assert "2 runs could not be read and were skipped" in text_of(html)


def test_the_page_is_self_contained_and_follows_the_theme():
    html = page.render_page([run_document()])

    assert not re.search(r"""(src|href)=["']https?:""", html)
    assert "<link" not in html
    assert "color-scheme: light dark" in html
    assert 'name="color-scheme"' in html
    assert ":focus-visible" in html
    assert "--" not in text_of(html.split("</head>")[1])


def test_the_trend_has_a_text_alternative_and_a_data_table():
    runs = [run_document(run=f"2026-12-{d:02d}", rate=d / 10) for d in range(10, 15)]
    html = page.render_page(runs)

    assert 'role="img"' in html
    assert "<table" in html
    assert "<polyline" in html


def test_a_run_without_a_judge_says_so():
    doc = run_document()
    del doc["agreement"]
    html = page.render_page([doc])

    assert "The judge did not rule in this run." in html


def test_the_thermostat_lists_each_proposed_move_with_its_reason():
    doc = run_document(
        proposals=[
            {
                "network": "efnet",
                "channel": "#lobby",
                "knob": "chattiness",
                "step": -1,
                "share": 0.09,
                "band": [0.03, 0.07],
                "reason": "I made 9% of lines, a typical person 5% (3-7%) over 7d",
            }
        ]
    )
    html = page.render_page([doc])

    assert "I made 9% of lines" in html
    assert "one step down" in text_of(html)


def test_the_page_never_shows_a_raw_none_or_a_double_dash_dash():
    doc = run_document()
    doc["agreement"][TALKED_OVER]["rate"] = None
    flat = text_of(page.render_page([doc]))

    assert "None" not in flat
    assert " -- " not in flat
    assert ADA not in flat
