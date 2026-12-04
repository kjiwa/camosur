from dataclasses import replace

from brain.commands import run
from brain.tests.commands_support import (
    CONFIG,
    LOCAL,
    ask,
)
from brain.west_marches.store import campaign_store


def test_campaign_create_list_and_close(store):
    assert ask(store, "campaign list") == ["no campaigns"]
    ask(store, "channel join #west")
    (created,) = ask(store, "campaign create marches #west")
    assert created.startswith("created campaign marches on #west, town")
    assert ask(store, "campaign list") == ["marches: #west"]
    assert ask(store, "channel list") == [
        "#west: joined, chattiness 3 normal, campaign marches"
    ]
    assert ask(store, "campaign close marches") == ["closed campaign marches on #west"]
    assert ask(store, "campaign list") == ["marches: closed 2026-11-20, was #west"]
    assert campaign_store(store).campaign("marches")["closed"] == "2026-11-20"
    assert ask(store, "campaign close marches") == [
        'campaign "marches" is already closed'
    ]
    assert ask(store, "campaign create marches #west") == [
        'campaign "marches" is closed; "campaign show marches" inspects it or '
        '"campaign delete marches" frees the name'
    ]


def test_campaign_errors(store):
    ask(store, "channel join #west")
    ask(store, "channel join #east")
    assert ask(store, "campaign create Bad.Name #west") == [
        'bad name "bad.name"; use a-z, 0-9, _ and -, up to 32 characters'
    ]
    assert ask(store, "campaign create a #nope") == [
        'no channel "#nope"; "channel list" shows channels'
    ]
    assert ask(store, "campaign create a #west banter") == [
        "usage: campaign create <name> <#chan>"
    ]
    ask(store, "campaign create a #west")
    assert ask(store, "campaign create b #west") == ["#west already has campaign a"]
    assert ask(store, "campaign close nope") == [
        'no campaign "nope"; "campaign list" shows them'
    ]
    assert campaign_store(store).campaign("b") == {}


def test_campaign_create_needs_the_west_marches_route_to_speak(store):
    ask(store, "channel join #west")
    missing = replace(CONFIG, routes={"banter": CONFIG.routes["banter"]})
    assert run(store, missing, LOCAL, "campaign create a #west").lines == [
        'config has no speaking route "west_marches"'
    ]
    mute = replace(CONFIG.routes["west_marches"], speaks=False)
    silent = replace(CONFIG, routes={**CONFIG.routes, "west_marches": mute})
    assert run(store, silent, LOCAL, "campaign create a #west").lines == [
        'config has no speaking route "west_marches"'
    ]
    assert campaign_store(store).campaign("a") == {}


def test_campaign_create_stores_a_seed_and_names_the_town(store):
    ask(store, "channel join #west")
    (reply,) = ask(store, "campaign create marches #west")
    meta = campaign_store(store).campaign("marches")
    assert isinstance(meta["seed"], int)
    assert meta["town"]
    assert reply == (
        f"created campaign marches on #west, town {meta['town']}; announced in #west"
    )
