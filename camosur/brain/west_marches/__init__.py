"""West Marches rules: dice, characters and the SRD 5.1 slice."""

from camosur.brain.config import Config, Route

ACTIVITY = "west_marches"
ROUTE = "west_marches"


def speaking_route(config: Config) -> Route | None:
    """The route the game master speaks on; None leaves the table closed."""
    route = config.routes.get(ROUTE)
    return route if route is not None and route.speaks else None
