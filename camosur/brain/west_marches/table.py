"""The table a GM turn plays on: the active expedition, its party, the hexes and the dice."""

from dataclasses import dataclass, field, replace
from functools import cache
from random import Random

from camosur.brain.store import Store
from camosur.brain.west_marches import expedition, journal, loot, town
from camosur.brain.west_marches.characters import DEAD, Character
from camosur.brain.west_marches.expedition import Expedition
from camosur.brain.west_marches.srd import SRD_DIR, Srd
from camosur.brain.west_marches.store import CampaignStore, campaign_store


@cache
def srd() -> Srd:
    return Srd.load(SRD_DIR)


@dataclass(frozen=True)
class Table:
    """One GM turn's state. `pcs` holds the players and then the hirelings, `actors`
    the handles whose lines are being answered and their hirelings, `touched` the hexes to write back, `ending` set when the party should go home.
    `acted` tallies what each actor and foe has spent this turn and `hirelings_turn` is
    set while the round's end plays them; neither is stored."""

    campaign: str
    seed: int
    rng: Random
    now: float
    expedition: Expedition
    pcs: dict[str, Character]
    hexes: dict[tuple, dict]
    actors: frozenset[str]
    touched: frozenset[tuple] = frozenset()
    ending: bool = False
    moved: bool = False
    death_saved: frozenset[str] = frozenset()
    acted: dict[tuple[str, str], int] = field(default_factory=dict)
    hirelings_turn: bool = False


def load(
    store: Store,
    campaign: str,
    exp: Expedition,
    rng: Random,
    now: float,
    actors: frozenset[str],
) -> Table:
    gs = campaign_store(store)
    return Table(
        campaign=campaign,
        seed=gs.campaign(campaign)["seed"],
        rng=rng,
        now=now,
        expedition=exp,
        pcs=_party(store, campaign, exp),
        hexes=gs.hexes(campaign),
        actors=actors | expedition.hirelings_of(exp, actors),
    )


def _party(store: Store, campaign: str, exp: Expedition) -> dict[str, Character]:
    players = {
        handle: item
        for handle, item in campaign_store(store).campaign_pcs(campaign).items()
        if handle in exp.party
    }
    return {
        key: Character.from_item(item)
        for key, item in {**players, **exp.hirelings}.items()
    }


def _write(
    gs: CampaignStore, campaign: str, exp: Expedition, pcs: dict[str, Character]
) -> bool:
    """Saves the players as PCs and the hirelings inside the expedition."""
    exp = expedition.with_sheets(exp, pcs)
    players = {h: c for h, c in pcs.items() if h not in exp.hirelings}
    return gs.save_expedition(campaign, exp, players)


def save(store: Store, table: Table) -> bool:
    """Writes the expedition, its party and the touched hexes together; False, writing
    nothing, when the expedition can no longer be saved."""
    gs = campaign_store(store)
    with store.transaction():
        if not _write(gs, table.campaign, table.expedition, table.pcs):
            return False
        for q, r in table.touched:
            gs.put_hex(table.campaign, q, r, table.hexes[(q, r)])
    return True


def stamp(table: Table) -> Table:
    """The table with its expedition marked as having had a party turn now, unpaused."""
    return replace(
        table,
        expedition=replace(table.expedition, last_turn=table.now, paused=False),
    )


def settle(store: Store, table: Table, author: str) -> bool:
    """`save`, then the party goes home when the turn ended the expedition."""
    if not save(store, table):
        return False
    if table.ending:
        ended = expedition.with_sheets(table.expedition, table.pcs)
        bring_home(store, table.campaign, ended, table.now, author=author)
    return True


def contracts(store: Store, campaign: str) -> list[town.Contract]:
    """The contracts on the board: sites not cleared and not an open expedition's target."""
    gs = campaign_store(store)
    seed = gs.campaign(campaign)["seed"]
    return town.board(seed, gs.hexes(campaign), gs.open_targets(campaign))


def _returned(exp: Expedition, pcs: dict[str, Character]) -> tuple:
    """The finished expedition and its party home. A contract is completed, and its bounty
    paid, only when a player comes home alive."""
    survived = any(c.status != DEAD and c.hirer is None for c in pcs.values())
    if not (exp.done and survived):
        return replace(exp, done=False), expedition.returned(srd(), exp, pcs)
    paid = town.bounty(srd(), exp.target)
    exp = expedition.add_xp(exp, paid.xp)
    back = expedition.returned(srd(), exp, pcs)
    return exp, loot.share(back, paid.cp).pcs


def bring_home(
    store: Store, campaign: str, exp: Expedition, now: float, author: str = "GM"
) -> bool:
    """Ends the active expedition: the party returns to town with its share of the xp, and
    of the bounty when its contract is done, and the journal gets a code-only summary.
    False when the expedition changed first."""
    gs = campaign_store(store)
    ended = expedition.end(exp, now)
    ended, back = _returned(ended, _party(store, campaign, ended))
    entry = journal.entry(author, expedition.summary(srd(), ended), ended.id)
    with store.transaction():
        if not _write(gs, campaign, ended, back):
            return False
        gs.add_journal(campaign, now, entry)
    return True
