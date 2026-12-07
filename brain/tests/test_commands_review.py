import dataclasses
import time as walltime

from brain import links
from brain.chat import chattiness
from brain.chat.commands import review
from brain.config import StatusPage
from brain.review.properties import LABELS, TALKED_OVER
from brain.tests.commands_support import CONFIG, ask
from brain.tests.review_support import finding
from camosur.irc.message import split


def with_bucket(bucket):
    return dataclasses.replace(
        CONFIG, review=dataclasses.replace(CONFIG.review, bucket=bucket)
    )


def seed_check(store, run="2026-12-14", judge="unsure"):
    """A check; its flag id is its number."""
    item = finding(TALKED_OVER, "check", 100)
    return store.add_flag(
        item["channel"], item["anchor_sk"], item["note"], "t", item["events"],
        status="check", property=TALKED_OVER, reason="r", run=run,
        network="efnet", judge_verdict=judge,
    )  # fmt: skip


def test_review_without_a_run_says_so(store):
    assert ask(store, "review") == ["no review has run yet"]


PAGE_URL = "https://example.test"
RUN = "2026-12-14T0900Z"


def with_page(bucket="data-bucket"):
    return dataclasses.replace(with_bucket(bucket), status=StatusPage(PAGE_URL, "/k"))


def use_key(monkeypatch, value="secret\n"):
    class Ssm:
        def get_parameter(self, Name, WithDecryption):
            return {"Parameter": {"Value": value}}

    monkeypatch.setattr("boto3.client", lambda name, config=None: Ssm())


def seed_run(store, run=RUN):
    store.update_runtime(
        {
            "review_summary": "review dec 14 (24h): 41 lines of mine",
            "review_report": f"review/{run}/report.html",
        }
    )


def test_review_links_the_run_on_the_status_page_for_one_hour(store, monkeypatch):
    use_key(monkeypatch)
    seed_run(store)

    summary, page = ask(store, "review", config=with_page())

    assert summary == "review dec 14 (24h): 41 lines of mine"
    prefix = f"{PAGE_URL}/review/{RUN}?t="
    assert page.startswith(prefix)
    token = page.removeprefix(prefix)
    expiry = int(token.partition(".")[0])
    assert token == links.issue(
        b"secret",
        expiry - review.LINK_SECONDS,
        review.LINK_SECONDS,
        scope=f"review/{RUN}",
    )
    assert walltime.time() + 3500 < expiry < walltime.time() + 3700


def test_review_link_is_one_irc_chunk(store, monkeypatch):
    use_key(monkeypatch)
    seed_run(store)

    for line in ask(store, "review", config=with_page()):
        assert len(split(line)) == 1


def test_review_run_that_is_not_a_timestamp_has_no_page(store, monkeypatch):
    use_key(monkeypatch)
    seed_run(store, run="../2026")

    got = ask(store, "review", config=with_page())

    assert got[1] == "no review page: the stored report key is not a run page"


def test_review_without_a_status_page_says_so(store):
    seed_run(store)

    got = ask(store, "review", config=with_bucket("data-bucket"))

    assert got[1] == "no review page: the status page is not configured"


def test_review_whose_run_has_no_page_says_so(store):
    store.update_runtime({"review_summary": "review dec 14 (24h): 41 lines of mine"})

    got = ask(store, "review", config=with_page())

    assert got[1] == "no review page: that run came before pages were written"


def test_yes_saves_the_check_as_a_slip_and_a_case(store):
    flag_id = seed_check(store)

    got = ask(store, "review yes 1")

    assert got == [f"saved as case 1; {LABELS[TALKED_OVER]}: judge agrees 0/0"]
    assert store.flag(flag_id)["status"] == "slip"
    assert store.flag(flag_id)["case"] == 1
    (case,) = store.cases()
    assert case["name"] == "review-2026-12-14-check-1"
    assert case["case"]["name"] == case["name"]
    (answer,) = store.answers()
    assert (answer["property"], answer["judge_verdict"], answer["owner_verdict"]) == (
        TALKED_OVER, "unsure", "yes",
    )  # fmt: skip


def test_no_marks_the_check_and_saves_no_case(store):
    flag_id = seed_check(store, judge="yes")

    got = ask(store, "review no 1")

    assert got == [f"not saved; {LABELS[TALKED_OVER]}: judge agrees 0/1"]
    assert store.flag(flag_id)["status"] == "no"
    assert store.cases() == []
    assert store.answers()[0]["owner_verdict"] == "no"


def test_agreement_counts_the_answers_so_far(store):
    store.add_answer(TALKED_OVER, "yes", "yes")
    seed_check(store, judge="yes")

    assert ask(store, "review yes 1")[0].endswith("judge agrees 2/2")


def test_a_check_is_answered_once(store):
    seed_check(store)
    ask(store, "review no 1")

    assert ask(store, "review yes 1") == [
        'no open check 1; "review" shows the latest run'
    ]


def test_each_number_names_one_check_whatever_its_run(store):
    old = seed_check(store, run="2026-12-13")
    new = seed_check(store, run="2026-12-14")

    ask(store, f"review no {old}")

    assert store.flag(old)["status"] == "no"
    assert store.flag(new)["status"] == "check"


def test_a_number_that_is_not_a_check_is_not_open(store):
    owner = store.add_flag("#lobby", "sk", "note", "t", [])

    assert ask(store, f"review yes {owner}") == [
        f'no open check {owner}; "review" shows the latest run'
    ]


def test_flag_list_shows_each_flags_status_and_property(store):
    store.add_flag("#a", "sk", "too terse", "2026-12-14 19:05", [])
    seed_check(store)

    assert ask(store, "flag list") == [
        "1: #a 2026-12-14 19:05 [owner] -- too terse",
        f"2: #lobby t [check {TALKED_OVER}] -- about",
    ]


def seed_move(store, source="review", old=5, new=4, level=4):
    store.put_channel("efnet", "#lobby", {"joined": True, "chattiness": level})
    return store.add_knob("efnet", "#lobby", old, new, source, "why")


def test_undo_puts_the_channel_back_pins_it_and_marks_the_move(store):
    seed_move(store)

    got = ask(store, "review undo 1")

    assert got == [
        '#lobby back to lively and pinned; "channel set #lobby auto" lets it tune again'
    ]
    (item,) = store.channel_items()
    assert (item["chattiness"], item["pinned"]) == (5, True)
    assert store.knob(1)["undone"] is True


def test_undo_leaves_a_level_set_since_alone(store):
    seed_move(store, level=2)

    got = ask(store, "review undo 1")

    now, was = chattiness.NAMES[2], chattiness.NAMES[4]
    assert got == [
        f'#lobby is at {now} now, not {was}; "channel set #lobby <level>" sets it'
    ]
    (item,) = store.channel_items()
    assert item["chattiness"] == 2
    assert "pinned" not in item
    assert store.knob(1)["undone"] is False


def test_undo_of_an_unknown_move_is_an_error(store):
    assert ask(store, "review undo 7") == ['no move 7; "review" shows the latest run']


def test_undo_of_an_owner_move_is_an_error(store):
    seed_move(store, source="owner")

    assert ask(store, "review undo 1") == [
        'move 1 was your own "channel set"; set the level you want with "channel set"'
    ]
    assert store.channel_items()[0]["chattiness"] == 4


def test_undo_twice_is_an_error(store):
    seed_move(store)
    ask(store, "review undo 1")

    assert ask(store, "review undo 1") == ["move 1 was already undone"]
