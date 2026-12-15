"""Expeditions: a party's proposal, start, log and return, as pure transitions."""

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace

from camosur.brain.west_marches import characters, rules, town
from camosur.brain.west_marches.characters import ALIVE, Character
from camosur.brain.west_marches.srd import Srd
from camosur.brain.west_marches.text import TextPolicy

PROPOSED = "proposed"
ACTIVE = "active"
DONE = "done"
DEFAULT_IDLE_S = 3 * 3600
LOG_MAX = 60
GOAL_MAX = 100
MAX_HIRELINGS = 2
HIRE_PREFIX = "hire:"
TUPLE_FIELDS = ("party", "hex", "log", "foes", "spent", "target", "camped")


class ExpeditionError(ValueError):
    pass


@dataclass(frozen=True)
class Expedition:
    id: str
    leader: str
    party: tuple
    goal: str
    status: str = PROPOSED
    hex: tuple = (0, 0)
    started: float | None = None
    ended: float | None = None
    log: tuple = ()
    xp: int = 0
    foes: tuple = ()
    loots: int = 0
    spent: tuple = ()
    target: tuple | None = None
    done: bool = False
    hirelings: dict = field(default_factory=dict)
    departed: dict = field(default_factory=dict)  # kept for `forget` to find the names
    camped: tuple = ()  # who has had a long rest on this expedition
    last_turn: float | None = None
    paused: bool = False  # the budget closed the table; ends at the next party turn

    def item(self) -> dict:
        data = asdict(self)
        for key in TUPLE_FIELDS:
            if data[key] is not None:
                data[key] = list(data[key])
        return data

    @classmethod
    def from_item(cls, item: dict) -> "Expedition":
        data = dict(item)
        for key in TUPLE_FIELDS:
            if data.get(key) is not None:
                data[key] = tuple(data[key])
        return cls(**data)


def _require_free(handle: str, others, name: str | None = None) -> None:
    for e in others:
        if e.status != DONE and handle in e.party:
            raise ExpeditionError(f"{name or handle} is already in expedition {e.id}")


def _require_status(exp: Expedition, status: str) -> None:
    if exp.status != status:
        raise ExpeditionError(f"expedition {exp.id} is not {status}")


def _require_member(exp: Expedition, handle: str) -> None:
    if handle not in exp.party:
        raise ExpeditionError(f"{handle} is not in expedition {exp.id}")


def propose(
    id_: str,
    leader: str,
    goal: str,
    others,
    target: tuple | None = None,
    name: str | None = None,
    *,
    policy: TextPolicy,
) -> Expedition:
    goal = goal.strip()
    if not goal or len(goal) > GOAL_MAX or not all(" " <= c <= "~" for c in goal):
        raise ExpeditionError(f"a goal is 1 to {GOAL_MAX} printable ASCII characters")
    if policy.names_someone(goal):
        raise ExpeditionError("a goal cannot carry a personal identifier")
    _require_free(leader, others, name)
    return Expedition(id_, leader, (leader,), goal, target=target)


def _taken(name: str, taken) -> bool:
    return name.casefold() in {n.casefold() for n in taken}


def join(exp: Expedition, handle: str, others, name: str | None = None) -> Expedition:
    _require_status(exp, PROPOSED)
    _require_free(handle, (exp, *others), name)
    hired = {item["name"] for item in exp.hirelings.values()}
    for own in (name or handle, handle):
        if _taken(own, hired):
            raise ExpeditionError(f"the name {own} is taken in expedition {exp.id}")
    return replace(exp, party=exp.party + (handle,))


def leave(exp: Expedition, handle: str, now: float) -> Expedition:
    if exp.status == DONE:
        raise ExpeditionError(f"expedition {exp.id} is done")
    _require_member(exp, handle)
    exp = drop_hirelings(exp, hirelings_of(exp, frozenset((handle,))))
    party = tuple(h for h in exp.party if h != handle)
    if not party:
        return replace(exp, party=party, status=DONE, ended=now)
    leader = exp.leader if exp.leader != handle else party[0]
    return replace(exp, party=party, leader=leader)


def drop_hirelings(exp: Expedition, keys: frozenset[str]) -> Expedition:
    """The expedition with the hirelings moved to `departed`."""
    gone = {k: v for k, v in exp.hirelings.items() if k in keys}
    return replace(
        exp,
        hirelings={k: v for k, v in exp.hirelings.items() if k not in keys},
        departed={**exp.departed, **gone},
    )


def _number(key: str) -> int:
    return int(key.removeprefix(HIRE_PREFIX))


def hired_by(exp: Expedition, hirer: str) -> list[Character]:
    """The hirer's hirelings in the order hired."""
    return [
        Character.from_item(exp.hirelings[key])
        for key in sorted(exp.hirelings, key=_number)
        if exp.hirelings[key]["hirer"] == hirer
    ]


def hired(exp: Expedition) -> list[Character]:
    """Every hireling in party order, each hirer's in the order hired."""
    return [c for hirer in exp.party for c in hired_by(exp, hirer)]


def hirelings_of(exp: Expedition, hirers: frozenset[str]) -> frozenset[str]:
    return frozenset(k for k, v in exp.hirelings.items() if v["hirer"] in hirers)


def with_sheets(exp: Expedition, pcs: Mapping[str, Character]) -> Expedition:
    """The expedition holding the hirelings' sheets as `pcs` has them."""
    sheets = {k: c.item() for k, c in pcs.items() if k.startswith(HIRE_PREFIX)}
    return replace(exp, hirelings={**exp.hirelings, **sheets})


def hire(exp: Expedition, sheet: Character, taken: set) -> Expedition:
    """The proposed expedition with the hireling added; `taken` holds the names and
    handles in use."""
    _require_status(exp, PROPOSED)
    if len(hired_by(exp, sheet.hirer)) >= MAX_HIRELINGS:
        raise ExpeditionError(f"{sheet.hirer} can hire at most {MAX_HIRELINGS}")
    if _taken(sheet.name, taken):
        raise ExpeditionError(f"the name {sheet.name} is taken")
    number = max(map(_number, {**exp.departed, **exp.hirelings}), default=0) + 1
    hirelings = {**exp.hirelings, f"{HIRE_PREFIX}{number}": sheet.item()}
    return replace(exp, hirelings=hirelings)


def dismiss(exp: Expedition, hirer: str, name: str) -> Expedition:
    _require_status(exp, PROPOSED)
    for key, item in exp.hirelings.items():
        if item["hirer"] == hirer and item["name"].casefold() == name.casefold():
            return drop_hirelings(exp, frozenset((key,)))
    raise ExpeditionError(f"{hirer} has no hireling named {name}")


def _require_ready(handle: str, character: Character | None) -> None:
    if character is None:
        raise ExpeditionError(f"{handle} has no character")
    if character.status != ALIVE or character.expedition is not None:
        raise ExpeditionError(f"{handle} is not alive and in town")


def start(exp: Expedition, pcs: Mapping, now: float) -> tuple:
    """The active expedition and its party's characters, marked as away."""
    _require_status(exp, PROPOSED)
    for handle in exp.party:
        _require_ready(handle, pcs.get(handle))
    away = {h: replace(pcs[h], expedition=exp.id) for h in exp.party}
    return replace(exp, status=ACTIVE, started=now), away


def end(exp: Expedition, now: float) -> Expedition:
    _require_status(exp, ACTIVE)
    return replace(exp, status=DONE, ended=now)


def idle_since(exp: Expedition) -> float:
    """When an expedition that has started last saw a party turn, or started."""
    return exp.last_turn or exp.started


def idle_limit(meta: Mapping) -> int:
    """The seconds a campaign's expedition may go without a turn, from its META."""
    return meta.get("idle_s", DEFAULT_IDLE_S)


def idle_text(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    return f"{seconds // 60}m" if rest else f"{hours}h"


def timed_out(exp: Expedition, now: float, idle_s: int) -> bool:
    return exp.status == ACTIVE and not exp.paused and now - idle_since(exp) >= idle_s


def pause(exp: Expedition) -> Expedition:
    """An active expedition marked as waiting out a closed budget; others as they are."""
    return replace(exp, paused=True) if exp.status == ACTIVE else exp


def add_xp(exp: Expedition, amount: int) -> Expedition:
    return replace(exp, xp=exp.xp + amount)


def add_log(exp: Expedition, line: str) -> Expedition:
    return replace(exp, log=(exp.log + (line,))[-LOG_MAX:])


def returned(srd: Srd, exp: Expedition, pcs: Mapping) -> dict:
    """The party back in town; the expedition's xp splits by shares among the living.
    A hireling's share is not paid out."""
    _require_status(exp, DONE)
    whole = sum(
        characters.shares(c) for c in pcs.values() if c.status != characters.DEAD
    )
    share = exp.xp * characters.PLAYER_SHARES // whole if whole else 0
    back = {}
    for handle, character in pcs.items():
        character = replace(rules.brought_home(character), expedition=None)
        if character.status != characters.DEAD and character.hirer is None:
            character = rules.gain_xp(srd, character, share)
        back[handle] = character
    return back


def outcome(srd: Srd, exp: Expedition) -> str:
    size = len(exp.party) + len(exp.hirelings)
    text = f"{size} in the party, {len(exp.log)} log entries, {exp.xp} xp."
    if not exp.done:
        return text
    paid = town.bounty(srd, exp.target)
    return f"{text} Contract completed: the bounty paid {paid.xp} xp and {paid.cp} cp."


def summary(srd: Srd, exp: Expedition) -> str:
    return f"Expedition {exp.id}: {exp.goal}. {outcome(srd, exp)}"
