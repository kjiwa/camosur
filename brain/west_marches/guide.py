"""How-to text for West Marches tables, built from the command registry."""

from brain.commands.registry import PLAYER, Command, display_summary
from brain.west_marches.commands import DND_REGISTRY, register_channel_commands

GUIDE_COMMANDS = (
    ("character", "new"),
    ("expedition", "propose"),
    ("expedition", "join"),
    ("expedition", "start"),
    ("help", ""),
)


def _lookup(noun: str, verb: str) -> Command:
    register_channel_commands()

    for cmd in DND_REGISTRY.commands:
        if cmd.noun == noun and cmd.verb == verb and cmd.audience in (PLAYER, "both"):
            return cmd
    raise LookupError(f"missing player command {noun} {verb}".strip())


def steps(nick: str) -> list[str]:
    """How-to lines derived from the registry's own usages and summaries."""
    lines = [
        f"Before playing, ask the owner to register your IRC hostmask (person add / mask add) so {nick} recognizes you, then type in this channel:"
    ]
    for noun, verb in GUIDE_COMMANDS:
        cmd = _lookup(noun, verb)
        lines.append(f"{DND_REGISTRY.usage_of(cmd)}: {display_summary(cmd)}")
    return lines


def announcement(name: str, town: str, nick: str) -> list[str]:
    """Posted to the channel when a campaign is created."""
    return [
        f"West Marches campaign {name} is open here (starting town: {town}).",
        *steps(nick),
    ]


def expedition_started(exp, town: str, names: tuple[str, ...] = ()) -> list[str]:
    """Posted to the channel when an expedition sets out."""
    party = ", ".join(names or exp.party)
    return [
        f"Expedition {exp.id} sets out from {town}: {exp.goal}. Party: {party}.",
        "Act with !dnd <action> in this channel; the GM tracks rolls, hexes and HP.",
    ]


def table_note(campaign: str, town: str, nick: str) -> str:
    """System section for chat in a campaign channel with no active expedition."""
    how = "\n".join(f"- {line}" for line in steps(nick))
    return (
        f"This channel hosts the West Marches D&D 5e campaign {campaign} (town: {town}), "
        "but no expedition is active right now. You are just chatting, not running a game "
        "turn: never invent characters, missions, dice rolls, rules or command names. If "
        "someone asks how to play or start, tell them no expedition is active and quote "
        f"the exact command `!dnd character new` from this list:\n{how}"
    )
