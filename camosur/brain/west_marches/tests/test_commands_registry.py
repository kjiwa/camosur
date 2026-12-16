"""The game's owner commands on camosur's registry."""

from camosur.brain.commands import ensure_activity_commands
from camosur.brain.commands.registry import OWNER_REGISTRY
from camosur.brain.testing import ask

ensure_activity_commands()


def test_a_bare_campaign_runs_its_default_verb(store):
    store.put_channel("efnet", "#a", {"joined": True})
    assert ask(store, "campaign") == ask(store, "campaign list")


def test_help_lists_campaign_under_activities(store):
    lines = ask(store, "help")
    assert "Activities:" in lines
    assert "  campaign: West Marches campaigns and their channels" in lines
    assert OWNER_REGISTRY.sections["campaign"] == "Activities"


def _activity_commands_on_a_new_registry():
    from camosur.brain.chat.commands import register_owner_commands as register_chat
    from camosur.brain.commands.registry import CommandRegistry
    from camosur.brain.west_marches.commands import (
        register_owner_commands as register_games,
    )

    registry = CommandRegistry()
    register_chat(registry)
    register_games(registry)
    register_games(registry)
    return registry


def _assert_has_activity_commands(registry):
    for noun in ("directive", "schedule", "presence", "flag"):
        assert registry.sections.get(noun) == "Chat"
    assert [c.verb for c in registry.commands if c.noun == "campaign"].count(
        "list"
    ) == 1


def test_each_registry_gets_the_activity_commands():
    first = _activity_commands_on_a_new_registry()
    second = _activity_commands_on_a_new_registry()
    _assert_has_activity_commands(first)
    _assert_has_activity_commands(second)


def test_a_registry_built_after_one_is_collected_gets_the_activity_commands():
    for _ in range(20):
        registry = _activity_commands_on_a_new_registry()
        _assert_has_activity_commands(registry)
        del registry


def test_every_dnd_noun_has_its_own_help_summary():
    from camosur.brain.west_marches.commands import (
        DND_REGISTRY,
        register_channel_commands,
    )

    register_channel_commands()
    summaries = DND_REGISTRY.nouns
    assert len(set(summaries.values())) == len(summaries), summaries
