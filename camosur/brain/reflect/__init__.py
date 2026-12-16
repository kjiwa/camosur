"""Nightly reflection on the day's lines; its logs go to the `brain.reflect` logger."""

import logging

LOG = logging.getLogger("brain.reflect")


def log_drop(kind: str, reason: str) -> None:
    """One dropped item of the list `kind`, without its text or whose it was."""
    LOG.info("reflect drop list=%s reason=%s", kind, reason)
