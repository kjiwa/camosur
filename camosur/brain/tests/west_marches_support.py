"""A scripted rng that checks the bounds each roll asks for, and a campaign with a party away."""

from dataclasses import replace

from camosur.brain.west_marches import expedition, town
from camosur.brain.west_marches.characters import build
from camosur.brain.west_marches.srd import SRD_DIR, Srd
from camosur.brain.west_marches.store import HEX_PREFIX, campaign_store
from camosur.shared.keys import campaign_pk

SRD = Srd.load(SRD_DIR)
CHANNEL = "efnet##lobby"
CAMPAIGN = "west"


class ScriptedRng:
    def __init__(self, *values, sides=None):
        self.values = list(values)
        self.sides = sides
        self.bounds = []

    def randint(self, low, high):
        assert low == 1, low
        assert high in (self.sides or (4, 6, 8, 10, 12, 20, 100)), high
        value = self.values.pop(0)
        assert low <= value <= high, (value, high)
        self.bounds.append((low, high))
        return value

    def choice(self, options):
        return options[0]


def open_campaign(store):
    store.put_channel("efnet", "#lobby", {"joined": True})
    assert campaign_store(store).create_campaign(
        CAMPAIGN, CHANNEL, "2026-11-20", 7, "Oakby"
    )


def discover_hex(gs, campaign, q, r, item) -> bool:
    """Writes the hex unless it is already discovered."""
    return gs.db.put_new(campaign_pk(campaign), f"{HEX_PREFIX}{q},{r}", item)


def away(store, started, party=("ada", "bob"), classes=None, xp=300):
    """An active expedition of the party that began at `started`; each PC is a human
    fighter unless `classes` names its class."""
    gs = campaign_store(store)
    classes = classes or {}
    pcs = {h: build(SRD, h, "Human", classes.get(h, "Fighter")) for h in party}
    for handle, character in pcs.items():
        gs.create_pc(CAMPAIGN, handle, character.item())
    exp = expedition.propose("", party[0], "find the tower", [])
    for handle in party[1:]:
        exp = expedition.join(exp, handle, [])
    exp = gs.create_expedition(CAMPAIGN, exp)
    exp, pcs = expedition.start(exp, pcs, started)
    exp = replace(exp, xp=xp)
    assert gs.save_expedition(CAMPAIGN, exp, pcs)
    return exp


def hire(
    store, exp, name="Bram", hirer="ada", key="hire:1", class_="Fighter", **changes
):
    """The expedition with a hireling stored under `key`."""
    gs = campaign_store(store)
    employer = replace(build(SRD, hirer, "Human", "Fighter"), money=town.HIRELING_CP)
    sheet = replace(town.hire(SRD, employer, hirer, name, class_)[1], **changes)
    exp = replace(exp, hirelings={**exp.hirelings, key: sheet.item()})
    assert gs.save_expedition(CAMPAIGN, exp, {})
    return exp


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
