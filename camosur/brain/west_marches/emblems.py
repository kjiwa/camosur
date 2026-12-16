"""Decorative emblems for the page, one per SRD monster type."""

from camosur.brain.west_marches import assets

TYPE_EMBLEMS = {
    "humanoid": "figure",
    "beast": "paw",
    "undead": "skull",
    "giant": "club",
    "monstrosity": "claw",
}


def emblem(monster_type: str) -> str:
    return assets.template("emblem.html").substitute(shape=TYPE_EMBLEMS[monster_type])
