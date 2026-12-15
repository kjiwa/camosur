"""Random bot turns, which measure what the detectors miss."""

import random


def pick(turns: list[dict], count: int, rng: random.Random) -> list[dict]:
    """Up to `count` of the turns that spoke, drawn without repeats."""
    spoke = [t for t in turns if t.get("said", 0) > 0]
    return rng.sample(spoke, min(count, len(spoke)))
