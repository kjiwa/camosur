import base64
import hashlib
import re
from zoneinfo import ZoneInfo

from camosur.brain.review import page
from camosur.brain.review.properties import LABELS, TALKED_OVER
from camosur.brain.tests.review_support import ADA, document, finding, own, say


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


TRUST = 0.8


def flag_of(doc, item, number, status="check"):
    return {
        "id": number,
        "run": doc["run"],
        "anchor_sk": item["anchor_sk"],
        "property": item["property"],
        "status": status,
    }


def live_of(*flags, answers=()):
    return page.Live(list(flags), list(answers), TRUST, ZoneInfo("UTC"))


def render(documents, unreadable=0, live=None):
    html, _ = page.render_page(documents, unreadable, live or live_of())
    return html


def text_of(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_no_runs_says_so_and_keeps_the_page_shape():
    html = render([])

    assert "No review has run yet." in html
    assert "<h1" in html
    assert "<script>" in html


def test_the_page_has_each_section_with_a_caption_for_its_numbers():
    slip = finding(TALKED_OVER, "slip", 100, reason="cut in on ada")
    html = render([run_document(findings=[slip])])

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
    html = render([older, run_document(findings=[slip, check])])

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
    html = render([run_document(findings=[slip])])

    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<b>cut in" not in html
    assert "&lt;b&gt;cut in&lt;/b&gt;" in html
    assert "ev&lt;il" in html
    assert html.count("<script>") == 1
    assert LABELS[TALKED_OVER] in html


def test_a_malformed_run_is_skipped_and_counted():
    html = render([{"run": "2026-12-12"}, run_document()])

    assert "2026-12-14" in html
    assert "2026-12-12" not in html
    assert "1 run could not be read and was skipped" in text_of(html)


def test_unreadable_earlier_runs_are_counted_in_the_footer():
    html = render([run_document()], unreadable=2)

    assert "2 runs could not be read and were skipped" in text_of(html)


def test_the_page_is_self_contained_and_follows_the_theme():
    html = render([run_document()])

    assert not re.search(r"""(src|href)=["']https?:""", html)
    assert "<link" not in html
    assert "color-scheme: light dark" in html
    assert 'name="color-scheme"' in html
    assert ":focus-visible" in html
    assert "--" not in text_of(html.split("</head>")[1])


def test_the_trend_has_a_text_alternative_and_a_data_table():
    runs = [run_document(run=f"2026-12-{d:02d}", rate=d / 10) for d in range(10, 15)]
    html = render(runs)

    assert 'role="img"' in html
    assert "<table" in html
    assert "<polyline" in html


def test_a_run_without_a_judge_says_so():
    doc = run_document()
    del doc["agreement"]
    html = render([doc])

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
    html = render([doc])

    assert "I made 9% of lines" in html
    assert "one step down" in text_of(html)


def test_the_page_never_shows_a_raw_none_or_a_double_dash_dash():
    doc = run_document()
    doc["agreement"][TALKED_OVER]["rate"] = None
    flat = text_of(render([doc]))

    assert "None" not in flat
    assert " -- " not in flat
    assert ADA not in flat


def asked(at=200, **fields):
    fields = {"reason": "she was mid-sentence", **fields}
    return finding(TALKED_OVER, "check", at, **fields)


def section(html, title, after):
    return html[html.index(f">{title}</h2>") : html.index(f">{after}</h2>")]


def test_the_checks_card_comes_first_and_offers_yes_and_no_per_open_check():
    item = asked()
    doc = run_document(findings=[item])
    html = render([doc], live=live_of(flag_of(doc, item, 7)))

    assert html.index(">Checks</h2>") < html.index(">Today</h2>")
    card = section(html, "Checks", "Today")
    assert "she was mid-sentence" in card
    assert card.count("<button") == 2
    assert 'data-check="7"' in card
    assert 'data-verdict="yes"' in card and 'data-verdict="no"' in card
    assert "Yes, a slip" in card
    assert "review no 7" in text_of(card)
    assert 'aria-live="polite"' in card


def test_an_answered_check_shows_its_answer_and_no_buttons():
    item = asked()
    doc = run_document(findings=[item])
    html = render([doc], live=live_of(flag_of(doc, item, 7, "no")))

    card = section(html, "Checks", "Today")
    assert "<button" not in card
    assert "You said no" in text_of(card)
    assert "No checks are waiting." in text_of(card)


def test_with_no_checks_the_card_says_none_are_waiting():
    html = render([run_document()])

    assert "No checks are waiting." in text_of(section(html, "Checks", "Today"))


def test_an_answer_changes_the_counts_and_the_slips():
    item = asked()
    doc = run_document(findings=[item])
    before = render([doc], live=live_of(flag_of(doc, item, 7)))
    after = render([doc], live=live_of(flag_of(doc, item, 7, "slip")))

    assert "Checks still open from this run" in before
    today = lambda html: text_of(section(html, "Today", "Trend"))  # noqa: E731
    assert re.search(r"open from this run\s*1\b", today(before))
    assert re.search(r"open from this run\s*0\b", today(after))
    assert "No slips have been saved" in text_of(section(before, "Slips", "Judge"))
    assert "she was mid-sentence" in section(after, "Slips", "Judge")


def test_the_judge_card_counts_the_owners_answers_now():
    item = asked()
    doc = run_document(findings=[item])
    answers = [
        {"property": TALKED_OVER, "judge_verdict": "yes", "owner_verdict": "yes"},
        {"property": TALKED_OVER, "judge_verdict": "yes", "owner_verdict": "no"},
        {"property": TALKED_OVER, "judge_verdict": "yes", "owner_verdict": "no"},
    ]
    html = render([doc], live=live_of(flag_of(doc, item, 7, "no"), answers=answers))

    flat = text_of(section(html, "Judge", "Models"))
    assert re.search(r"Owner answers counted\s*3\b", flat)
    assert re.search(r"Agreed with the owner\s*1\b", flat)


def test_a_check_with_no_flag_is_left_out():
    doc = run_document(findings=[asked()])
    html = render([doc])

    assert 'class="action"' not in html
    assert "she was mid-sentence" not in html


def test_a_flag_missing_its_keys_does_not_hide_the_run():
    item = asked()
    doc = run_document(findings=[item])
    broken = {"id": 3, "run": doc["run"], "status": "check"}
    html = render([doc], live=live_of(broken, flag_of(doc, item, 7)))

    assert "she was mid-sentence" in html


def test_long_nicks_and_reasons_are_escaped_in_the_checks_card():
    item = asked(reason="<i>x</i> " + "long " * 80)
    doc = run_document(findings=[item])
    html = render([doc], live=live_of(flag_of(doc, item, 7)))

    assert "<i>x</i>" not in html
    assert "&lt;i&gt;x&lt;/i&gt;" in html


def test_the_returned_hash_is_the_inline_scripts_sha256():
    html, hashes = page.render_page([run_document()], 0, live_of())

    start = html.index("<script>") + len("<script>")
    script = html[start : html.index("</script>", start)]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert hashes == (f"'sha256-{digest}'",)


def test_the_page_names_its_run_and_script_posts_with_the_content_hash():
    html = render([run_document(run="2026-12-14T0900Z")])

    assert 'data-run="2026-12-14T0900Z"' in html
    assert "x-amz-content-sha256" in html
    assert "crypto.subtle" in html
    assert html.index("DOMContentLoaded") < html.index("data-run]")


def test_times_are_on_the_channels_clock():
    live = page.Live([], [], TRUST, ZoneInfo("America/Los_Angeles"))

    text = text_of(render([run_document()], live=live))

    assert re.search(r"covering \d{4}-\d\d-\d\d \d\d:\d\d P[SD]T", text)
    assert " UTC" not in text
