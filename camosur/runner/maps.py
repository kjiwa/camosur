"""Map publishing under `out`."""

from collections.abc import Callable

from camosur.brain.app import ignore
from camosur.brain.config import Config
from camosur.runner.store import open_store

PREFIX = "map"


def map_publisher(
    config: Config,
) -> Callable[[str, dict[str, tuple[bytes, str]]], None]:
    """Publishes under `<out>/map`, or `ignore` without an `out`."""
    if not config.out:
        return ignore
    store = open_store(config.out, config.aws.region)

    def publish(key: str, files: dict[str, tuple[bytes, str]]) -> None:
        for relpath, (body, ctype) in files.items():
            html = ctype.startswith("text/html")
            store.put(
                f"{PREFIX}/{key}/{relpath}",
                body,
                ctype,
                cache_control="no-cache" if html else "public, max-age=60",
            )

    return publish
