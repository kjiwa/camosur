"""What chat does with a batch of lines, as ordered rules over plain facts.

A `Situation` is read once from the session, `decide` picks the first rule that applies,
and the caller acts on the `Decision`: it rolls the chance when there is one and logs the
rule's name as the action, or `pass` on a miss.
"""

from collections.abc import Callable
from dataclasses import dataclass

from camosur.brain.chat.chattiness import Level
from camosur.brain.lines import OTHER, ROOM


@dataclass(frozen=True)
class Situation:
    offline: bool
    here: bool
    addressed: int
    owed: bool
    status: str
    can_summon: bool
    held: bool
    queued: bool
    engaged: bool
    landed: bool
    hushed: bool
    distant: bool
    unwelcome: bool
    audience: str
    others: int
    room_question: bool
    late_reply: bool
    caught_up: bool
    level: Level


@dataclass(frozen=True)
class Decision:
    action: str
    chance: float | None = None


@dataclass(frozen=True)
class Rule:
    name: str
    about: str
    applies: Callable[[Situation], bool]
    chance: Callable[[Situation], float] | None = None


TURN = (
    Rule(
        "offline",
        "there is no language model: whoever addresses camosur is told so once a run, and it says nothing else",
        lambda s: s.offline,
    ),
    Rule(
        "away",
        "away, with nothing addressed to camosur, a hard budget or no window to arrive in",
        lambda s: (
            not s.here and (not s.addressed or s.status == "hard" or not s.can_summon)
        ),
    ),
    Rule("hard", "the budget is hard: sign off", lambda s: s.status == "hard"),
    Rule(
        "summon",
        "away, and an addressed line brings camosur here",
        lambda s: not s.here and s.owed,
    ),
    Rule("answer", "lines are owed to camosur: answer them", lambda s: s.owed),
    Rule(
        "hushed",
        "camosur backed off this session and no line has named it since: do not roll",
        lambda s: s.hushed,
    ),
    Rule(
        "distant",
        "the newest line is from someone camosur keeps its distance from and does not name it: do not roll",
        lambda s: s.distant,
    ),
    Rule("quiet", "the budget is soft", lambda s: s.status != "normal"),
    Rule("held", "another activity keeps camosur in the channel", lambda s: s.held),
    Rule("quiet", "the level is 0", lambda s: not s.level.chime),
    Rule("queued", "camosur's own lines wait to be sent", lambda s: s.queued),
    Rule(
        "late",
        "a line is the first since camosur's opener or question to the room, past the adjacent-reply window: the model decides whether to answer it, no roll",
        lambda s: s.late_reply,
        lambda s: 1.0,
    ),
    Rule(
        "ignored",
        "camosur spoke this session within the thread window and no line for it has followed: do not roll",
        lambda s: s.engaged and not s.landed,
    ),
    Rule(
        "other",
        "the newest line is for another nick: roll the level's chime-in chance",
        lambda s: s.audience == OTHER,
        lambda s: s.level.chime,
    ),
    Rule(
        "engaged",
        "camosur spoke this session within the thread window, a line for it followed and the newest line is for the room: roll the level's engaged chance",
        lambda s: s.engaged and s.landed and s.audience == ROOM,
        lambda s: s.level.engaged,
    ),
    Rule(
        "unprompted",
        "roll the room-question chance on a question to the room, else the chime-in chance",
        lambda s: True,
        lambda s: s.level.question if s.room_question else s.level.chime,
    ),
)

TICK = (
    Rule(
        "offline",
        "there is no language model: nothing to say unprompted",
        lambda s: s.offline,
    ),
    Rule("backlog", "lines are owed to camosur: answer them", lambda s: s.owed),
    Rule(
        "unwelcome",
        "everyone who spoke in the window is someone camosur keeps its distance from: no catch-up and no opener",
        lambda s: s.unwelcome,
    ),
    Rule(
        "catchup",
        "the budget is normal, nothing holds camosur, it is not hushed and the level chimes in: once per session, a roll can remark on what was said while it was away",
        lambda s: (
            s.status == "normal"
            and not s.held
            and not s.hushed
            and not s.caught_up
            and s.level.chime > 0
        ),
    ),
    Rule(
        "opener",
        "the budget is normal, nothing holds camosur and it is not hushed: the opener rolls",
        lambda s: s.status == "normal" and not s.held and not s.hushed,
    ),
)


def decide(situation: Situation, rules: tuple[Rule, ...] = TURN) -> Decision | None:
    """The first rule that applies, or None when none does."""
    for rule in rules:
        if rule.applies(situation):
            chance = rule.chance(situation) if rule.chance else None
            return Decision(rule.name, chance)
    return None
