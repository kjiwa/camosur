"""Applies the review's chattiness proposals inside the owner's bounds."""

import logging

from brain.config import CHATTINESS_NAMES
from brain.review.digest import Tuned
from brain.store import Store
from brain.transport import fold as casefold
from shared.keys import channel_id

LOG = logging.getLogger(__name__)

# The job runs daily, so one review move a day is one step per run.
STEP_SECONDS = 86400


def apply(store: Store, config, proposals: list[dict]) -> list[Tuned]:
    """Moves each proposed channel one level and returns what moved. Pinned channels,
    channels the review moved in the last day and moves the bounds clamp away are skipped."""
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
            if tuned := _move(store, config, joined[key], proposal):
                moved.append(tuned)
    return moved


def _move(store: Store, config, item: dict, proposal: dict) -> Tuned | None:
    network, name = item["network"], item["name"]
    if _recent(store, network, name):
        return None
    old = item["chattiness"]
    new = _clamp(old + proposal["step"], config.review)
    if (new - old) * proposal["step"] <= 0:
        return None
    store.put_channel(network, name, {"chattiness": new})
    number = store.add_knob(network, name, old, new, "review", proposal["reason"])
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


def _recent(store: Store, network: str, name: str) -> bool:
    last = store.last_review_move(network, name)
    return last is not None and store.clock() - last < STEP_SECONDS


def _clamp(level: int, review) -> int:
    return min(max(level, review.chattiness_floor), review.chattiness_ceiling)
