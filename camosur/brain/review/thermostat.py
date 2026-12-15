"""Applies the review's chattiness proposals inside the owner's bounds."""

import logging

from camosur.brain.config import CHATTINESS_NAMES
from camosur.brain.review.artifact import run_date
from camosur.brain.review.digest import Tuned
from camosur.brain.store import Store
from camosur.brain.transport import fold as casefold
from camosur.shared.keys import channel_id

LOG = logging.getLogger("brain.review.thermostat")


def apply(store: Store, config, run: str, proposals: list[dict]) -> list[Tuned]:
    """Moves each proposed channel of review run `run` one level and returns what moved.
    Pinned channels, channels a run of the same or a later date already moved, and moves
    the bounds clamp away are skipped."""
    joined = store.channels(config.networks, config.default_chattiness_for)
    pinned = {
        channel_id(i["network"], casefold(i["name"]))
        for i in store.channel_items()
        if i.get("pinned")
    }
    moved = []
    for proposal in proposals:
        key = channel_id(proposal["network"], casefold(proposal["channel"]))
        if key in joined and key not in pinned:
            if tuned := _move(store, config, run, joined[key], proposal):
                moved.append(tuned)
    return moved


def _move(store: Store, config, run: str, item: dict, proposal: dict) -> Tuned | None:
    network, name = item["network"], item["name"]
    if _moved_by_date(store, network, name, run):
        return None
    old = item["chattiness"]
    new = _clamp(old + proposal["step"], config.review)
    if (new - old) * proposal["step"] <= 0:
        return None
    store.put_channel(network, name, {"chattiness": new})
    number = store.add_knob(network, name, old, new, "review", proposal["reason"], run)
    LOG.info(
        "action=thermostat channel=%s/%s old=%d new=%d move=%d share=%.3f",
        network,
        name,
        old,
        new,
        number,
        proposal["share"],
    )
    return Tuned(
        name,
        CHATTINESS_NAMES[old],
        CHATTINESS_NAMES[new],
        proposal["reason"],
        number,
    )


def _moved_by_date(store: Store, network: str, name: str, run: str) -> bool:
    last = store.last_review_run(network, name)
    return bool(last) and run_date(last) >= run_date(run)


def _clamp(level: int, review) -> int:
    return min(max(level, review.chattiness_floor), review.chattiness_ceiling)
