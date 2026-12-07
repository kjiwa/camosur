"""Map publishing under `out`: an atomic filesystem directory or S3."""

import os
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from brain.app import ignore
from brain.config import Config
from shared import aws
from shared.config import s3_target

PREFIX = "map"


def _safe_parts(value: str) -> tuple[str, ...]:
    if "\x00" in value or value.startswith("/"):
        raise ValueError(f"invalid map path: {value!r}")
    parts = PurePosixPath(value).parts
    if not parts or any(part in ("", ".", "..") or "\\" in part for part in parts):
        raise ValueError(f"invalid map path: {value!r}")
    return parts


def _filesystem_publisher(
    directory: str,
) -> Callable[[str, dict[str, tuple[bytes, str]]], None]:
    root = Path(directory).resolve()

    def publish(key: str, files: dict[str, tuple[bytes, str]]) -> None:
        key_parts = _safe_parts(key)
        base = root.joinpath(*key_parts)
        for relpath, (body, _ctype) in files.items():
            rel_parts = _safe_parts(relpath)
            dest = base.joinpath(*rel_parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".map-")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(body)
                os.replace(tmp_name, dest)
            except BaseException:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise

    return publish


def _s3_publisher(
    client, bucket: str, prefix: str
) -> Callable[[str, dict[str, tuple[bytes, str]]], None]:
    def publish(key: str, files: dict[str, tuple[bytes, str]]) -> None:
        key_s = "/".join(_safe_parts(key))
        for relpath, (body, ctype) in files.items():
            rel_s = "/".join(_safe_parts(relpath))
            client.put_object(
                Bucket=bucket,
                Key=f"{prefix}/{key_s}/{rel_s}",
                Body=body,
                ContentType=ctype,
                CacheControl=(
                    "no-cache"
                    if ctype.startswith("text/html")
                    else "public, max-age=60"
                ),
            )

    return publish


def map_publisher(
    config: Config, client_factory: Callable[..., object] | None = None
) -> Callable[[str, dict[str, tuple[bytes, str]]], None]:
    """Publishes under `<out>/map`, or `ignore` without an `out`."""
    if not config.out:
        return ignore
    target = s3_target(config.out)
    if target is None:
        return _filesystem_publisher(str(Path(config.out) / PREFIX))
    bucket, prefix = target
    factory = client_factory or aws.client
    client = factory("s3", region_name=config.aws.region or None)
    return _s3_publisher(client, bucket, f"{prefix}{PREFIX}")
