"""The GM's prompt: the persona's voice, the rules of the table and the table's state.

No life notes or directives: the GM knows the party, the map and the expedition's own talk.
"""

from collections.abc import Mapping, Sequence

from margrave import hexmap, sites, srd, town
from margrave.characters import ALIVE, DYING, Character
from margrave.table import Table

from camosur.brain import context, outbox
from camosur.brain.limits import LIMITS
from camosur.brain.persona import Persona
from camosur.brain.west_marches import ACTIVITY
from camosur.brain.west_marches.commands import DND_REGISTRY

MAX_LINES = 2
OPENING_LINES = 3
TALK_LINES = 30
LOG_LINES = 10
RULES = f"""\
You are the game master of a West Marches table, running an expedition in this IRC channel. The rules live in tools, not in your head:
- Every roll, hit, wound, spell, rest, move, encounter and search goes through a tool. Never invent a roll, a result or a stat.
- XP from defeated foes is pooled in the expedition pot and awarded only upon safe return to town; never narrate XP as gained or level-ups mid-expedition.
- Code prints every roll, damage number and HP total to the players before your story. Always follow the tools with the story: what the characters see and what changed. State no numbers, and never ask a player to roll.
- You describe the world. Never ask the players to describe a place or where a foe stands.
- Act only for the players whose lines you are answering and for their hirelings, whom you play outside a fight: each living hireling acts through the same tools, briefly, serving its hirer. In a fight code acts for the hirelings when the round ends. Never decide what a player's character does. A dead or dying character does not act.
- Call the tools an action needs first, then answer once with what happened. Code rolls the foes' attacks and the death saves: tell one only from its result, and never say a foe struck or a save was made without one.
- A turn gives each character one action and one bonus action.
- A stated attempt that could fail ("I try to jump across", a climb, sneaking past) is enough: call check at once with a DC you set, 10 easy, 15 moderate, 20 hard, then tell what happened. Do not ask how they go about it or offer options first.
- A trap or hazard: first call check with a saving throw ("dex save", "con save") for each character it threatens, and only then call damage for those who fail. Never call damage for a trap without its save.
- Code moves the party when a player says go, flee or return, and the move is listed under "Done by code this turn"; never move the party in the story without a move result, and never contradict one. State no coordinates and do not describe what lies in other hexes; code prints them.
- What code did this turn, listed under "Done by code this turn", is done: narrate its arrival from the party's place and never restate a refusal, such as that the party already moved.
- To investigate, enter or search a site (ruins, cave, shrine, tower, lair), call explore.
- Call encounter only when the story brings danger, never to fill a pause. If a tool refuses a call, change it or answer without it; do not repeat a refused call.
- Call a player's character by name every time, never by race or class: write "Brom swings", not "the dwarf swings" or "the fighter swings". Players read an epithet as a stranger.
- If a player gives a vague prompt (such as "roll"), frame the immediate stakes and offer two or three concrete options for what to do next.
- Answer in plain ASCII text at most {MAX_LINES} short lines, with no markup and no /me. (Use a player's plain nick only when addressing them out of character; never wrap a nick in angle brackets such as <carol>.) Stay in the fiction; a grim joke after a bad roll is welcome. Reply {outbox.SILENCE} if there is nothing to say."""


def _system(persona: Persona, self_nick: str | None = None) -> str:
    return "\n\n".join(
        part
        for part in [
            context.identity(persona, self_nick),
            persona.activity_prompt(ACTIVITY),
            LIMITS,
            RULES,
        ]
        if part
    )


def build_opening(
    persona: Persona,
    table: Table,
    town_name: str,
    rumors: list[str],
    max_context_tokens: int | None = None,
    self_nick: str | None = None,
) -> tuple[str, list[dict]]:
    """Prompt for the GM's opening scene right as an expedition leaves town."""
    system = _system(persona, self_nick)
    exp = table.expedition
    rumor_block = (
        "Rumors heard in town:\n" + "\n".join(f"- {r}" for r in rumors)
        if rumors
        else ""
    )
    parts = [
        f"Expedition {exp.id} just set out from {town_name}: {exp.goal}",
        _here(table),
        _contract(table),
        _party(table),
        rumor_block,
        _opening_task(exp.target is not None, town_name),
    ]
    message = "\n\n".join(p for p in parts if p)
    if max_context_tokens is not None:
        message = context.fit_events(
            system, lambda _ev: message, [], 0, max_context_tokens
        )
    return system, [{"role": "user", "content": message}]


def build(
    persona: Persona,
    table: Table,
    heard: list[dict],
    talk: list[dict],
    self_nick: str,
    max_context_tokens: int | None = None,
    done: Sequence[str] = (),
    playing: bool = False,
) -> tuple[str, list[dict]]:
    """`heard` are the lines being answered, `talk` the expedition's own recent lines,
    `done` the result lines of what code did this turn, with their asides, `playing`
    whether free text is left for the GM to play."""
    system = _system(persona, self_nick)
    exp = table.expedition
    # Beside this turn's, earlier results get told as if they were new.
    resolved = bool(done) and not playing
    head = [
        f"Expedition {exp.id}: {exp.goal}",
        _here(table),
        _contract(table),
        _foes(table),
        _party(table),
        "" if resolved else _results(table),
        _done(done, resolved),
    ]
    tail = "Lines to answer:\n" + context.render_transcript(heard, self_nick)

    def render_body(talk_events: list[dict]) -> str:
        sections = [
            *head,
            "Table talk:\n"
            + context.render_transcript(talk_events, self_nick, TALK_LINES),
            tail,
        ]
        return "\n\n".join(s for s in sections if s)

    message = context.fit_events(
        system,
        render_body,
        context.reading_order(talk, heard),
        TALK_LINES,
        max_context_tokens,
    )
    return system, [{"role": "user", "content": message}]


def _done(done: Sequence[str], resolved: bool) -> str:
    if not done:
        return ""
    only = (
        " Tell only what is listed here, in this order, a hit as a hit and a miss as a "
        "miss. Earlier turns are over."
    )
    return (
        "Done by code this turn, before you answer:\n"
        + "\n".join(f"- {line}" for line in done)
        + "\nThis is already done: narrate it from the party's place and do not repeat or retry it."
        + (only if resolved else "")
    )


def _here(table: Table) -> str:
    at = table.expedition.hex
    if at == hexmap.TOWN_HEX:
        place = "the town hex, where the map begins"
    else:
        place = _hex(table, at) + f", ring {hexmap.distance(at)} from town"
    around = ", ".join(
        f"{heading} {_label(table.hexes.get(neighbour))}"
        for heading, neighbour in hexmap.neighbours(*at).items()
    )
    home = (
        ""
        if at == hexmap.TOWN_HEX
        else f"\nTown: {hexmap.bearing(hexmap.TOWN_HEX, at)}."
    )
    return f"The party is at {at[0]},{at[1]}: {place}.{home}\nAround: {around}."


def _opening_task(contract: bool, town_name: str) -> str:
    grounding = (
        f"Introduce the contract as a game master would: who in {town_name} wants the "
        "site cleared and why, and what is said of it. Name the site as given and keep "
        "to the contract's goal; invent no other site or quarry. State its bearing and "
        "bounty only as given above. "
        if contract
        else "Ground it in the goal, surroundings and rumors. "
    )
    return (
        f"This once, set the opening scene in up to {OPENING_LINES} short lines as the "
        f"party steps out from {town_name}. {grounding}End with a concrete hook "
        f"inviting the players to act (by typing {DND_REGISTRY.prefix} followed by what "
        "they do). Each "
        "line is one IRC message: a sentence or two, never a paragraph, and no blank "
        "lines. Do not invent rolls, counts, distances or prices, in digits or words."
    )


def _contract(table: Table) -> str:
    """The site the party was hired to clear, from where the party stands; empty for an
    expedition without a contract."""
    exp = table.expedition
    if exp.target is None:
        return ""
    q, r = exp.target
    site = sites.site(table.seed, q, r)
    assert site is not None  # a contract's target is a hex with a site
    return (
        f"Contract target: {site.name} at {q},{r}, {town.terms(exp.target, exp.hex)}."
    )


def _hex(table: Table, at: tuple) -> str:
    item = table.hexes[at]
    found = sites.site(table.seed, *at)
    feature = f", {item['feature']}" if item["feature"] else ""
    if found:
        feature += f" ({found.name}, stage {item['stage']}/{len(sites.KINDS)})"
    notes = item.get("notes", [])
    shown = f"; notes: {'; '.join(notes)}" if notes else ""
    return hexmap.TERRAIN_NAMES[item["terrain"]] + feature + shown


def _label(item: dict | None) -> str:
    return hexmap.TERRAIN_NAMES[item["terrain"]] if item else "unexplored"


def _foes(table: Table) -> str:
    if not table.expedition.foes:
        return "Foes: none standing."
    lines = []
    for foe in table.expedition.foes:
        monster = srd.bundled().monsters[foe["name"]]
        attacks = ", ".join(a["name"] for a in monster["attacks"])
        lines.append(
            f"- {foe['id']}: {foe['name']} hp {foe['hp']}/{foe['hp_max']}, "
            f"AC {monster['ac']}, attacks: {attacks}"
        )
    return "Foes standing here, in the fight now:\n" + "\n".join(lines)


def _party(table: Table) -> str:
    return "Party:\n" + "\n".join(_character(c, table.pcs) for c in table.pcs.values())


def _character(c: Character, pcs: Mapping[str, Character]) -> str:
    scores = " ".join(f"{k} {v}" for k, v in c.abilities.items())
    hired = f"hireling of {pcs[c.hirer].name}, " if c.hirer else ""
    parts = [
        f"{c.name}, {hired}{c.class_} level {c.level}, "
        f"hp {c.hp}/{c.hp_max}, AC {c.ac}, {scores}"
    ]
    parts.append(f"hit dice {c.hit_dice}d{srd.bundled().classes[c.class_]['hit_die']}")
    if c.status != ALIVE:
        parts.append(_condition(c))
    if c.slots:
        parts.append("spell slots " + "/".join(map(str, c.slots)))
    if c.spells:
        parts.append("spells " + ", ".join(c.spells))
    left = [f"{name} {n}" for name, n in c.uses.items()]
    if left:
        parts.append("uses left: " + ", ".join(left))
    parts.append("carries " + ", ".join(_item(n, q) for n, q in c.gear.items()))
    return "- " + "; ".join(parts)


def _condition(c: Character) -> str:
    if c.status != DYING:
        return c.status
    return f"dying, {c.death_successes} death saves made and {c.death_failures} failed"


def _item(name: str, quantity: int) -> str:
    return name if quantity == 1 else f"{name} x{quantity}"


def _results(table: Table) -> str:
    log = table.expedition.log[-LOG_LINES:]
    return "Results so far:\n" + "\n".join(f"- {line}" for line in log) if log else ""
