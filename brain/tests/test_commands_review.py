import dataclasses

from brain.chat import chattiness
from brain.chat.commands import review
from brain.review.properties import LABELS, TALKED_OVER
from brain.tests.commands_support import CONFIG, ask
from brain.tests.review_support import finding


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


class StubS3:
    def __init__(self):
        self.calls = []

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        self.calls.append((operation, Params, ExpiresIn))
        return "https://data.example/report?sig=1"


def seed_run(store):
    store.update_runtime(
        {
            "review_summary": "review dec 14 (24h): 41 lines of mine",
            "review_report": "review/2026-12-14/report.html",
        }
    )


def test_review_links_the_newest_report_for_one_hour(store, monkeypatch):
    s3 = StubS3()
    monkeypatch.setattr(review.aws, "client", lambda service: s3)
    seed_run(store)

    got = ask(store, "review", config=with_bucket("data-bucket"))

    assert got == [
        "review dec 14 (24h): 41 lines of mine",
        "page (valid 1 hour): https://data.example/report?sig=1",
    ]
    assert s3.calls == [
        (
            "get_object",
            {"Bucket": "data-bucket", "Key": "review/2026-12-14/report.html"},
            3600,
        )
    ]


def test_review_without_a_bucket_says_the_page_is_off(store):
    seed_run(store)

    got = ask(store, "review", config=with_bucket(""))

    assert got[1] == "no review page: review.bucket is not set"


def test_review_whose_run_has_no_page_says_so(store):
    store.update_runtime({"review_summary": "review dec 14 (24h): 41 lines of mine"})

    got = ask(store, "review", config=with_bucket("data-bucket"))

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
