"""The game on camosur's test doubles: a config with the game's route, a campaign in the
store, and a scripted Bedrock."""

import re
from dataclasses import replace

from margrave import roster, srd, testing
from margrave.expedition import Expedition
from margrave.memory import MemoryRepository
from margrave.text import TextPolicy

from camosur.brain.config import Route
from camosur.brain.testing import CONFIG, LOCAL
from camosur.brain.testing import ask as host_ask
from camosur.brain.west_marches import ROUTE
from camosur.brain.west_marches.store import HEX_PREFIX, campaign_pk, campaign_store

CHANNEL = "efnet##lobby"
CAMPAIGN = "west"
SRD = srd.bundled()
KOBOLD = {"id": "kobold-1", "name": "Kobold", "hp": 5, "hp_max": 5}
_IDENTIFIER = re.compile(r"@|\d[\d -]{6,}\d")


def _typed(noun: str, verb: str = "", *values: object) -> str:
    return " ".join(str(p) for p in ("!dnd", noun, verb, *values) if p != "")


TEXT = TextPolicy(lambda text: _IDENTIFIER.search(text) is not None, _typed)
pc = testing.character


def memory_repository():
    """An in-memory repository holding a campaign named `CAMPAIGN`."""
    repo = MemoryRepository()
    assert repo.create_campaign(CAMPAIGN, 7)
    return repo


def make(*args, **changes):
    """`testing.table_with` under the game's text policy."""
    return replace(testing.table_with(*args, **changes), policy=TEXT)


def away_in(gs, started, party=("ada", "bob"), classes=None, xp=300):
    """`testing.party_away` in `CAMPAIGN`."""
    return testing.party_away(gs, CAMPAIGN, started, party, classes, xp)


def hire_in(gs, exp, *args, **changes):
    """`testing.hired` in `CAMPAIGN`."""
    return testing.hired(gs, CAMPAIGN, exp, *args, **changes)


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


def put(repo, campaign, exp, pcs=None):
    """Stores the expedition and the characters as they are, with none of `roster`'s checks."""
    repo.put_expedition(campaign, exp)
    for handle, sheet in (pcs or {}).items():
        repo.put_pc(campaign, handle, sheet.item())


def proposal(leader="ada", goal="find the tower", id_="0001", **changes):
    """A proposed expedition that no repository holds."""
    return Expedition(id_, leader, (leader,), goal, **changes)


def propose_in(repo, leader, *joined, goal="find the tower", campaign=CAMPAIGN, **kw):
    """The stored proposal of `leader` that `joined` have joined; each handle already
    has a character in `campaign`."""
    exp = roster.propose(repo, campaign, leader, goal, policy=TEXT, **kw)
    for handle in joined:
        assert roster.join(repo, campaign, exp, handle)
        exp = repo.expeditions(campaign)[exp.id]
    return exp
