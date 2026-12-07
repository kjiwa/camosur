"""What the config readers of both sides share."""

from urllib.parse import urlsplit


class ConfigError(ValueError):
    """A setting the user can fix; the CLI prints it without a traceback."""


def s3_target(out: str) -> tuple[str, str] | None:
    """The bucket and key prefix (empty or ending in a slash) of an `s3://` out, None for
    a directory."""
    if not out.startswith("s3://"):
        return None
    target = urlsplit(out)
    if not target.netloc:
        raise ConfigError(f"{out!r} names no bucket")
    prefix = target.path.strip("/")
    return target.netloc, f"{prefix}/" if prefix else ""
