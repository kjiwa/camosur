"""The objects under `out`, in a directory or an S3 prefix. A key is a `/`-separated path
relative to `out`; a listing prefix ends with `/`."""

import json
import os
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import NamedTuple, Protocol

from camosur.shared import aws
from camosur.shared.config import s3_target


class Object(NamedTuple):
    body: bytes
    metadata: Mapping[str, str]


class ObjectStore(Protocol):
    # What a read of an existing object can raise.
    errors: tuple[type[Exception], ...]

    def put(
        self,
        key: str,
        body: bytes,
        content_type: str,
        *,
        cache_control: str = "",
        metadata: Mapping[str, str] | None = None,
    ) -> str:
        """Stores the object whole or not at all and returns where it went."""

    def get(self, key: str) -> Object | None:
        """The object, None when there is none."""

    def keys(self, prefix: str) -> list[str]:
        """Every key under `prefix`, sorted."""

    def folders(self, prefix: str) -> list[str]:
        """The names one level under `prefix` that hold objects, sorted."""

    def delete(self, key: str) -> None:
        """Removes the object, if there is one."""


def safe_parts(key: str) -> list[str]:
    """The parts of `key`. Rejects what could leave the root, and hidden names, which the
    directory store keeps for itself."""
    parts = key.split("/")
    if any(not p or p.startswith(".") or "\\" in p or "\x00" in p for p in parts):
        raise ValueError(f"invalid store path: {key!r}")
    return parts


def _replace(path: Path, body: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(body)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _sidecar(path: Path) -> Path:
    return path.with_name(f".{path.name}.meta")


class DirectoryStore:
    """Files under one directory. `content_type` and `cache_control` are the server's to
    derive; metadata sits in a hidden file beside its object."""

    errors = (OSError,)

    def __init__(self, root: str):
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        return self.root.joinpath(*safe_parts(key))

    def put(self, key, body, content_type, *, cache_control="", metadata=None) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if metadata:
            _replace(_sidecar(path), json.dumps(dict(metadata)).encode())
        else:
            _sidecar(path).unlink(missing_ok=True)
        _replace(path, body)
        return str(path)

    def get(self, key: str) -> Object | None:
        path = self._path(key)
        try:
            body = path.read_bytes()
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return None
        sidecar = _sidecar(path)
        metadata = json.loads(sidecar.read_bytes()) if sidecar.exists() else {}
        return Object(body, metadata)

    def _files(self, directory: Path) -> Iterator[Path]:
        for path in directory.rglob("*"):
            hidden = any(p.startswith(".") for p in path.relative_to(directory).parts)
            if not hidden and path.is_file():
                yield path

    def keys(self, prefix: str) -> list[str]:
        base = self._path(prefix.removesuffix("/"))
        return sorted(p.relative_to(self.root).as_posix() for p in self._files(base))

    def folders(self, prefix: str) -> list[str]:
        base = self._path(prefix.removesuffix("/"))
        if not base.is_dir():
            return []
        return sorted(
            child.name
            for child in base.iterdir()
            if not child.name.startswith(".")
            and next(self._files(child), None) is not None
        )

    def delete(self, key: str) -> None:
        path = self._path(key)
        path.unlink(missing_ok=True)
        _sidecar(path).unlink(missing_ok=True)


class S3Store:
    def __init__(self, client, bucket: str, prefix: str):
        self.client = client
        self.bucket = bucket
        self.prefix = prefix

    @property
    def errors(self) -> tuple[type[Exception], ...]:
        return (self.client.exceptions.ClientError,)

    def put(self, key, body, content_type, *, cache_control="", metadata=None) -> str:
        full = self.prefix + "/".join(safe_parts(key))
        extra = {"CacheControl": cache_control} if cache_control else {}
        if metadata:
            extra["Metadata"] = dict(metadata)
        self.client.put_object(
            Bucket=self.bucket,
            Key=full,
            Body=body,
            ContentType=content_type,
            **extra,
        )
        return f"s3://{self.bucket}/{full}"

    def get(self, key: str) -> Object | None:
        try:
            found = self.client.get_object(Bucket=self.bucket, Key=self.prefix + key)
        except self.client.exceptions.NoSuchKey:
            return None
        return Object(found["Body"].read(), found.get("Metadata", {}))

    def _pages(self, prefix: str, **kwargs) -> Iterator[dict]:
        paginator = self.client.get_paginator("list_objects_v2")
        return paginator.paginate(
            Bucket=self.bucket, Prefix=self.prefix + prefix, **kwargs
        )

    def keys(self, prefix: str) -> list[str]:
        return sorted(
            found["Key"].removeprefix(self.prefix)
            for page in self._pages(prefix)
            for found in page.get("Contents", ())
        )

    def folders(self, prefix: str) -> list[str]:
        full = self.prefix + prefix
        return sorted(
            found["Prefix"].removeprefix(full).removesuffix("/")
            for page in self._pages(prefix, Delimiter="/")
            for found in page.get("CommonPrefixes", ())
        )

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self.prefix + key)


def open_store(out: str, region: str = "") -> ObjectStore:
    """The store of `out`, a directory or `s3://bucket/prefix`."""
    target = s3_target(out)
    if target is None:
        return DirectoryStore(out)
    return S3Store(aws.client("s3", region_name=region or None), *target)
