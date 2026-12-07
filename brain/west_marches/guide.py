"""How-to text for West Marches tables, built from the command registry and stored state."""

from datetime import datetime
from urllib.parse import quote

from brain.commands.registry import PLAYER, Command, display_summary
from brain.config import Config
from brain.store import Store
from brain.west_marches import expedition, hexmap, journal, sites, town
from brain.west_marches.characters import DEAD, DYING, STABLE, Character
from brain.west_marches.commands import DND_REGISTRY, register_channel_commands
from brain.west_marches.expedition import ACTIVE, DONE, PROPOSED, Expedition
from brain.west_marches.store import CampaignStore, campaign_store
from brain.west_marches.table import srd
from brain.west_marches.tools import REST

JOURNAL_SHOWN = 2
START = "!dnd expedition start"
GO = f"!dnd go <{'|'.join(hexmap.DIRECTIONS)}>"
OFFLINE_NOTE = (
    "No language model, so only commands are played; each Next: line shows what works."
)

GUIDE_COMMANDS = (
    ("character", "new"),
    ("board", ""),
    ("status", ""),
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


def expedition_started(
    exp,
    town: str,
    names: tuple[str, ...] = (),
    target: str | None = None,
    offline: bool = False,
) -> list[str]:
    """Posted to the channel when an expedition sets out."""
    party = ", ".join(names or exp.party)
    pointers = f"{_usage('status', '')} shows where you stand; {_usage('board', '')} lists the contracts."
    act = (
        "Act by typing !dnd followed by what you do; the GM tracks rolls, hexes and HP."
    )
    return [
        f"Expedition {exp.id} sets out from {town}: {exp.goal}. Party: {party}.",
        *([target] if target else []),
        *([OFFLINE_NOTE, pointers] if offline else [f"{act} {pointers}"]),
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


def map_link(config: Config, meta: dict, campaign: str, network: str) -> str | None:
    """`Map:` and the campaign's published page, when pages have a URL."""
    if not config.pages.url:
        return None
    if config.pages_down:
        return "Map: unavailable, the pages server is not listening."
    channel_network = str(meta.get("channel", "")).split("#", 1)[0] or network
    return f"Map: {config.pages.url}/map/{quote(channel_network, safe='')}/{quote(campaign, safe='')}/map.html"


def _usage(noun: str, verb: str) -> str:
    return DND_REGISTRY.usage_of(_lookup(noun, verb))


def _id(exp: Expedition) -> int:
    return int(exp.id)


def _new_character() -> str:
    cmd = _lookup("character", "new")
    return f"Next: {DND_REGISTRY.usage_of(cmd)} ({display_summary(cmd)})"


def _dead_in_expedition() -> str:
    return f"Next: {_usage('expedition', 'leave')} | then {_usage('character', 'new')}"


def _in_town(gs: CampaignStore, campaign: str) -> str:
    proposed = sorted(
        (e for e in gs.expeditions(campaign).values() if e.status == PROPOSED),
        key=_id,
    )
    steps = [f"!dnd expedition join {_id(e)}" for e in proposed]
    return "Next: " + " | ".join(
        [_usage("board", ""), *steps, _usage("expedition", "propose")]
    )


def _leader_name(gs: CampaignStore, campaign: str, exp: Expedition) -> str:
    return gs.pc(campaign, exp.leader).get("name", "the leader")


def _waiting(gs: CampaignStore, campaign: str, exp: Expedition, handle: str) -> str:
    leave = _usage("expedition", "leave")
    if exp.leader == handle:
        return f"Next: {START} | {leave}"
    return f"Next: wait for {_leader_name(gs, campaign, exp)} to run {START} | {leave}"


def _site_here(gs: CampaignStore, campaign: str, exp: Expedition):
    """The site at the party's hex and its stored hex item, or None."""
    item = gs.hexes(campaign).get(exp.hex)
    found = sites.site(gs.campaign(campaign)["seed"], *exp.hex) if item else None
    return (found, item) if found else None


def _downed(pc: Character) -> str | None:
    """The step for a character at 0 hp, who can neither attack nor explore."""
    if pc.status == DYING:
        return "Next: !dnd death save"
    if pc.status == STABLE:
        end = DND_REGISTRY.usage_of(_lookup("expedition", "end"))
        return f"Next: wait to be healed | {end}"
    return None


def _afield(gs: CampaignStore, campaign: str, exp: Expedition) -> str:
    if exp.foes:
        return "Next: " + " | ".join(f"!dnd attack {f['id']}" for f in exp.foes)
    here = _site_here(gs, campaign, exp)
    if here and not sites.cleared(here[1]):
        return f"Next: !dnd explore the {here[0].name}"
    if exp.done:
        end = _lookup("expedition", "end")
        return f"Next: {DND_REGISTRY.usage_of(end)} (go home and collect the bounty)"
    if exp.target is not None and exp.target != exp.hex:
        return f"Next: !dnd go {hexmap.direction(exp.hex, exp.target)}"
    return "Next: act with !dnd followed by what you do, for example !dnd look around"


def _castable(pc: Character, effect: str) -> str | None:
    """The first spell known with the effect and a slot to cast it."""
    for name in pc.spells:
        spell = srd().spells[name]
        level = spell["level"]
        slot = level == 0 or (level <= len(pc.slots) and pc.slots[level - 1] > 0)
        if effect in spell and slot:
            return name
    return None


def _fight_commands(exp: Expedition, pc: Character) -> list[str]:
    commands = [f"!dnd attack {f['id']}" for f in exp.foes]
    if harm := _castable(pc, "damage"):
        commands.append(f"!dnd cast {harm} {exp.foes[0]['id']}")
    if pc.hp < pc.hp_max and (mend := _castable(pc, "heal")):
        commands.append(f"!dnd cast {mend}")
    home = hexmap.direction(exp.hex, hexmap.TOWN_HEX)
    return [*commands, f"!dnd go {home} (flee)"]


def _onward(gs: CampaignStore, campaign: str, exp: Expedition) -> str:
    end = _usage("expedition", "end")
    here = _site_here(gs, campaign, exp)
    if here and not sites.cleared(here[1]):
        return "!dnd explore"
    if exp.done:
        return f"{end} (go home and collect the bounty)"
    if exp.target is not None and exp.target != exp.hex:
        return f"!dnd go {hexmap.direction(exp.hex, exp.target)}"
    return GO


def _by_command(
    gs: CampaignStore, campaign: str, exp: Expedition, handle: str, pc: Character
) -> str:
    """The step afield without a language model: the commands that work here."""
    if exp.foes:
        return "Next: " + " | ".join(_fight_commands(exp, pc))
    onward = _onward(gs, campaign, exp)
    commands = [onward]
    rested = f"{REST}{handle}" in exp.spent
    if pc.hp < pc.hp_max and pc.hit_dice and not rested:
        commands.append("!dnd rest")
    end = _usage("expedition", "end")
    if not onward.startswith(end):
        commands.append(end)
    return "Next: " + " | ".join(commands)


def next_step(
    store: Store, campaign: str, handle: str | None, offline: bool = False
) -> str:
    """One `Next:` line of runnable commands for the player's stored state; `handle` is
    None for a sender with no registered identity."""
    if handle is None:
        return (
            "Next: ask the owner to register your IRC hostmask (person add / mask add)"
        )
    gs = campaign_store(store)
    item = gs.pc(campaign, handle)
    if not item:
        return _new_character()
    mine = gs.open_expedition(campaign, handle)
    pc = Character.from_item(item)
    if pc.status == DEAD:
        return _new_character() if mine is None else _dead_in_expedition()
    if mine is None:
        return _in_town(gs, campaign)
    if mine.status != ACTIVE:
        return _waiting(gs, campaign, mine, handle)
    afield = (
        _by_command(gs, campaign, mine, handle, pc)
        if offline
        else _afield(gs, campaign, mine)
    )
    return _downed(pc) or afield


def _campaign_line(
    gs: CampaignStore, config: Config, campaign: str, network: str
) -> str:
    meta = gs.campaign(campaign)
    line = (
        f"Campaign {campaign}: town {meta.get('town', 'town')}, "
        f"{hexmap.explored(len(gs.hexes(campaign)))}."
    )
    link = map_link(config, meta, campaign, network)
    return f"{line} {link}" if link else line


def _where(gs: CampaignStore, campaign: str, handle: str) -> str:
    mine = gs.open_expedition(campaign, handle)
    if mine is None:
        return "in town"
    named = f"expedition {_id(mine)} ({mine.goal})"
    if mine.status == ACTIVE:
        return f"on {named}"
    return f"in town, in proposed {named}"


def _sheet_line(gs: CampaignStore, campaign: str, pc: Character, handle: str) -> str:
    state = "" if pc.status == "alive" else f", {pc.status}"
    return (
        f"{pc.name}: level {pc.level} {pc.race} {pc.class_}, hp {pc.hp}/{pc.hp_max}, "
        f"{pc.xp} xp, {_where(gs, campaign, handle)}{state}."
    )


def target_line(gs: CampaignStore, campaign: str, exp: Expedition) -> str | None:
    """The contract's site, where it lies from the party, how far it is cleared and what
    clearing it pays."""
    if exp.target is None:
        return None
    q, r = exp.target
    item = gs.hexes(campaign).get(exp.target)
    stage = item["stage"] if item else 0
    name = sites.site(gs.campaign(campaign)["seed"], q, r).name
    paid = town.bounty(srd(), exp.target)
    return (
        f"Target: {name} at {q},{r}, {hexmap.bearing(exp.target, exp.hex)}, "
        f"stage {stage}/{len(sites.KINDS)}, {town.bounty_text(paid)}."
    )


def _position_line(exp: Expedition) -> str | None:
    if exp.hex == hexmap.TOWN_HEX:
        return None
    q, r = exp.hex
    return f"Party at {q},{r}, {hexmap.way_home(exp.hex)}."


def _afield_lines(gs: CampaignStore, campaign: str, handle: str) -> list[str]:
    mine = gs.open_expedition(campaign, handle)
    if mine is None or mine.status != ACTIVE:
        return []
    lines = [_position_line(mine), target_line(gs, campaign, mine)]
    return [line for line in lines if line]


def _last_expedition(
    gs: CampaignStore, config: Config, campaign: str, handle: str
) -> str | None:
    done = [
        e
        for e in gs.expeditions(campaign).values()
        if e.status == DONE and handle in e.party
    ]
    if not done:
        return None
    last = max(done, key=_id)
    returned = datetime.fromtimestamp(last.ended, config.zone).strftime("%Y-%m-%d")
    return (
        f"Your last expedition: {expedition.summary(srd(), last)} Returned {returned}."
    )


def _player_lines(
    gs: CampaignStore, config: Config, campaign: str, handle: str
) -> list[str]:
    item = gs.pc(campaign, handle)
    sheet = (
        _sheet_line(gs, campaign, Character.from_item(item), handle)
        if item
        else "You have no character yet."
    )
    afield = _afield_lines(gs, campaign, handle)
    last = _last_expedition(gs, config, campaign, handle)
    entries = gs.journal(campaign, JOURNAL_SHOWN)
    return [
        sheet,
        *afield,
        *([last] if last else []),
        *(f"Journal: {journal.line(e, e['at'], config.zone)}" for e in entries),
    ]


def status(
    store: Store, config: Config, campaign: str, handle: str | None, network: str
) -> list[str]:
    """The `!dnd status` recap: the campaign, the sender, what happened, the next step."""
    gs = campaign_store(store)
    lines = [_campaign_line(gs, config, campaign, network)]
    if handle is not None:
        lines += _player_lines(gs, config, campaign, handle)
    return [*lines, next_step(store, campaign, handle, config.offline)]
