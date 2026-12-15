"""Where a campaign lives: the reads and writes the game's core needs, and no rule about them."""

from contextlib import AbstractContextManager
from typing import Protocol

from camosur.brain.west_marches.expedition import Expedition


class Repository(Protocol):
    def transaction(self) -> AbstractContextManager[None]:
        """Writes inside commit together, or none do when the block raises; a block
        inside another joins it."""
        ...

    def campaign(self, name: str) -> dict: ...

    def campaign_pcs(self, campaign: str) -> dict[str, dict]:
        """The campaign's PC items keyed by handle."""
        ...

    def pc(self, campaign: str, handle: str) -> dict: ...

    def create_pc(self, campaign: str, handle: str, item: dict) -> bool:
        """False, writing nothing, when the handle has a PC in the campaign."""
        ...

    def put_pc(self, campaign: str, handle: str, item: dict) -> None: ...

    def expeditions(self, campaign: str) -> dict[str, Expedition]:
        """The campaign's expeditions keyed by id."""
        ...

    def put_expedition(self, campaign: str, exp: Expedition) -> None: ...

    def hexes(self, campaign: str) -> dict[tuple, dict]:
        """The discovered hexes keyed by (q, r)."""
        ...

    def put_hex(self, campaign: str, q: int, r: int, item: dict) -> None: ...

    def journal(self, campaign: str, limit: int) -> list[dict]:
        """The newest entries first, each with its `at` time."""
        ...

    def add_journal(self, campaign: str, now: float, entry: dict) -> None: ...
