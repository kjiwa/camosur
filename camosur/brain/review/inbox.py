"""The brain's side of a run: its findings become flags and cases, its digest goes to the
owner when the owner is online."""

import logging
from datetime import datetime
from functools import partial

from camosur.brain import identity, outbox
from camosur.brain.app import App
from camosur.brain.commands.registry import CommandError
from camosur.brain.lines import epoch_of, local_time
from camosur.brain.outbox import COMMAND_STEP
from camosur.brain.review import answer, calibrate, digest, thermostat
from camosur.brain.review.digest import Item
from camosur.brain.review.page import Live, render_page
from camosur.brain.web.protocol import answer_of, report_key
from camosur.shared.events import NOTICE

LOG = logging.getLogger("brain.review.inbox")


def step(app: App) -> None:
    import_new(app)
    deliver(app)
    backfill(app)
    poll(app)


def poll(app: App) -> None:
    answers(app)
    refresh(app)


def answers(app: App) -> None:
    """Applies and deletes each answer the review page left, in order. One that cannot
    apply is logged and deleted too, so it is not read again."""
    for key, body in app.fetch_answers():
        try:
            check, verdict = _parse(body)
            result = answer.settle(app.store, app.config, check, verdict)
        except (ValueError, CommandError, KeyError) as err:
            LOG.warning(
                "action=review_answer_skipped key=%s reason=%s", key, type(err).__name__
            )
        else:
            LOG.info(
                "action=review_answer check=%s verdict=%s result=%s",
                check,
                verdict,
                result,
            )
        app.drop_answer(key)


def _parse(body: object) -> tuple[int, str]:
    found = answer_of(body)
    if found is None:
        raise ValueError("bad check or verdict")
    return found


def refresh(app: App) -> None:
    """Publishes the newest imported run's page when an import or an answer has changed
    what it shows, or when it was never published."""
    store = app.store
    runtime = store.runtime()
    facts = runtime.get("review_facts")
    if not facts or not runtime.get("review_stale", True):
        return
    documents = [d for d in app.fetch_history() if str(d.get("run")) <= facts["run"]]
    live = Live(
        store.flags(), store.answers(), app.config.review.trust, app.config.zone
    )
    html, hashes = render_page(documents, 0, live)
    app.publish_review(facts["run"], html, hashes)
    store.update_runtime({"review_stale": False})


def backfill(app: App) -> None:
    """Rebuilds the facts of a run imported by a release that stored a summary line
    instead. A run whose artifact cannot be read is left as it is."""
    store = app.store
    runtime = store.runtime()
    run = runtime.get("review_imported")
    if not run or runtime.get("review_facts"):
        return
    document = next((d for d in app.fetch_history() if d.get("run") == run), {})
    if "window" not in document or "channels" not in document:
        return
    store.update_runtime(
        {"review_facts": _facts(document), "review_stale": True},
        remove=("review_summary",),
    )


def import_new(app: App) -> None:
    """Imports each run newer than the last one imported, oldest first."""
    store = app.store
    for document in app.fetch_reviews(store.runtime().get("review_imported", "")):
        try:
            with store.transaction():
                _import(app, document)
        except Exception as err:  # noqa: BLE001 - one bad run must not block the rest
            run = document.get("run")
            LOG.warning(
                "action=review_import_failed run=%s error=%s", run, type(err).__name__
            )
            if run:
                store.update_runtime({"review_imported": run})


def _import(app: App, document: dict) -> None:
    store = app.store
    cases = {c["name"]: c for c in document.get("cases", ())}
    slips: list[Item] = []
    checks: list[Item] = []
    flagged = {_moment_key(f) for f in store.flags()}
    for finding in document["findings"]:
        status = finding.get("status")
        if status not in (calibrate.SLIP, calibrate.CHECK):
            continue
        if _moment_key(finding) in flagged:
            continue
        flagged.add(_moment_key(finding))
        moment = local_time(app.config, epoch_of(finding["anchor_sk"]))
        item = partial(Item, finding["property"], finding["channel"], f"{moment:%H:%M}")
        if status == calibrate.SLIP:
            case = cases.get(finding.get("case"))
            number = store.add_case(case["name"], case) if case else None
            extra = {} if number is None else {"case": number}
            _flag(store, document["run"], finding, status, moment, extra)
            if number is not None:
                slips.append(item(number))
        else:
            flag_id = _flag(store, document["run"], finding, status, moment, {})
            checks.append(item(flag_id))
    facts = _facts(document)
    lines = digest.compose(
        facts["run"],
        facts["hours"],
        facts["bot_lines"],
        slips,
        checks,
        thermostat.apply(
            store, app.config, document["run"], document.get("proposals", ())
        ),
    )
    store.queue_digest(document["run"], lines)
    store.update_runtime(
        {
            "review_imported": document["run"],
            "review_facts": facts,
            "review_report": report_key(document["run"]),
            "review_stale": True,
        }
    )


def _moment_key(item: dict) -> tuple:
    """What makes two findings one: the same property on the same moment of a channel."""
    return item["channel"], item["anchor_sk"], item.get("property")


def _facts(document: dict) -> dict:
    """What `review` and the page keep of a run once its artifact is imported."""
    return {
        "run": document["run"],
        "hours": _hours(document["window"]),
        "bot_lines": {c: v["bot_lines"] for c, v in document["channels"].items()},
    }


def _flag(
    store, run: str, finding: dict, status: str, moment: datetime, extra: dict
) -> int:
    """Stores the finding as a flag and returns its id, which is a check's number."""
    return store.add_flag(
        finding["channel"],
        finding["anchor_sk"],
        finding["note"],
        f"{moment:%Y-%m-%d %H:%M}",
        finding["events"],
        status=status,
        property=finding["property"],
        reason=finding.get("reason", ""),
        run=run,
        network=finding["network"],
        judge_verdict=finding.get("verdict") or "",
        **extra,
    )


def _hours(window: dict) -> int:
    span = datetime.fromisoformat(window["until"]) - datetime.fromisoformat(
        window["since"]
    )
    return round(span.total_seconds() / 3600)


def deliver(app: App) -> None:
    """Queues each waiting digest as NOTICEs to the owner on the first network where the
    owner is in a joined channel, and keeps them queued while the owner is away."""
    store = app.store
    waiting = store.digests()
    if not waiting:
        return
    found = _owner_online(app)
    if found is None:
        return
    network, nick = found
    now = store.clock()
    lines = [outbox.Line(NOTICE, text) for d in waiting for text in d["lines"]]
    times = [COMMAND_STEP * i for i in range(len(lines))]
    with store.transaction():
        store.put_outbox(outbox.items(network, nick, lines, times, now))
        for d in waiting:
            store.delete_digest(d["run"])


def _owner_online(app: App) -> tuple[str, str] | None:
    store = app.store
    runtime = store.runtime()
    for network in app.config.networks:
        owner = identity.effective_owner(
            app.config, runtime, store.auth(network), network
        )
        for pk in store.channel_pks([network]):
            nick = identity.online_nick(store.members(pk), owner)
            if nick is not None:
                return network, nick
    return None
