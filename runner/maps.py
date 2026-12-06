"""Map publishing backends: atomic filesystem directory or S3-compatible object storage."""

import os
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from brain.app import ignore
from brain.config import Config, MapConfig
from shared import aws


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
    cfg: MapConfig, client_factory: Callable[..., object]
) -> Callable[[str, dict[str, tuple[bytes, str]]], None]:
    kwargs: dict[str, str] = {}
    if cfg.region:
        kwargs["region_name"] = cfg.region
    if cfg.endpoint_url:
        kwargs["endpoint_url"] = cfg.endpoint_url
    client = client_factory("s3", **kwargs)
    prefix = cfg.prefix.strip("/")

    def publish(key: str, files: dict[str, tuple[bytes, str]]) -> None:
        key_s = "/".join(_safe_parts(key))
        for relpath, (body, ctype) in files.items():
            rel_s = "/".join(_safe_parts(relpath))
            obj_key = f"{prefix}/{key_s}/{rel_s}" if prefix else f"{key_s}/{rel_s}"
            client.put_object(
                Bucket=cfg.bucket,
                Key=obj_key,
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
    """Build the map publishing callback for `config.map`, or `ignore` when disabled."""
    cfg = getattr(config, "map", None)
    if cfg is None:
        return ignore
    if cfg.directory:
        return _filesystem_publisher(cfg.directory)
    if cfg.bucket:
        return _s3_publisher(cfg, client_factory or aws.client)
    return ignore
