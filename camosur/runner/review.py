"""Review runs under `review/` in `out`: the job writes them, the brain reads them back and
publishes the review page beside them."""

import json
import re
from collections.abc import Callable

from camosur.brain.app import ignore, no_answers, no_history, no_reviews
from camosur.brain.config import Config
from camosur.brain.review import artifact
from camosur.brain.web.protocol import ANSWERS_PREFIX, report_key
from camosur.runner.store import ObjectStore, open_store

PREFIX = artifact.PREFIX
HISTORY = 30  # runs the page draws on, the newest included
RUN_NAME = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{4}Z)?")


def _store(config: Config) -> ObjectStore | None:
    return open_store(config.out, config.aws.region) if config.out else None


def write(out: str, document: dict) -> str:
    """Writes the artifact under `out`, a directory or `s3://bucket/prefix`, and returns
    where it went."""
    return open_store(out).put(
        artifact.object_key(document["run"]),
        artifact.render(document).encode(),
        "application/json",
    )


def review_history(config: Config) -> Callable[[], list[dict]]:
    """The artifacts of the newest `HISTORY` runs, oldest first; one that cannot be read
    comes back as just its run id."""
    store = _store(config)
    if store is None:
        return no_history

    def fetch() -> list[dict]:
        return [_read(store, r) for r in _run_names(store)[-HISTORY:]]

    return fetch


def review_publisher(config: Config) -> Callable[[str, str, tuple[str, ...]], None]:
    """Puts a run's page beside its artifact, with the CSP hashes of its scripts as object
    metadata."""
    store = _store(config)
    if store is None:
        return ignore

    def publish(run: str, html: str, hashes: tuple[str, ...]) -> None:
        store.put(
            report_key(run),
            html.encode(),
            "text/html; charset=utf-8",
            metadata={"script-hashes": " ".join(hashes)},
        )

    return publish


def review_answers(config: Config) -> Callable[[], list[tuple[str, object]]]:
    """The owner's answers waiting under `review/answers/`, as (key, parsed object); one
    that is not JSON comes back with None."""
    store = _store(config)
    if store is None:
        return no_answers

    def fetch() -> list[tuple[str, object]]:
        return [(key, _parse(store, key)) for key in store.keys(ANSWERS_PREFIX)]

    return fetch


def review_answer_dropper(config: Config) -> Callable[[str], None]:
    """Deletes one answer object once the brain has dealt with it."""
    store = _store(config)
    return ignore if store is None else store.delete


def _parse(store: ObjectStore, key: str) -> object:
    try:
        found = store.get(key)
        return None if found is None else json.loads(found.body)
    except ValueError:
        return None


def review_source(config: Config) -> Callable[[str], list[dict]]:
    """The artifacts of the runs after `after`, oldest first. With nothing imported yet,
    only the newest, so a backlog does not flood the owner."""
    store = _store(config)
    if store is None:
        return no_reviews

    def fetch(after: str) -> list[dict]:
        new = [r for r in _run_names(store) if r > after]
        return [_read(store, r) for r in (new if after else new[-1:])]

    return fetch


def _run_names(store: ObjectStore) -> list[str]:
    """The ids of the runs, oldest first."""
    return [name for name in store.folders(PREFIX) if RUN_NAME.fullmatch(name)]


def _read(store: ObjectStore, run: str) -> dict:
    """The run's artifact, or just its id when it cannot be read, which the brain's import
    skips past."""
    try:
        found = store.get(artifact.object_key(run))
        if found is not None:
            return json.loads(found.body)
    except (*store.errors, ValueError):
        pass
    return {"run": run}
