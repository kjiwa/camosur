from types import SimpleNamespace
from zoneinfo import ZoneInfo

from brain.config import NetworkConfig
from brain.review import inbox
from brain.review.properties import ANSWERED_OTHER, TALKED_OVER
from brain.tests.review_support import document, finding
from brain.transport import fold as casefold
from shared.events import NOTICE
from shared.keys import chan_pk


def make_app(store, runs=()):
    config = SimpleNamespace(
        zone=ZoneInfo("UTC"),
        networks={"efnet": NetworkConfig("efnet", ("camosur",), ("*!erin@*",))},
        owner_handle="erin",
        owner_for=lambda network: SimpleNamespace(
            handle="erin", masks=("*!erin@*",), accounts=()
        ),
        review=SimpleNamespace(checks_per_day=3),
    )
    asked = []

    def fetch(after):
        asked.append(after)
        return [r for r in runs if r["run"] > after]

    return SimpleNamespace(store=store, config=config, fetch_reviews=fetch, asked=asked)


def run_of(*findings, run="2026-12-14"):
    return document(list(findings), run=run)


def test_findings_become_flags_with_a_status_and_a_check_number(store):
    app = make_app(
        store,
        [
            run_of(
                finding(ANSWERED_OTHER, "slip", 100),
                finding(TALKED_OVER, "check", 200),
                finding(TALKED_OVER, "dropped", 300),
                finding(TALKED_OVER, "check", 400),
            )
        ],
    )

    inbox.import_new(app)

    flags = store.flags()
    assert [(f["status"], f["property"], f.get("check")) for f in flags] == [
        ("slip", ANSWERED_OTHER, None),
        ("check", TALKED_OVER, 1),
        ("check", TALKED_OVER, 2),
    ]
    assert flags[1]["run"] == "2026-12-14"
    assert flags[1]["channel"] == "#lobby"
    assert flags[1]["judge_verdict"] == "unsure"
    assert flags[1]["reason"] == "r"


def test_slip_cases_become_case_items_and_the_flag_names_it(store):
    app = make_app(store, [run_of(finding(ANSWERED_OTHER, "slip", 100))])

    inbox.import_new(app)

    (case,) = store.cases()
    assert case["name"] == "review-2026-12-14-1"
    assert store.flags()[0]["case"] == case["id"]


def test_the_run_is_remembered_and_not_imported_twice(store):
    app = make_app(store, [run_of(finding(TALKED_OVER, "check", 100))])

    inbox.import_new(app)
    inbox.import_new(app)

    assert store.runtime()["review_imported"] == "2026-12-14"
    assert app.asked == ["", "2026-12-14"]
    assert len(store.flags()) == 1
    assert len(store.digests()) == 1


def test_the_digest_is_queued_with_ids_from_the_import(store):
    app = make_app(
        store,
        [
            run_of(
                finding(ANSWERED_OTHER, "slip", 100),
                finding(TALKED_OVER, "check", 200),
            )
        ],
    )

    inbox.import_new(app)

    (queued,) = store.digests()
    assert queued["lines"][0].startswith("review dec 14 (24h): 41 lines")
    assert queued["lines"][1].endswith("saved as case 1")
    assert queued["lines"][2].startswith("check 1: #lobby")
    assert store.runtime()["review_summary"] == queued["lines"][0]


def seat(store, nick, host):
    pk = chan_pk("efnet", casefold("#lobby"))
    store.put_channel("efnet", "#lobby", {"joined": True})
    store.db.put(pk, "MEMBERS", {"members": {nick: host}})


def test_an_offline_owner_leaves_the_digest_queued(store):
    store.queue_digest("2026-12-14", ["one", "two"])

    inbox.deliver(make_app(store))

    assert store.digests() != []
    assert store.db.between("OUTBOX") == []


def test_an_online_owner_gets_one_notice_a_line_and_the_digest_is_cleared(store):
    seat(store, "erin", "erin!erin@198.51.100.1")
    store.queue_digest("2026-12-14", ["one", "two"])

    inbox.deliver(make_app(store))

    sent = store.db.between("OUTBOX")
    assert [(i["network"], i["target"], i["kind"], i["text"]) for i in sent] == [
        ("efnet", "erin", NOTICE, "one"),
        ("efnet", "erin", NOTICE, "two"),
    ]
    assert store.digests() == []


def test_a_member_who_is_not_the_owner_gets_nothing(store):
    seat(store, "ada", "ada!ada@198.51.100.2")
    store.queue_digest("2026-12-14", ["one"])

    inbox.deliver(make_app(store))

    assert store.db.between("OUTBOX") == []
    assert store.digests() != []
