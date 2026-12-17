from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from camosur.brain.config import NetworkConfig
from camosur.brain.review import answer, inbox
from camosur.brain.review.properties import ANSWERED_OTHER, TALKED_OVER
from camosur.brain.testing import ask
from camosur.brain.tests.review_support import document, finding
from camosur.brain.transport import fold as casefold
from camosur.shared.events import NOTICE
from camosur.shared.keys import chan_pk


def make_app(store, runs=()):
    config = SimpleNamespace(
        zone=ZoneInfo("UTC"),
        networks={"efnet": NetworkConfig("efnet", ("camosur",), ("*!erin@*",))},
        owner_handle="erin",
        owner_for=lambda network: SimpleNamespace(
            handle="erin", masks=("*!erin@*",), accounts=()
        ),
        review=SimpleNamespace(
            checks_per_day=3, chattiness_floor=2, chattiness_ceiling=5, trust=0.8
        ),
        default_chattiness_for=lambda network: 3,
    )
    asked = []

    def fetch(after):
        asked.append(after)
        return [r for r in runs if r["run"] > after]

    published = []

    def publish(run, html, hashes):
        published.append((run, html, hashes))

    waiting = []
    dropped = []

    return SimpleNamespace(
        store=store,
        config=config,
        fetch_reviews=fetch,
        fetch_history=lambda: list(runs),
        publish_review=publish,
        fetch_answers=lambda: [a for a in waiting if a[0] not in dropped],
        drop_answer=dropped.append,
        asked=asked,
        published=published,
        waiting=waiting,
        dropped=dropped,
    )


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
    assert store.runtime()["review_facts"] == {
        "run": "2026-12-14",
        "hours": 24,
        "bot_lines": {"efnet/#lobby": 41},
    }
    assert store.runtime()["review_report"] == "review/2026-12-14/report.html"


def test_check_numbers_are_unique_across_runs(store):
    app = make_app(
        store,
        [
            run_of(finding(TALKED_OVER, "check", 100), run="2026-12-13"),
            run_of(finding(TALKED_OVER, "check", 200), run="2026-12-14"),
        ],
    )

    inbox.import_new(app)

    first, second = store.digests()
    numbers = [d["lines"][1].split(":")[0] for d in (first, second)]
    assert len(set(numbers)) == 2


def test_a_moment_an_earlier_run_flagged_is_not_flagged_again(store):
    app = make_app(
        store,
        [
            run_of(
                finding(TALKED_OVER, "check", 100),
                finding(ANSWERED_OTHER, "slip", 200),
                run="2026-12-13",
            ),
            run_of(
                finding(TALKED_OVER, "check", 100),
                finding(ANSWERED_OTHER, "slip", 200),
                finding(TALKED_OVER, "check", 300),
                run="2026-12-14",
            ),
        ],
    )

    inbox.import_new(app)

    flags = store.flags()
    assert [(f["run"], f["property"]) for f in flags] == [
        ("2026-12-13", TALKED_OVER),
        ("2026-12-13", ANSWERED_OTHER),
        ("2026-12-14", TALKED_OVER),
    ]
    assert len(store.cases()) == 1


def test_one_property_on_one_moment_is_flagged_for_each_property(store):
    app = make_app(
        store,
        [
            run_of(
                finding(TALKED_OVER, "check", 100),
                finding(ANSWERED_OTHER, "check", 100),
            )
        ],
    )

    inbox.import_new(app)

    assert len(store.flags()) == 2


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


def test_an_import_publishes_the_page_with_the_new_checks_open(store):
    app = make_app(store, [run_of(finding(TALKED_OVER, "check", 200))])

    inbox.step(app)

    ((run, html, hashes),) = app.published
    assert run == "2026-12-14"
    assert 'data-check="1"' in html
    assert hashes and all(h.startswith("'sha256-") for h in hashes)
    assert store.runtime()["review_stale"] is False


def test_a_settled_check_republishes_the_page_with_it_answered(store):
    app = make_app(store, [run_of(finding(TALKED_OVER, "check", 200))])
    inbox.step(app)
    answer.settle(store, app.config, 1, "no")

    inbox.refresh(app)

    assert len(app.published) == 2
    assert "You said no." in app.published[-1][1]
    assert 'class="action"' not in app.published[-1][1]


def test_the_page_is_not_rebuilt_while_nothing_changed(store):
    app = make_app(store, [run_of(finding(TALKED_OVER, "check", 200))])
    inbox.step(app)

    inbox.refresh(app)
    inbox.refresh(app)

    assert len(app.published) == 1


def test_a_page_is_built_when_the_stale_marker_is_missing(store):
    app = make_app(store, [run_of(finding(TALKED_OVER, "check", 200))])
    inbox.import_new(app)
    store.update_runtime({}, remove=("review_stale",))

    inbox.refresh(app)

    assert len(app.published) == 1


def test_there_is_nothing_to_publish_before_a_run_is_imported(store):
    app = make_app(store, [])

    inbox.refresh(app)

    assert app.published == []


def test_a_run_not_yet_imported_is_not_the_pages_newest(store):
    first = run_of(finding(TALKED_OVER, "check", 200), run="2026-12-13")
    later = run_of(finding(TALKED_OVER, "check", 200), run="2026-12-15")
    app = make_app(store, [first])
    inbox.import_new(app)
    app.fetch_history = lambda: [first, later]

    inbox.refresh(app)

    ((run, html, _),) = app.published
    assert run == "2026-12-13"
    assert "2026-12-15" not in html


def test_a_failed_publish_stays_stale_and_is_retried(store):
    app = make_app(store, [run_of(finding(TALKED_OVER, "check", 200))])
    inbox.import_new(app)
    app.publish_review = lambda *args: (_ for _ in ()).throw(OSError("down"))

    with pytest.raises(OSError):
        inbox.refresh(app)

    assert store.runtime()["review_stale"] is True


def answered(app, key, body):
    app.waiting.append((f"review/answers/{key}.json", body))


def imported(store, count=1):
    findings = [finding(TALKED_OVER, "check", 200 + i) for i in range(count)]
    app = make_app(store, [run_of(*findings)])
    inbox.step(app)
    return app


def test_an_answer_from_the_page_settles_the_check_and_is_deleted(store, caplog):
    app = imported(store)
    answered(app, 1, {"check": 1, "verdict": "no", "run": "2026-12-14"})

    inbox.answers(app)

    assert store.flags()[0]["status"] == "no"
    assert app.dropped == ["review/answers/1.json"]
    assert "action=review_answer check=1 verdict=no" in caplog.text


def test_a_yes_answer_saves_the_check_as_a_case(store):
    app = imported(store)
    answered(app, 1, {"check": 1, "verdict": "yes", "run": "2026-12-14"})

    inbox.answers(app)

    assert store.flags()[0]["status"] == "slip"


@pytest.mark.parametrize(
    "body",
    [
        {"check": 9, "verdict": "no"},
        {"check": "1", "verdict": "no"},
        {"check": True, "verdict": "yes"},
        {"check": 1, "verdict": "maybe"},
        {"verdict": "no"},
        ["no"],
        None,
    ],
)
def test_an_answer_that_cannot_apply_is_logged_and_deleted(store, caplog, body):
    app = imported(store)
    answered(app, 1, body)

    inbox.answers(app)

    assert "action=review_answer_skipped" in caplog.text
    assert app.dropped == ["review/answers/1.json"]
    assert store.flags()[0]["status"] == "check"


def test_an_answer_to_a_check_already_answered_is_skipped(store, caplog):
    app = imported(store)
    answer.settle(store, app.config, 1, "no")
    answered(app, 1, {"check": 1, "verdict": "yes", "run": "2026-12-14"})

    inbox.answers(app)

    assert "action=review_answer_skipped" in caplog.text
    assert store.flags()[0]["status"] == "no"
    assert app.dropped == ["review/answers/1.json"]


def test_a_bad_answer_does_not_stop_the_next(store):
    app = imported(store, 2)
    answered(app, 1, None)
    answered(app, 2, {"check": 2, "verdict": "no", "run": "2026-12-14"})

    inbox.answers(app)

    assert [f["status"] for f in store.flags()] == ["check", "no"]
    assert len(app.dropped) == 2


def test_an_answer_whose_flag_lacks_fields_is_skipped_and_the_next_applies(
    store, monkeypatch
):
    app = imported(store, 2)
    answered(app, 1, {"check": 1, "verdict": "no"})
    answered(app, 2, {"check": 2, "verdict": "no"})
    real = answer.settle

    def settle(store, config, check, verdict):
        if check == 1:
            raise KeyError("property")
        return real(store, config, check, verdict)

    monkeypatch.setattr(answer, "settle", settle)

    inbox.answers(app)

    assert [f["status"] for f in store.flags()] == ["check", "no"]
    assert len(app.dropped) == 2


def test_an_unexpected_error_leaves_the_answer_and_propagates(store, monkeypatch):
    app = imported(store)
    answered(app, 1, {"check": 1, "verdict": "no"})

    def settle(*args):
        raise RuntimeError("db down")

    monkeypatch.setattr(answer, "settle", settle)

    with pytest.raises(RuntimeError):
        inbox.answers(app)

    assert app.dropped == []


def test_settle_looks_up_the_check_inside_the_transaction(store, monkeypatch):
    app = imported(store)
    depth = []
    real_open, real_tx = answer._open_check, store.transaction

    class Tx:
        def __enter__(self):
            depth.append(1)
            self.inner = real_tx()
            return self.inner.__enter__()

        def __exit__(self, *exc):
            depth.pop()
            return self.inner.__exit__(*exc)

    def open_check(store, flag_id):
        assert depth, "looked up outside the transaction"
        return real_open(store, flag_id)

    monkeypatch.setattr(store, "transaction", Tx, raising=False)
    monkeypatch.setattr(answer, "_open_check", open_check)

    answer.settle(store, app.config, 1, "no")


def test_the_page_is_republished_with_the_answers_applied(store):
    app = imported(store)
    answered(app, 1, {"check": 1, "verdict": "no", "run": "2026-12-14"})

    inbox.poll(app)

    assert len(app.published) == 2
    assert "You said no." in app.published[-1][1]


def test_each_tick_applies_the_waiting_answers(store):
    app = imported(store)
    answered(app, 1, {"check": 1, "verdict": "no", "run": "2026-12-14"})

    inbox.step(app)

    assert store.flags()[0]["status"] == "no"


def upgraded(store):
    """A store as 0.10.2 left it after importing one run: a summary line and no facts."""
    app = make_app(store, [run_of(finding(TALKED_OVER, "check", 200))])
    inbox.import_new(app)
    store.update_runtime(
        {"review_summary": "old line"}, remove=("review_facts", "review_stale")
    )
    return app


def test_a_run_imported_before_facts_were_kept_is_published_and_listed(store):
    app = upgraded(store)

    inbox.step(app)

    ((run, html, _),) = app.published
    assert run == "2026-12-14"
    assert 'data-check="1"' in html
    header, listed, *_ = ask(store, "review")
    assert header.startswith("review dec 14 (24h): 41 lines")
    assert listed.startswith("check 1: #lobby")
    assert "review_summary" not in store.runtime()


def test_an_unreadable_run_from_before_facts_were_kept_is_left_alone(store):
    app = upgraded(store)
    app.fetch_history = lambda: [{"run": "2026-12-14"}]
    before = store.runtime()

    inbox.step(app)

    assert store.runtime() == before
    assert app.published == []
