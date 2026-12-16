"""How camosur finds the game: an entry point, a route and a persona section."""

import tomllib
from pathlib import Path

from camosur.brain import activities
from camosur.brain.config import Config, RouteShape
from camosur.brain.west_marches import ACTIVITY, ROUTE
from camosur.brain.west_marches.activity import WEST_MARCHES

ROOT = Path(__file__).parents[4]
RAW = {
    "networks": {"efnet": {"nicks": ["camosur"]}},
    "routes": {
        "banter": {
            "model": "m1",
            "input_usd_per_mtok": 1.0,
            "output_usd_per_mtok": 4.0,
        }
    },
}


def test_the_activity_is_published_through_the_camosur_entry_point():
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"][
        "entry-points"
    ][activities.ENTRY_POINT_GROUP]
    assert declared[ACTIVITY] == "camosur.brain.west_marches.activity:WEST_MARCHES"
    assert (ACTIVITY, declared[ACTIVITY]) in activities.DEFAULT_ENTRY_POINTS


def test_camosur_loads_the_game_once_before_chat():
    loaded = activities.load_activities()
    assert loaded.count(WEST_MARCHES) == 1
    assert loaded.index(WEST_MARCHES) < len(loaded) - 1


def test_the_game_route_speaks_and_falls_back_to_banters_model():
    assert activities.route_shapes()[ROUTE] == RouteShape(True, 400, fallback=True)
    routes = Config.from_dict(RAW).routes
    assert routes[ROUTE].model_id == routes["banter"].model_id
    assert (routes[ROUTE].speaks, routes[ROUTE].max_output_tokens) == (True, 400)


def test_the_eval_route_resolves():
    assert list(activities.eval_routes()) == [ROUTE]
