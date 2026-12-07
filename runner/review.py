"""Where review runs live: written by the job to a directory or an S3 prefix, read back by the
brain from the data bucket."""

import json
from collections.abc import Callable
from urllib.parse import urlsplit

from brain.app import no_reviews
from brain.config import Config
from brain.review import artifact
from shared import aws

PREFIX = "review/"
OBJECT = "artifact.json"


def write(out: str, document: dict) -> str:
    """Writes the artifact under `out`, a directory or `s3://bucket/prefix`, and returns
    where it went."""
    if not out.startswith("s3://"):
        return str(artifact.write(out, document))
    target = urlsplit(out)
    key = "/".join(p for p in (target.path.strip("/"), document["run"], OBJECT) if p)
    aws.client("s3").put_object(
        Bucket=target.netloc,
        Key=key,
        Body=artifact.render(document).encode(),
        ContentType="application/json",
    )
    return f"s3://{target.netloc}/{key}"


def review_source(config: Config) -> Callable[[str], list[dict]]:
    """The artifacts of the runs after `after`, oldest first, from the review bucket. With
    nothing imported yet, only the newest, so a backlog does not flood the owner."""
    bucket = getattr(getattr(config, "review", None), "bucket", "")
    if not bucket:
        return no_reviews
    client = aws.client("s3")

    def fetch(after: str) -> list[dict]:
        listed = client.list_objects_v2(Bucket=bucket, Prefix=PREFIX, Delimiter="/")
        runs = sorted(
            p["Prefix"][len(PREFIX) : -1] for p in listed.get("CommonPrefixes", ())
        )
        new = [r for r in runs if r > after]
        return [_read(client, bucket, r) for r in (new if after else new[-1:])]

    return fetch


def _read(client, bucket: str, run: str) -> dict:
    body = client.get_object(Bucket=bucket, Key=f"{PREFIX}{run}/{OBJECT}")["Body"]
    return json.loads(body.read())
