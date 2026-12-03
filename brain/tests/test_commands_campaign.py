from dataclasses import replace

from brain.commands import run
from brain.game.store import game_store
from brain.tests.commands_support import (
    CONFIG,
    LOCAL,
    ask,
)


def test_campaign_create_list_and_close(store):
    assert ask(store, "campaign list") == ["no campaigns"]
    ask(store, "channel join #west")
    (created,) = ask(store, "campaign create marches #west")
    assert created.startswith("created campaign marches on #west (route game)")
    assert ask(store, "campaign list") == ["marches: #west, route game"]
    assert ask(store, "channel list") == [
        "#west: joined, chattiness 3 normal, campaign marches"
    ]
    assert ask(store, "campaign close marches") == ["closed campaign marches on #west"]
    assert ask(store, "campaign list") == ["marches: closed 2026-11-20, was #west"]
    assert game_store(store).campaign("marches")["closed"] == "2026-11-20"
    assert ask(store, "campaign close marches") == [
        'campaign "marches" is already closed'
    ]
    assert ask(store, "campaign create marches #west") == [
        'campaign "marches" is closed; "campaign show marches" inspects it or '
        '"campaign delete marches" frees the name'
    ]
    (created,) = ask(store, "campaign create east #west banter")
    assert created.startswith("created campaign east on #west (route banter)")


def test_campaign_errors(store):
    ask(store, "channel join #west")
    ask(store, "channel join #east")
    assert ask(store, "campaign create Bad.Name #west") == [
        'bad name "bad.name"; use a-z, 0-9, _ and -, up to 32 characters'
    ]
    assert ask(store, "campaign create a #nope") == [
        'no channel "#nope"; "channel list" shows channels'
    ]
    assert ask(store, "campaign create a #west nothing") == [
        'route "nothing" is not a speaking route; use one of: banter, game'
    ]
    assert ask(store, "campaign create a #west reflection") == [
        'route "reflection" is not a speaking route; use one of: banter, game'
    ]
    ask(store, "campaign create a #west")
    assert ask(store, "campaign create b #west") == ["#west already has campaign a"]
    assert ask(store, "campaign close nope") == [
        'no campaign "nope"; "campaign list" shows them'
    ]
    assert game_store(store).campaign("b") == {}


def test_campaign_default_route_must_exist(store):
    config = replace(CONFIG, routes={"banter": CONFIG.routes["banter"]})
    ask(store, "channel join #west")
    assert run(store, config, LOCAL, "campaign create a #west").lines == [
        'route "game" is not a speaking route; use one of: banter'
    ]


def test_campaign_create_stores_a_seed_and_names_the_town(store):
    ask(store, "channel join #west")
    (reply,) = ask(store, "campaign create marches #west")
    meta = game_store(store).campaign("marches")
    assert isinstance(meta["seed"], int)
    assert meta["town"]
    assert reply == (
        f"created campaign marches on #west (route game), town {meta['town']}; "
        "announced in #west"
    )
