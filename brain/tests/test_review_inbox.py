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
        review=SimpleNamespace(
            checks_per_day=3, chattiness_floor=2, chattiness_ceiling=5
        ),
        default_chattiness_for=lambda network: 3,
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
    assert [(f["status"], f["property"]) for f in flags] == [
        ("slip", ANSWERED_OTHER),
        ("check", TALKED_OVER),
        ("check", TALKED_OVER),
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
    assert queued["lines"][2].startswith("check 2: #lobby")
    assert store.runtime()["review_summary"] == queued["lines"][0]
    assert store.runtime()["review_report"] == "review/2026-12-14/report.html"


def test_check_numbers_are_unique_across_runs(store):
    app = make_app(
        store,
        [
            run_of(finding(TALKED_OVER, "check", 100), run="2026-12-13"),
            run_of(finding(TALKED_OVER, "check", 100), run="2026-12-14"),
        ],
    )

    inbox.import_new(app)

    first, second = store.digests()
    numbers = [d["lines"][1].split(":")[0] for d in (first, second)]
    assert len(set(numbers)) == 2


def test_a_run_that_fails_is_skipped_and_the_later_runs_import(store, caplog):
    broken = {"run": "2026-12-13", "channels": {}}
    good = run_of(finding(TALKED_OVER, "check", 100), run="2026-12-14")
    app = make_app(store, [broken, good])

    inbox.import_new(app)

    assert store.runtime()["review_imported"] == "2026-12-14"
    assert len(store.flags()) == 1
    assert "run=2026-12-13" in caplog.text


def test_a_failing_last_run_is_not_retried(store):
    app = make_app(store, [{"run": "2026-12-13"}])

    inbox.import_new(app)
    inbox.import_new(app)

    assert store.runtime()["review_imported"] == "2026-12-13"
    assert app.asked == ["", "2026-12-13"]


def test_a_slip_whose_case_is_missing_keeps_its_flag(store):
    item = run_of(finding(ANSWERED_OTHER, "slip", 100))
    item["cases"] = []
    app = make_app(store, [item])

    inbox.import_new(app)

    (flag,) = store.flags()
    assert (flag["status"], "case" in flag) == ("slip", False)
    assert store.cases() == []
    assert store.runtime()["review_imported"] == "2026-12-14"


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


def proposal(step, channel="#lobby", network="efnet"):
    return {
        "network": network,
        "channel": channel,
        "knob": "chattiness",
        "step": step,
        "share": 0.09,
        "band": [0.03, 0.07],
        "reason": "I made 9% of lines, a typical person 5% (3-7%) over 7d",
    }


def tune(store, *proposals, level=5, run="2026-12-14", **fields):
    store.put_channel(
        "efnet", "#lobby", {"joined": True, "chattiness": level, **fields}
    )
    app = make_app(store, [{**run_of(run=run), "proposals": list(proposals)}])
    inbox.import_new(app)
    return store.channel_items()[0]


def test_a_proposal_moves_the_channel_one_level_and_keeps_the_move(store, caplog):
    item = tune(store, proposal(-1))

    assert item["chattiness"] == 4
    (move,) = store.knobs()
    assert (move["old"], move["new"], move["source"]) == (5, 4, "review")
    assert move["reason"].startswith("I made 9% of lines")
    assert "action=thermostat" in caplog.text
    assert "channel=efnet/#lobby" in caplog.text


def test_the_digest_says_what_moved_and_how_to_undo_it(store):
    tune(store, proposal(-1))

    (queued,) = store.digests()
    assert queued["lines"][1] == (
        "tuned #lobby lively -> chatty: I made 9% of lines, a typical person 5% "
        '(3-7%) over 7d; "review undo 1" reverts'
    )


def test_a_pinned_channel_is_left_alone(store):
    item = tune(store, proposal(-1), pinned=True)

    assert item["chattiness"] == 5
    assert store.knobs() == []


def test_a_channel_moves_once_a_run_date(store):
    store.add_knob("efnet", "#lobby", 4, 5, "review", "earlier", run="2026-12-14T0600Z")

    item = tune(store, proposal(-1), run="2026-12-14T2300Z")

    assert item["chattiness"] == 5
    assert len(store.knobs()) == 1


def test_a_replayed_earlier_run_does_not_move_it_again(store):
    store.add_knob("efnet", "#lobby", 4, 5, "review", "later", run="2026-12-15")

    item = tune(store, proposal(-1), run="2026-12-14")

    assert item["chattiness"] == 5
    assert len(store.knobs()) == 1


def test_the_next_run_date_may_move_it_again_however_soon_it_imports(store):
    store.add_knob("efnet", "#lobby", 4, 5, "review", "earlier", run="2026-12-13T2330Z")

    item = tune(store, proposal(-1), run="2026-12-14T0001Z")

    assert item["chattiness"] == 4
    assert store.knobs()[-1]["run"] == "2026-12-14T0001Z"


def test_an_owner_move_does_not_hold_back_the_thermostat(store):
    store.add_knob("efnet", "#lobby", 4, 5, "owner", "")

    assert tune(store, proposal(-1))["chattiness"] == 4


def test_the_floor_and_ceiling_stop_a_move(store):
    assert tune(store, proposal(-1), level=2)["chattiness"] == 2
    assert tune(store, proposal(1), level=5)["chattiness"] == 5
    assert store.knobs() == []
    assert store.digests()[0]["lines"] == store.digests()[0]["lines"][:1]


def test_a_channel_outside_the_bounds_is_not_pulled_the_wrong_way(store):
    assert tune(store, proposal(-1), level=0)["chattiness"] == 0


def test_a_channel_with_no_stored_level_starts_from_the_default(store):
    store.put_channel("efnet", "#lobby", {"joined": True})
    app = make_app(store, [{**run_of(), "proposals": [proposal(-1)]}])

    inbox.import_new(app)

    assert store.channel_items()[0]["chattiness"] == 2


def test_a_channel_the_brain_does_not_know_is_skipped(store):
    app = make_app(store, [{**run_of(), "proposals": [proposal(-1)]}])

    inbox.import_new(app)

    assert store.knobs() == []
    assert store.channel_items() == []
