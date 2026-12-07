"""Where review runs live: written by the job to a directory or an S3 prefix, read back by the
brain from under an `s3://` out, which also publishes the review page there."""

import json
import re
from collections.abc import Callable
from typing import NamedTuple

from brain.app import ignore, no_answers, no_history, no_reviews
from brain.config import Config
from brain.review import artifact
from shared import aws
from shared.config import s3_target

PREFIX = artifact.PREFIX
OBJECT = artifact.OBJECT
HISTORY = 30  # runs the page draws on, the newest included
ANSWERS = "answers/"
RUN_NAME = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{4}Z)?")


class Runs(NamedTuple):
    """The `review/` prefix of an `s3://` out."""

    client: object
    bucket: str
    prefix: str


def _runs(config: Config) -> Runs | None:
    target = s3_target(config.out)
    if target is None:
        return None
    bucket, prefix = target
    client = aws.client("s3", region_name=config.aws.region or None)
    return Runs(client, bucket, f"{prefix}{PREFIX}")


def write(out: str, document: dict) -> str:
    """Writes the artifact under `out`, a directory or `s3://bucket/prefix`, and returns
    where it went."""
    target = s3_target(out)
    if target is None:
        return str(artifact.write(out, document))
    bucket, prefix = target
    key = f"{prefix}{document['run']}/{OBJECT}"
    aws.client("s3").put_object(
        Bucket=bucket,
        Key=key,
        Body=artifact.render(document).encode(),
        ContentType="application/json",
    )
    return f"s3://{bucket}/{key}"


def review_history(config: Config) -> Callable[[], list[dict]]:
    """The artifacts of the newest `HISTORY` runs, oldest first; one that cannot be read
    comes back as just its run id."""
    runs = _runs(config)
    if runs is None:
        return no_history

    def fetch() -> list[dict]:
        return [_read(runs, r) for r in _run_names(runs)[-HISTORY:]]

    return fetch


def review_publisher(config: Config) -> Callable[[str, str, tuple[str, ...]], None]:
    """Puts a run's page beside its artifact, with the CSP hashes of its scripts as object
    metadata."""
    runs = _runs(config)
    if runs is None:
        return ignore

    def publish(run: str, html: str, hashes: tuple[str, ...]) -> None:
        runs.client.put_object(
            Bucket=runs.bucket,
            Key=f"{runs.prefix}{run}/{artifact.REPORT}",
            Body=html.encode(),
            ContentType="text/html; charset=utf-8",
            Metadata={"script-hashes": " ".join(hashes)},
        )

    return publish


def review_answers(config: Config) -> Callable[[], list[tuple[str, object]]]:
    """The owner's answers waiting under `review/answers/`, as (key, parsed object); one
    that is not JSON comes back with None."""
    runs = _runs(config)
    if runs is None:
        return no_answers

    def fetch() -> list[tuple[str, object]]:
        listed = runs.client.list_objects_v2(
            Bucket=runs.bucket, Prefix=f"{runs.prefix}{ANSWERS}"
        )
        return [(o["Key"], _parse(runs, o["Key"])) for o in listed.get("Contents", ())]

    return fetch


def review_answer_dropper(config: Config) -> Callable[[str], None]:
    """Deletes one answer object once the brain has dealt with it."""
    runs = _runs(config)
    if runs is None:
        return ignore
    return lambda key: runs.client.delete_object(Bucket=runs.bucket, Key=key)


def _parse(runs: Runs, key: str) -> object:
    try:
        body = runs.client.get_object(Bucket=runs.bucket, Key=key)["Body"]
        return json.loads(body.read())
    except (runs.client.exceptions.NoSuchKey, ValueError):
        return None


def review_source(config: Config) -> Callable[[str], list[dict]]:
    """The artifacts of the runs after `after`, oldest first. With nothing imported yet,
    only the newest, so a backlog does not flood the owner."""
    runs = _runs(config)
    if runs is None:
        return no_reviews

    def fetch(after: str) -> list[dict]:
        new = [r for r in _run_names(runs) if r > after]
        return [_read(runs, r) for r in (new if after else new[-1:])]

    return fetch


def _run_names(runs: Runs) -> list[str]:
    """The ids of the runs, oldest first."""
    pages = runs.client.get_paginator("list_objects_v2").paginate(
        Bucket=runs.bucket, Prefix=runs.prefix, Delimiter="/"
    )
    return sorted(
        name
        for page in pages
        for p in page.get("CommonPrefixes", ())
        if RUN_NAME.fullmatch(name := p["Prefix"][len(runs.prefix) : -1])
    )


def _read(runs: Runs, run: str) -> dict:
    """The run's artifact, or just its id when it cannot be read, which the brain's import
    skips past."""
    try:
        key = f"{runs.prefix}{run}/{OBJECT}"
        body = runs.client.get_object(Bucket=runs.bucket, Key=key)["Body"]
        return json.loads(body.read())
    except (runs.client.exceptions.ClientError, ValueError):
        return {"run": run}
