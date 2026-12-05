"""Decorative inline SVG emblems for the page, one per SRD monster type."""

SHAPES = {
    "figure": (
        '<circle cx="12" cy="7" r="3.5"/><path d="M5 21c0-5.5 3-8 7-8s7 2.5 7 8z"/>'
    ),
    "paw": (
        '<ellipse cx="12" cy="16" rx="5" ry="4"/><circle cx="5" cy="11" r="2"/>'
        '<circle cx="9" cy="6.5" r="2"/><circle cx="15" cy="6.5" r="2"/>'
        '<circle cx="19" cy="11" r="2"/>'
    ),
    "skull": (
        '<path d="M12 3a8 8 0 0 0-8 8c0 3 1.5 4.5 3 5.5V21h10v-4.5c1.5-1 3-2.5 3-5.5'
        'a8 8 0 0 0-8-8z"/><circle cx="9" cy="11" r="1.8"/><circle cx="15" cy="11" r="1.8"/>'
        '<path d="M10 21v-3M14 21v-3"/>'
    ),
    "club": '<path d="M5 20l9-9"/><path d="M13 4l7 7-3 3-7-7z"/>',
    "claw": '<path d="M6 4c3 5 3 11 0 16M12 4c3 5 3 11 0 16M18 4c3 5 3 11 0 16"/>',
}

TYPE_EMBLEMS = {
    "humanoid": "figure",
    "beast": "paw",
    "undead": "skull",
    "giant": "club",
    "monstrosity": "claw",
}


def emblem(monster_type: str) -> str:
    return (
        '<svg class="emblem" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
        f"{SHAPES[TYPE_EMBLEMS[monster_type]]}</svg>"
    )
