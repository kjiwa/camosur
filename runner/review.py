"""Where review runs live: written by the job to a directory or an S3 prefix, read back by the
brain from the data bucket."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from brain.app import no_reviews
from brain.config import Config
from brain.review import artifact, page
from shared import aws

PREFIX = artifact.PREFIX
OBJECT = artifact.OBJECT
HISTORY = 30  # runs the page draws on, the new one included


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


class Earlier(NamedTuple):
    documents: list[dict]
    unreadable: int


def write_report(out: str, document: dict) -> str:
    """Writes report.html beside the run's artifact, drawn from the run and the earlier
    ones under the same `out`, and returns where it went."""
    if out.startswith("s3://"):
        return _put_report(out, document)
    earlier = _earlier_local(Path(out), document["run"])
    path = Path(out) / document["run"] / artifact.REPORT
    path.write_text(_render(earlier, document))
    return str(path)


def _render(earlier: Earlier, document: dict) -> str:
    return page.render_page([*earlier.documents, document], earlier.unreadable)


def _earlier_local(out: Path, run: str) -> Earlier:
    runs = sorted(p.name for p in out.iterdir() if p.is_dir() and p.name < run)

    def read(name: str) -> dict:
        return json.loads((out / name / OBJECT).read_text())

    return _load(runs[-(HISTORY - 1) :], read, (OSError, ValueError))


def _put_report(out: str, document: dict) -> str:
    bucket, prefix = _split(out)
    client = aws.client("s3")
    runs = [n for n in _run_names(client, bucket, prefix) if n < document["run"]]

    def read(name: str) -> dict:
        body = client.get_object(Bucket=bucket, Key=f"{prefix}{name}/{OBJECT}")
        return json.loads(body["Body"].read())

    errors = (client.exceptions.ClientError, ValueError)
    earlier = _load(runs[-(HISTORY - 1) :], read, errors)
    key = f"{prefix}{document['run']}/{artifact.REPORT}"
    client.put_object(
        Bucket=bucket,
        Key=key,
        Body=_render(earlier, document).encode(),
        ContentType="text/html; charset=utf-8",
    )
    return f"s3://{bucket}/{key}"


def _load(names: list[str], read: Callable[[str], dict], errors: tuple) -> Earlier:
    documents, unreadable = [], 0
    for name in names:
        try:
            documents.append(read(name))
        except errors:
            unreadable += 1
    return Earlier(documents, unreadable)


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
        p["Prefix"][len(prefix) : -1]
        for page in pages
        for p in page.get("CommonPrefixes", ())
    )


def _read(client, bucket: str, run: str) -> dict:
    """The run's artifact, or just its id when it cannot be read, which the brain's import
    skips past."""
    try:
        body = client.get_object(Bucket=bucket, Key=f"{PREFIX}{run}/{OBJECT}")["Body"]
        return json.loads(body.read())
    except (client.exceptions.ClientError, ValueError):
        return {"run": run}
