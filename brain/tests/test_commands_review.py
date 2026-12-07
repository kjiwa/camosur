from brain.review.properties import LABELS, TALKED_OVER
from brain.tests.commands_support import ask
from brain.tests.review_support import finding


def seed_check(store, number=1, run="2026-12-14", judge="unsure"):
    item = finding(TALKED_OVER, "check", 100 * number)
    return store.add_flag(
        item["channel"], item["anchor_sk"], item["note"], "t", item["events"],
        status="check", property=TALKED_OVER, reason="r", run=run,
        check=number, network="efnet", judge_verdict=judge,
    )  # fmt: skip


def test_review_without_a_run_says_so(store):
    assert ask(store, "review") == ["no review has run yet"]


def test_review_prints_the_summary_and_that_the_page_comes_later(store):
    store.update_runtime({"review_summary": "review dec 14 (24h): 41 lines of mine"})

    got = ask(store, "review")

    assert got[0] == "review dec 14 (24h): 41 lines of mine"
    assert "http" not in got[1]
    assert "later" in got[1]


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


def test_the_number_names_the_newest_runs_check(store):
    old = seed_check(store, run="2026-12-13")
    new = seed_check(store, run="2026-12-14")

    ask(store, "review no 1")

    assert store.flag(new)["status"] == "no"
    assert store.flag(old)["status"] == "check"


def test_flag_list_shows_each_flags_status_and_property(store):
    store.add_flag("#a", "sk", "too terse", "2026-12-14 19:05", [])
    seed_check(store)

    assert ask(store, "flag list") == [
        "1: #a 2026-12-14 19:05 [owner] -- too terse",
        f"2: #lobby t [check {TALKED_OVER}] -- about",
    ]
