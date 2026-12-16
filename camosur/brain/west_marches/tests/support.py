"""The game on camosur's test doubles: a config with the game's route, a campaign in the
store, and a scripted Bedrock."""

from dataclasses import replace

from margrave.tests.support import CAMPAIGN, away_in, hire_in

from camosur.brain.config import Route
from camosur.brain.testing import CONFIG, LOCAL
from camosur.brain.testing import ask as host_ask
from camosur.brain.west_marches import ROUTE
from camosur.brain.west_marches.store import HEX_PREFIX, campaign_pk, campaign_store

CHANNEL = "efnet##lobby"


def with_game_route(config, model="model.a", max_output_tokens=400):
    """`config` with the route the game master speaks on."""
    route = Route(model, True, max_output_tokens, 1.0, 4.0)
    return replace(config, routes={**config.routes, ROUTE: route})


GAME_CONFIG = with_game_route(CONFIG, "model.b", 300)


def ask(store, text, local=LOCAL, sender=None):
    """The reply lines of an owner or player command under `GAME_CONFIG`."""
    return host_ask(store, text, local, GAME_CONFIG, sender)


def open_campaign(store):
    store.put_channel("efnet", "#lobby", {"joined": True})
    assert campaign_store(store).create_campaign(
        CAMPAIGN, CHANNEL, "2026-11-20", 7, "Oakby"
    )


def discover_hex(gs, campaign, q, r, item) -> bool:
    """Writes the hex unless it is already discovered."""
    return gs.db.put_new(campaign_pk(campaign), f"{HEX_PREFIX}{q},{r}", item)


def away(store, started, party=("ada", "bob"), classes=None, xp=300):
    """`away_in` the store's campaign."""
    return away_in(campaign_store(store), started, party, classes, xp)


def hire(store, exp, *args, **changes):
    """`hire_in` the store's campaign."""
    return hire_in(campaign_store(store), exp, *args, **changes)


def reply(*blocks, tokens=(100, 10)):
    """A Converse response holding the content blocks."""
    return {
        "output": {"message": {"content": list(blocks)}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1]},
    }


def says(text):
    return reply({"text": text})


def calls(*uses):
    """A response asking for tools: each use is (name, input)."""
    return reply(
        *(
            {"toolUse": {"toolUseId": f"t{n}", "name": name, "input": args}}
            for n, (name, args) in enumerate(uses)
        )
    )


class ScriptedBedrock:
    """Answers each Converse request with the next scripted response and records it."""

    def __init__(self, *responses, guard="KEEP"):
        self.responses = list(responses)
        self.guard = guard
        self.requests = []
        self.guard_requests = []

    def converse(self, **request):
        if request["modelId"] == "model.g":
            self.guard_requests.append(request)
            return says(self.guard)
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response
