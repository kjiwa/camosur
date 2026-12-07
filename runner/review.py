"""Where review runs live: written by the job to a directory or an S3 prefix, read back by the
brain from the data bucket, which also publishes the review page there."""

import json
import re
from collections.abc import Callable
from urllib.parse import urlsplit

from brain.app import ignore, no_answers, no_history, no_reviews
from brain.config import Config
from brain.review import artifact
from shared import aws

PREFIX = artifact.PREFIX
OBJECT = artifact.OBJECT
HISTORY = 30  # runs the page draws on, the newest included
ANSWERS = f"{PREFIX}answers/"
RUN_NAME = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{4}Z)?")


def _split(out: str) -> tuple[str, str]:
    """The bucket and the key prefix, empty or ending in a slash, of an `s3://` out."""
    target = urlsplit(out)
    prefix = target.path.strip("/")
    return target.netloc, f"{prefix}/" if prefix else ""


def write(out: str, document: dict) -> str:
    """Writes the artifact under `out`, a directory or `s3://bucket/prefix`, and returns
    where it went."""
    if not out.startswith("s3://"):
        return str(artifact.write(out, document))
    bucket, prefix = _split(out)
    key = f"{prefix}{document['run']}/{OBJECT}"
    aws.client("s3").put_object(
        Bucket=bucket,
        Key=key,
        Body=artifact.render(document).encode(),
        ContentType="application/json",
    )
    return f"s3://{bucket}/{key}"


def review_history(config: Config) -> Callable[[], list[dict]]:
    """The artifacts of the newest `HISTORY` runs, oldest first, from the review bucket; one
    that cannot be read comes back as just its run id."""
    bucket = getattr(getattr(config, "review", None), "bucket", "")
    if not bucket:
        return no_history
    client = aws.client("s3")

    def fetch() -> list[dict]:
        runs = _run_names(client, bucket, PREFIX)[-HISTORY:]
        return [_read(client, bucket, r) for r in runs]

    return fetch


def review_publisher(config: Config) -> Callable[[str, str, tuple[str, ...]], None]:
    """Puts a run's page into the review bucket, beside its artifact, with the CSP hashes of
    its scripts as object metadata."""
    bucket = getattr(getattr(config, "review", None), "bucket", "")
    if not bucket:
        return ignore
    client = aws.client("s3")

    def publish(run: str, html: str, hashes: tuple[str, ...]) -> None:
        client.put_object(
            Bucket=bucket,
            Key=artifact.report_key(run),
            Body=html.encode(),
            ContentType="text/html; charset=utf-8",
            Metadata={"script-hashes": " ".join(hashes)},
        )

    return publish


def review_answers(config: Config) -> Callable[[], list[tuple[str, object]]]:
    """The owner's answers waiting under `review/answers/`, as (key, parsed object); one
    that is not JSON comes back with None."""
    bucket = getattr(getattr(config, "review", None), "bucket", "")
    if not bucket:
        return no_answers
    client = aws.client("s3")

    def fetch() -> list[tuple[str, object]]:
        listed = client.list_objects_v2(Bucket=bucket, Prefix=ANSWERS)
        return [
            (o["Key"], _parse(client, bucket, o["Key"]))
            for o in listed.get("Contents", ())
        ]

    return fetch


def review_answer_dropper(config: Config) -> Callable[[str], None]:
    """Deletes one answer object once the brain has dealt with it."""
    bucket = getattr(getattr(config, "review", None), "bucket", "")
    if not bucket:
        return ignore
    client = aws.client("s3")
    return lambda key: client.delete_object(Bucket=bucket, Key=key)


def _parse(client, bucket: str, key: str) -> object:
    try:
        return json.loads(client.get_object(Bucket=bucket, Key=key)["Body"].read())
    except (client.exceptions.NoSuchKey, ValueError):
        return None


def review_source(config: Config) -> Callable[[str], list[dict]]:
    """The artifacts of the runs after `after`, oldest first, from the review bucket. With
    nothing imported yet, only the newest, so a backlog does not flood the owner."""
    bucket = getattr(getattr(config, "review", None), "bucket", "")
    if not bucket:
        return no_reviews
    client = aws.client("s3")

    def fetch(after: str) -> list[dict]:
        new = [r for r in _run_names(client, bucket, PREFIX) if r > after]
        return [_read(client, bucket, r) for r in (new if after else new[-1:])]

    return fetch


def _run_names(client, bucket: str, prefix: str) -> list[str]:
    """The ids of the runs under `prefix`, oldest first."""
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix=prefix, Delimiter="/"
    )
    return sorted(
        name
        for page in pages
        for p in page.get("CommonPrefixes", ())
        if RUN_NAME.fullmatch(name := p["Prefix"][len(prefix) : -1])
    )


def _read(client, bucket: str, run: str) -> dict:
    """The run's artifact, or just its id when it cannot be read, which the brain's import
    skips past."""
    try:
        body = client.get_object(Bucket=bucket, Key=f"{PREFIX}{run}/{OBJECT}")["Body"]
        return json.loads(body.read())
    except (client.exceptions.ClientError, ValueError):
        return {"run": run}
