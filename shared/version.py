"""Package version lookup from installed distribution metadata."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version


def package_version() -> str:
    """Returns the installed `camosur` distribution version, or `'dev'`."""
    try:
        return version("camosur")
    except PackageNotFoundError:
        return "dev"
