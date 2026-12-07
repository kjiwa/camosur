"""West Marches store: campaigns, player characters, expeditions, hexes, and journal."""

import re
import uuid
from collections.abc import Mapping
from dataclasses import replace

from brain.store import Store
from brain.store.base import Base
from brain.store.common import strip
from brain.transport import fold as casefold
from brain.west_marches.characters import Character
from brain.west_marches.expedition import ACTIVE, DONE, Expedition
from shared.keys import (
    CAMPAIGN_PREFIX,
    PC_PREFIX,
    campaign_pk,
    chan_pk,
    iso,
    pc_sk,
    person_pk,
    split_id,
)

EXPEDITION_PREFIX = "EXP#"
HEX_PREFIX = "HEX#"
JOURNAL_PREFIX = "JOURNAL#"
TILES_TRIED = "TILES_TRIED"


def _channel_meta_pk(channel: str) -> str:
    network, name = split_id(channel)
    return chan_pk(network, casefold(name))


class CampaignStore(Base):
    """Plugin-owned store wrapper over `Db` for West Marches state."""

    def campaign(self, name: str) -> dict:
        return strip(self.db.get(campaign_pk(name), "META"))

    def campaigns(self) -> dict[str, dict]:
        """Every campaign's META keyed by name, open and closed."""
        return {
            item["pk"].removeprefix(CAMPAIGN_PREFIX): strip(item)
            for item in self.db.with_pk_prefix(CAMPAIGN_PREFIX, "META")
        }

    def create_campaign(
        self, name: str, channel: str, created: str, seed: int, town: str
    ) -> bool:
        """Opens the campaign on a channel id that has none; False if the name or channel is taken."""
        meta = {
            "channel": channel,
            "created": created,
            "seed": seed,
            "town": town,
        }
        with self.db.transaction():
            pk = _channel_meta_pk(channel)
            item = self.db.get(pk, "META")
            if item is None or "campaign" in item:
                return False
            if not self.db.put_new(campaign_pk(name), "META", meta):
                return False
            self.db.update(pk, "META", {"campaign": name})
        return True

    def close_campaign(self, name: str, channel: str, closed: str) -> bool:
        """Marks the campaign closed and frees its channel; False if it is not open there."""
        with self.db.transaction():
            meta = self.db.get(campaign_pk(name), "META")
            pk = _channel_meta_pk(channel)
            item = self.db.get(pk, "META")
            if meta is None or "closed" in meta:
                return False
            if item is None or item.get("campaign") != name:
                return False
            self.db.update(campaign_pk(name), "META", {"closed": closed})
            self.db.update(pk, "META", {}, remove=("campaign",))
        return True

    def delete_campaign(self, name: str) -> bool:
        """Removes a closed campaign's partition and player PC pointers; False if open or missing."""
        pk = campaign_pk(name)
        with self.db.transaction():
            meta = self.db.get(pk, "META")
            if meta is None or "closed" not in meta:
                return False
            items = self.db.between(pk)
            for item in items:
                if item["sk"].startswith(PC_PREFIX):
                    handle = item["sk"].removeprefix(PC_PREFIX)
                    self.db.delete(person_pk(handle), pc_sk(name))
                self.db.delete(pk, item["sk"])
        return True

    def campaign_at(self, pk: str) -> str | None:
        """The open campaign of a channel's event pk, or None."""
        meta = self.db.get(pk, "META")
        return meta.get("campaign") if meta else None

    def pc(self, campaign: str, handle: str) -> dict:
        return strip(self.db.get(campaign_pk(campaign), pc_sk(handle)))

    def campaign_pcs(self, campaign: str) -> dict[str, dict]:
        """The campaign's PCs keyed by handle."""
        items = self.db.prefixed(campaign_pk(campaign), PC_PREFIX)
        return {item["sk"].removeprefix(PC_PREFIX): strip(item) for item in items}

    def pc_campaigns(self, handle: str) -> list[str]:
        items = self.db.prefixed(person_pk(handle), PC_PREFIX)
        return [item["sk"].removeprefix(PC_PREFIX) for item in items]

    def create_pc(self, campaign: str, handle: str, item: dict) -> bool:
        """Writes the PC and its pointer together; False if the handle has a PC there."""
        with self.db.transaction():
            if not self.db.put_new(campaign_pk(campaign), pc_sk(handle), item):
                return False
            self.db.put_new(person_pk(handle), pc_sk(campaign), {})
        return True

    def put_pc(self, campaign: str, handle: str, item: dict) -> None:
        self.db.put(campaign_pk(campaign), pc_sk(handle), item)

    def expedition(self, campaign: str, id_: str) -> Expedition | None:
        item = self.db.get(campaign_pk(campaign), f"{EXPEDITION_PREFIX}{id_}")
        return Expedition.from_item(strip(item)) if item else None

    def expeditions(self, campaign: str) -> dict[str, Expedition]:
        """The campaign's expeditions keyed by id."""
        items = self.db.prefixed(campaign_pk(campaign), EXPEDITION_PREFIX)
        return {
            item["sk"].removeprefix(EXPEDITION_PREFIX): Expedition.from_item(
                strip(item)
            )
            for item in items
        }

    def open_targets(self, campaign: str) -> set[tuple]:
        """The target hexes of the proposed and active expeditions."""
        return {
            e.target
            for e in self.expeditions(campaign).values()
            if e.status != DONE and e.target is not None
        }

    def open_expedition(self, campaign: str, handle: str) -> Expedition | None:
        """The handle's proposed or active expedition."""
        return next(
            (
                e
                for e in self.expeditions(campaign).values()
                if e.status != DONE and handle in e.party
            ),
            None,
        )

    def create_expedition(self, campaign: str, exp: Expedition) -> Expedition:
        """Writes the expedition under the campaign's next id and returns it with that id."""
        with self.db.transaction():
            ids = self.expeditions(campaign)
            numbered = replace(exp, id=f"{max(map(int, ids), default=0) + 1:04d}")
            self.db.put(
                campaign_pk(campaign),
                f"{EXPEDITION_PREFIX}{numbered.id}",
                numbered.item(),
            )
        return numbered

    def save_expedition(
        self, campaign: str, exp: Expedition, pcs: Mapping[str, Character]
    ) -> bool:
        """Writes the expedition and its PCs together; False, writing nothing, when it
        would be a second active expedition or seat a handle in two open ones."""
        with self.db.transaction():
            others = [e for e in self.expeditions(campaign).values() if e.id != exp.id]
            if exp.status == ACTIVE and any(e.status == ACTIVE for e in others):
                return False
            if exp.status != DONE and any(
                e.status != DONE and set(e.party) & set(exp.party) for e in others
            ):
                return False
            self.db.put(
                campaign_pk(campaign), f"{EXPEDITION_PREFIX}{exp.id}", exp.item()
            )
            for handle, character in pcs.items():
                self.put_pc(campaign, handle, character.item())
        return True

    def hexes(self, campaign: str) -> dict[tuple, dict]:
        """The discovered hexes keyed by (q, r)."""
        items = self.db.prefixed(campaign_pk(campaign), HEX_PREFIX)
        return {
            tuple(map(int, item["sk"].removeprefix(HEX_PREFIX).split(","))): strip(item)
            for item in items
        }

    def put_hex(self, campaign: str, q: int, r: int, item: dict) -> None:
        self.db.put(campaign_pk(campaign), f"{HEX_PREFIX}{q},{r}", item)

    def journal(self, campaign: str, limit: int) -> list[dict]:
        """The newest entries first, each with its `at` time."""
        items = self.db.between(
            campaign_pk(campaign),
            JOURNAL_PREFIX,
            JOURNAL_PREFIX + "\U0010ffff",
            newest=True,
            limit=limit,
        )
        return [strip(item) for item in items]

    def add_journal(self, campaign: str, now: float, entry: dict) -> None:
        sk = f"{JOURNAL_PREFIX}{iso(now)}#{uuid.uuid4().hex[:8]}"
        self.db.put(campaign_pk(campaign), sk, {**entry, "at": now})

    def forget_player(self, handle: str) -> None:
        """Deletes the player's PCs and pointers and scrubs the handle and character
        names from the campaigns' expeditions, journal and hexes."""
        with self.db.transaction():
            for campaign in self.pc_campaigns(handle):
                pc = self.pc(campaign, handle)
                hired = self._hireling_names(campaign, handle)
                tokens = (
                    (handle, pc["name"], *hired) if pc.get("name") else (handle, *hired)
                )
                self.db.delete(campaign_pk(campaign), pc_sk(handle))
                self.db.delete(person_pk(handle), pc_sk(campaign))
                self._scrub_expeditions(campaign, handle, tokens)
                self._scrub_journal(campaign, tokens, hired)
                self._scrub_hexes(campaign, tokens)

    def _scrub_expeditions(
        self, campaign: str, handle: str, tokens: tuple[str, ...]
    ) -> None:
        for exp in self.expeditions(campaign).values():
            scrubbed = _without(exp, handle, self.clock(), tokens)
            if scrubbed != exp:
                self.db.put(
                    campaign_pk(campaign),
                    f"{EXPEDITION_PREFIX}{exp.id}",
                    scrubbed.item(),
                )

    def _hireling_names(self, campaign: str, handle: str) -> tuple[str, ...]:
        return tuple(
            item["name"]
            for exp in self.expeditions(campaign).values()
            for item in (*exp.hirelings.values(), *exp.departed.values())
            if item["hirer"] == handle
        )

    def _scrub_journal(
        self, campaign: str, tokens: tuple[str, ...], hired: tuple[str, ...]
    ) -> None:
        for item in self.db.prefixed(campaign_pk(campaign), JOURNAL_PREFIX):
            by_player = item.get("author_handle") in tokens or item["author"] in tokens
            if by_player or any(_names(n, item["text"]) for n in hired):
                self.db.delete(item["pk"], item["sk"])

    def _scrub_hexes(self, campaign: str, tokens: tuple[str, ...]) -> None:
        for (q, r), item in self.hexes(campaign).items():
            notes = [
                n
                for n in item.get("notes", [])
                if not any(_names(t, n) for t in tokens)
            ]
            if notes != item.get("notes", []):
                self.put_hex(campaign, q, r, {**item, "notes": notes})

    def tile(self, campaign: str, name: str) -> dict | None:
        return self.db.get(campaign_pk(campaign), f"TILE#{name}")

    def tile_tried(self, campaign: str) -> float:
        """When a tile was last attempted, 0 for never."""
        item = self.db.get(campaign_pk(campaign), TILES_TRIED)
        return float(item["at"]) if item else 0.0

    def put_tile_tried(self, campaign: str, at: float) -> None:
        self.db.put(campaign_pk(campaign), TILES_TRIED, {"at": at})

    def put_tile(
        self, campaign: str, name: str, data_b64: str, content_type: str
    ) -> None:
        self.db.put(
            campaign_pk(campaign),
            f"TILE#{name}",
            {"data": data_b64, "content_type": content_type},
        )


def campaign_store(store: Store) -> CampaignStore:
    """Wraps a core `Store`'s database and clock in a `CampaignStore`."""
    return CampaignStore(store.db, store.clock)


def _names(handle: str, text: str) -> bool:
    pattern = rf"(?<!\w){re.escape(handle)}(?!\w)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _without(
    exp: Expedition,
    handle: str,
    now: float,
    tokens: tuple[str, ...] = (),
) -> Expedition:
    """The expedition with the handle out of its party, leader, hirelings and log;
    one left with no party and not done ends."""
    scrub_tokens = tokens or (handle,)
    party = tuple(h for h in exp.party if h != handle)
    leader = exp.leader if exp.leader != handle else next(iter(party), "")
    scrubbed = replace(
        exp,
        party=party,
        leader=leader,
        hirelings={k: v for k, v in exp.hirelings.items() if v["hirer"] != handle},
        departed={k: v for k, v in exp.departed.items() if v["hirer"] != handle},
        log=tuple(
            line for line in exp.log if not any(_names(t, line) for t in scrub_tokens)
        ),
    )
    if not party and exp.status != DONE:
        return replace(scrubbed, status=DONE, ended=now)
    return scrubbed
