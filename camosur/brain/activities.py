"""The activities in the order they are offered a channel's lines."""

from collections.abc import Iterable
from functools import cache
from importlib import import_module
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any

from camosur.brain import LOG, identity
from camosur.brain.activity import Activity
from camosur.brain.chat import CHAT
from camosur.brain.config import ROUTE_SHAPES, RouteShape
from camosur.brain.turn.session import Heard, Session

if TYPE_CHECKING:
    from camosur.brain.evals.route import EvalRoute

ENTRY_POINT_GROUP = "camosur.activities"
DEFAULT_ENTRY_POINTS: tuple[tuple[str, str], ...] = (
    ("help", "camosur.brain.help.activity:HELP"),
    ("west_marches", "camosur.brain.west_marches.activity:WEST_MARCHES"),
    ("slap", "camosur.brain.slap.activity:SLAP"),
    ("seen", "camosur.brain.seen.activity:SEEN"),
    ("weather", "camosur.brain.weather.activity:WEATHER"),
    ("yomama", "camosur.brain.yomama.activity:YOMAMA"),
)
FALLBACK = CHAT


def _import_target(spec: str) -> Any:
    module_name, _, attr = spec.partition(":")
    module = import_module(module_name)
    return getattr(module, attr)


def _load_entry_points() -> list[tuple[str, Activity]]:
    loaded_eps: list[tuple[str, Activity]] = []
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        try:
            loaded_eps.append((ep.name, ep.load()))
        except Exception:  # noqa: BLE001 - a broken plugin must not break startup
            LOG.exception("activity entry point %s failed to load", ep.name)
    return loaded_eps


def load_activities(
    builtins: tuple[Activity, ...] | None = None,
    fallback: Activity = CHAT,
) -> tuple[Activity, ...]:
    """Loads built-in or entry-point activities, with `fallback` always last."""
    found: list[Activity] = []
    eps = _load_entry_points()
    if builtins is not None:
        found.extend(builtins)
        for _, loaded in eps:
            if loaded is not fallback and not any(x is loaded for x in found):
                found.append(loaded)
    else:
        by_name: dict[str, Activity] = {}
        for name, loaded in eps:
            by_name.setdefault(name, loaded)
        for name, target in DEFAULT_ENTRY_POINTS:
            loaded = by_name.get(name) or _import_target(target)
            if loaded is not fallback and not any(x is loaded for x in found):
                found.append(loaded)
        for _, loaded in eps:
            if loaded is not fallback and not any(x is loaded for x in found):
                found.append(loaded)
    found.append(fallback)
    return tuple(found)


@cache
def activities() -> tuple[Activity, ...]:
    """The loaded activities, loaded on first use."""
    return load_activities()


def route_shapes(items: Iterable[Activity] | None = None) -> dict[str, RouteShape]:
    """The host's routes and those `items` declare in `routes`; a name taken twice raises."""
    shapes = dict(ROUTE_SHAPES)
    for activity in activities() if items is None else items:
        for name, shape in getattr(activity, "routes", {}).items():
            if name in shapes:
                raise ValueError(f"route {name!r} is declared twice")
            shapes[name] = shape
    return shapes


def eval_routes(items: Iterable[Activity] | None = None) -> dict[str, "EvalRoute"]:
    """The routes `items` declare in `eval_route`, by name; each is imported on the call."""
    found = {}
    for activity in activities() if items is None else items:
        spec = getattr(activity, "eval_route", None)
        if spec:
            route = _import_target(spec)
            if route.name in found:
                raise ValueError(f"eval route {route.name!r} is declared twice")
            found[route.name] = route
    return found


def public_commands(items: Iterable[Activity] | None = None) -> tuple[str, ...]:
    """Unique non-hidden command triggers declared by `items` in declaration order."""
    triggers = [
        trigger
        for activity in (activities() if items is None else items)
        for spec in getattr(activity, "commands", ())
        if not spec.hidden
        for trigger in spec.triggers
    ]
    return tuple(dict.fromkeys(triggers))


def is_activity_command(text: str, items: Iterable[Activity] | None = None) -> bool:
    """True when `text` opens with a declared `CommandSpec` trigger token."""
    stripped = text.lstrip()
    if not stripped:
        return False
    head = stripped.split(None, 1)[0].lower()
    for activity in activities() if items is None else items:
        for spec in getattr(activity, "commands", ()):
            for trigger in spec.triggers:
                if head == trigger.lower():
                    return True
    return False


def unclaimed_events(
    session: Session, events: list[dict], items: Iterable[Activity] | None = None
) -> list[dict]:
    """Events not claimed by any non-chat activity."""
    remaining: list[Heard] = []
    for event in events:
        source = event.get("source", "")
        who = (
            identity.resolve(
                source,
                session.owner,
                session.masks,
                session.seens,
                session.now,
                session.network,
                account=event.get("account"),
            )
            if "!" in source
            else identity.Identity("", identity.NONE)
        )
        remaining.append(Heard(event, who))
    for activity in activities() if items is None else items:
        if activity is CHAT:
            continue
        mine = activity.claim(session, remaining)
        taken = {id(h) for h in mine}
        remaining = [h for h in remaining if id(h) not in taken]
    return [h.event for h in remaining]
