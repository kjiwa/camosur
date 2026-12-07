"""The thermostat's proposals: a step toward the typical person's share of a room's talk."""

from brain.review.share import Share

KNOB = "chattiness"


def propose(shares: dict[str, Share]) -> list[dict]:
    """One chattiness step per channel whose camosur share lies outside the quartile band of
    each person's share: down above it, up below it. Silent rooms and rooms camosur has not
    spoken in have no measure to act on."""
    return [
        _proposal(key, share, step)
        for key, share in shares.items()
        if share.people and share.bot and (step := _step(share))
    ]


def _step(share: Share) -> int:
    if share.bot > share.high:
        return -1
    return 1 if share.bot < share.low else 0


def _proposal(key: str, share: Share, step: int) -> dict:
    network, _, channel = key.partition("/")
    return {
        "network": network,
        "channel": channel,
        "knob": KNOB,
        "step": step,
        "share": share.bot,
        "band": [share.low, share.high],
        "reason": (
            f"I made {share.bot:.0%} of lines, a typical person {share.median:.0%} "
            f"({share.low * 100:.0f}-{share.high:.0%}) over 7d"
        ),
    }
