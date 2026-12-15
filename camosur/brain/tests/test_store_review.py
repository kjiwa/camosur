from camosur.brain.store.review import ANSWER_PREFIX


def test_cases_are_numbered_in_order_and_kept(store):
    assert store.add_case("review-a-1", {"name": "review-a-1"}) == 1
    assert store.add_case("review-a-2", {"name": "review-a-2"}) == 2

    assert [c["id"] for c in store.cases()] == [1, 2]
    assert store.case(2)["case"] == {"name": "review-a-2"}
    assert store.case(3) == {}


def test_answers_keep_their_order_and_three_fields(store):
    store.add_answer("talked_over", "unsure", "yes")
    store.add_answer("repeat", "yes", "no")

    assert [(a["property"], a["judge_verdict"], a["owner_verdict"]) for a in store.answers()] == [
        ("talked_over", "unsure", "yes"),
        ("repeat", "yes", "no"),
    ]  # fmt: skip
    assert store.db.between("SELF", ANSWER_PREFIX, f"{ANSWER_PREFIX}~")


def test_a_digest_waits_until_deleted_and_runs_come_oldest_first(store):
    store.queue_digest("2026-12-14", ["b"])
    store.queue_digest("2026-12-13", ["a"])

    assert [d["run"] for d in store.digests()] == ["2026-12-13", "2026-12-14"]
    store.delete_digest("2026-12-13")
    assert [d["lines"] for d in store.digests()] == [["b"]]


def test_a_flag_keeps_the_owner_status_unless_told(store):
    owner = store.add_flag("#a", "sk", "note", "t", [])
    found = store.add_flag(
        "#a", "sk", "n", "t", [], status="check", property="repeat", reason="r",
        run="2026-12-14", check=2, network="efnet", judge_verdict="unsure",
    )  # fmt: skip

    assert store.flag(owner)["status"] == "owner"
    assert store.flag(found)["check"] == 2
    store.update_flag(found, {"status": "no"})
    assert store.flag(found)["status"] == "no"
    assert store.flag(found)["check"] == 2
