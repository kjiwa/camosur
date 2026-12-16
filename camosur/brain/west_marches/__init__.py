"""The game on camosur: an activity that plays West Marches in a channel."""

from camosur.brain import LOG
from camosur.brain.config import Config, Route
from camosur.brain.persona import Persona

ACTIVITY = "west_marches"
ROUTE = "west_marches"


def speaking_route(config: Config) -> Route | None:
    """The route the game master speaks on; None leaves the table closed."""
    route = config.routes.get(ROUTE)
    return route if route is not None and route.speaks else None


def paused_lines(persona: Persona) -> tuple[str, ...]:
    """What the table says when the budget pauses it: the persona's `paused` lines for
    the game, else its sign-off."""
    return persona.activity_lines(ACTIVITY, "paused") or persona.signoff


def log_failure(action: str, error: Exception) -> None:
    """An action that raised, on the logger camosur alarms on."""
    LOG.error("west_marches tool failed: %s", action, exc_info=error)
