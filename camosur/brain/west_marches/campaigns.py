"""The rules every repository shares for a campaign's expeditions: who may be in which."""

from collections.abc import Mapping
from dataclasses import replace

from camosur.brain.west_marches.characters import Character
from camosur.brain.west_marches.expedition import ACTIVE, DONE, Expedition
from camosur.brain.west_marches.repository import Repository


def open_targets(repo: Repository, campaign: str) -> set[tuple]:
    """The target hexes of the proposed and active expeditions."""
    return {
        e.target
        for e in repo.expeditions(campaign).values()
        if e.status != DONE and e.target is not None
    }


def open_expedition(repo: Repository, campaign: str, handle: str) -> Expedition | None:
    """The handle's proposed or active expedition."""
    return next(
        (
            e
            for e in repo.expeditions(campaign).values()
            if e.status != DONE and handle in e.party
        ),
        None,
    )


def create_expedition(repo: Repository, campaign: str, exp: Expedition) -> Expedition:
    """Writes the expedition under the campaign's next id and returns it with that id."""
    with repo.transaction():
        ids = repo.expeditions(campaign)
        numbered = replace(exp, id=f"{max(map(int, ids), default=0) + 1:04d}")
        repo.put_expedition(campaign, numbered)
    return numbered


def save_expedition(
    repo: Repository, campaign: str, exp: Expedition, pcs: Mapping[str, Character]
) -> bool:
    """Writes the expedition and its PCs together; False, writing nothing, when it
    would be a second active expedition or seat a handle in two open ones."""
    with repo.transaction():
        others = [e for e in repo.expeditions(campaign).values() if e.id != exp.id]
        if exp.status == ACTIVE and any(e.status == ACTIVE for e in others):
            return False
        if exp.status != DONE and any(
            e.status != DONE and set(e.party) & set(exp.party) for e in others
        ):
            return False
        repo.put_expedition(campaign, exp)
        for handle, character in pcs.items():
            repo.put_pc(campaign, handle, character.item())
    return True
