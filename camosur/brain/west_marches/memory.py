"""A repository in memory: campaigns that live as long as the object."""

from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy

from camosur.brain.west_marches.expedition import Expedition


class MemoryRepository:
    """Items go in and out as copies, as they would through a database."""

    def __init__(self) -> None:
        self._campaigns: dict[str, dict] = {}
        self._pcs: dict[str, dict[str, dict]] = defaultdict(dict)
        self._expeditions: dict[str, dict[str, dict]] = defaultdict(dict)
        self._hexes: dict[str, dict[tuple, dict]] = defaultdict(dict)
        self._journal: dict[str, list[dict]] = defaultdict(list)
        self._depth = 0

    def create_campaign(self, name: str, seed: int, town: str = "town") -> bool:
        """False when the name is taken."""
        if name in self._campaigns:
            return False
        self._campaigns[name] = {"seed": seed, "town": town}
        return True

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._depth:
            yield
            return
        before = deepcopy(self._state())
        self._depth = 1
        try:
            yield
        except BaseException:
            self._restore(before)
            raise
        finally:
            self._depth = 0

    def _state(self) -> tuple:
        return (
            self._campaigns,
            self._pcs,
            self._expeditions,
            self._hexes,
            self._journal,
        )

    def _restore(self, state: tuple) -> None:
        for held, saved in zip(self._state(), state, strict=True):
            held.clear()
            held.update(saved)

    def campaign(self, name: str) -> dict:
        return deepcopy(self._campaigns.get(name, {}))

    def campaign_pcs(self, campaign: str) -> dict[str, dict]:
        return deepcopy(self._pcs[campaign])

    def pc(self, campaign: str, handle: str) -> dict:
        return deepcopy(self._pcs[campaign].get(handle, {}))

    def create_pc(self, campaign: str, handle: str, item: dict) -> bool:
        if handle in self._pcs[campaign]:
            return False
        self._pcs[campaign][handle] = deepcopy(item)
        return True

    def put_pc(self, campaign: str, handle: str, item: dict) -> None:
        self._pcs[campaign][handle] = deepcopy(item)

    def expeditions(self, campaign: str) -> dict[str, Expedition]:
        return {
            id_: Expedition.from_item(deepcopy(item))
            for id_, item in sorted(self._expeditions[campaign].items())
        }

    def put_expedition(self, campaign: str, exp: Expedition) -> None:
        self._expeditions[campaign][exp.id] = deepcopy(exp.item())

    def hexes(self, campaign: str) -> dict[tuple, dict]:
        return deepcopy(self._hexes[campaign])

    def put_hex(self, campaign: str, q: int, r: int, item: dict) -> None:
        self._hexes[campaign][(q, r)] = deepcopy(item)

    def journal(self, campaign: str, limit: int) -> list[dict]:
        newest = sorted(self._journal[campaign], key=lambda item: item["at"])
        return deepcopy(newest[::-1][:limit])

    def add_journal(self, campaign: str, now: float, entry: dict) -> None:
        self._journal[campaign].append({**deepcopy(entry), "at": now})
