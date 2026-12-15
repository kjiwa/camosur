"""West Marches rules: dice, characters and the SRD 5.1 slice."""

from camosur.brain.config import Config, Route
from camosur.brain.persona import Persona

ACTIVITY = "west_marches"
ROUTE = "west_marches"


def speaking_route(config: Config) -> Route | None:
    """The route the game master speaks on; None leaves the table closed."""
    route = config.routes.get(ROUTE)
    return route if route is not None and route.speaks else None


def camp_lines(persona: Persona) -> tuple[str, ...]:
    """What the table says when the budget closes it: the persona's `camp` lines for
    the game, else its sign-off."""
    return persona.activity_lines(ACTIVITY, "camp") or persona.signoff
