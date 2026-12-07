"""The brain's side of a run: its findings become flags and cases, its digest goes to the
owner when the owner is online."""

import logging
from datetime import datetime
from functools import partial

from brain import identity, outbox
from brain.app import App
from brain.lines import epoch_of, local_time
from brain.outbox import COMMAND_STEP
from brain.review import artifact, calibrate, digest, thermostat
from brain.review.digest import Item
from shared.events import NOTICE

LOG = logging.getLogger(__name__)


def step(app: App) -> None:
    import_new(app)
    deliver(app)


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
    for finding in document["findings"]:
        status = finding.get("status")
        if status not in (calibrate.SLIP, calibrate.CHECK):
            continue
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
    lines = digest.compose(
        document["run"],
        _hours(document["window"]),
        {c: v["bot_lines"] for c, v in document["channels"].items()},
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
            "review_summary": lines[0],
            "review_report": artifact.report_key(document["run"]),
        }
    )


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
