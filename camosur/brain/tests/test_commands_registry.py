import pytest

from camosur.brain.commands import ensure_activity_commands, run
from camosur.brain.commands.registry import (
    MAX_LINE,
    OWNER,
    OWNER_REGISTRY,
    ascii_lines,
    listed,
)
from camosur.brain.testing import CONFIG, LOCAL, add_person, ask

ensure_activity_commands()
COMMANDS = OWNER_REGISTRY.commands
NOUN_SUMMARIES = OWNER_REGISTRY.nouns

NOUNS = {c.noun for c in COMMANDS} - {"help"}
OWNER_NOUNS = {c.noun for c in COMMANDS if listed(c, OWNER)} - {"help"}


def all_help(store):
    """`help` in full."""
    return ask(store, "help")


def test_help_has_one_line_per_noun_and_a_footer(store):
    lines = all_help(store)
    assert set(NOUN_SUMMARIES) == NOUNS
    expected_nouns = {
        f"  {n}: {s}" for n, s in NOUN_SUMMARIES.items() if n in OWNER_NOUNS
    }
    assert {line for line in lines if line.startswith("  ")} == expected_nouns
    assert any(line == "Core:" for line in lines)
    assert any(line == "Chat:" for line in lines)
    assert any(line == "Activities:" for line in lines)
    assert lines[-1] == '"help <noun>" shows its commands'


def test_help_noun_lists_each_nouns_commands(store):
    for noun in NOUNS:
        lines = ask(store, f"help {noun}")
        expected = [c for c in COMMANDS if c.noun == noun]
        assert len(lines) == len(expected)
        for command, line in zip(expected, lines, strict=True):
            assert line == f"{command.usage}: {command.summary}"


def test_unknown_command_and_verb_errors(store):
    assert ask(store, "frobnicate") == ['no command "frobnicate"; "help" lists nouns']
    assert ask(store, "") == ['no command ""; "help" lists nouns']
    assert ask(store, "person zap") == [
        'no verb "zap" for person; "help person" lists verbs'
    ]
    assert ask(store, "help nothing") == ['no command "nothing"; "help" lists nouns']


def test_noun_is_case_insensitive(store):
    assert ask(store, "PERSON LIST") == ask(store, "person list")


def test_usage_errors_name_the_command(store):
    assert ask(store, "person add bob") == [
        "usage: person add <handle> <mask> [network]"
    ]
    assert ask(store, "person show") == ["usage: person show <handle>"]
    assert ask(store, "person show a b") == ["usage: person show <handle>"]
    assert ask(store, "channel set #a") == ["usage: channel set <#chan> <0-5|name>"]
    assert ask(store, "channel set #a 2 3") == ["usage: channel set <#chan> <0-5|name>"]
    assert ask(store, "mask list a b") == ["usage: mask list [handle]"]
    assert ask(store, "directive add bob") == [
        "usage: directive add <handle> <text...>"
    ]


def test_a_bare_noun_runs_its_default_verb(store):
    add_person(store)
    store.put_channel("efnet", "#a", {"joined": True})
    for noun, verb in (
        ("person", "list"),
        ("mask", "list"),
        ("directive", "list"),
        ("channel", "list"),
        ("campaign", "list"),
        ("budget", "show"),
        ("schedule", "show"),
        ("presence", "show"),
    ):
        assert ask(store, noun) == ask(store, f"{noun} {verb}")
    assert ask(store, "mask") != ["no masks"]


def test_no_reply_leaks_a_stored_key(store):
    add_person(store)
    store.put_seen(
        "bob",
        "efnet",
        {"prefix": "bob!~bob@198.51.100.7", "seen_at": 1, "channel": "PRIV#efnet#bob"},
    )
    store.put_seen(
        "erin",
        "efnet",
        {"prefix": "k!~k@x", "seen_at": 1, "channel": "CHAN#efnet##lobby"},
    )
    store.put_channel("efnet", "#lobby", {"joined": True})
    for text in ["person list", "person show bob", "person show k", *_every_call()]:
        for line in ask(store, text):
            assert "PRIV#" not in line
            assert "CHAN#" not in line


def test_text_is_ascii_and_wrapped_never_truncated(store):
    add_person(store)
    ask(store, "directive add bob café ☃ tab\there")
    assert ask(store, "person show bob")[2] == "directive 1: caf? ? tab?here"
    lines = ask(store, "x" * 1000)
    assert all(len(line.encode()) <= 400 for line in lines)
    assert "".join(lines).count("x") == 1000


def _every_call():
    calls = ["", " ", "\x00", "é" * 500, "x" * 1000, "help " + "y" * 900]
    for command in COMMANDS:
        head = f"{command.noun} {command.verb}".strip()
        calls += [head, f"{head} a", f"{head} é☃ b c d e f", f"{head} {'z' * 900}"]
        calls += [f"{head} {'q ' * 20}", f"{head} bob 99 {'é' * 400}"]
    return calls


def test_every_reply_line_is_printable_ascii_within_400_bytes(store):
    add_person(store)
    ask(store, "directive add bob " + "w" * 200)
    for text in _every_call():
        for line in ask(store, text):
            assert line.isascii()
            assert line.isprintable()
            assert 0 < len(line.encode()) <= 400
    for command in COMMANDS:
        assert ask(store, f"help {command.noun}")


def test_every_help_line_fits_one_irc_line_unwrapped(store):
    lines = [*all_help(store)]
    for noun in NOUNS:
        lines += ask(store, f"help {noun}")
    assert len(lines) > len(NOUNS)
    for line in lines:
        assert len(line.encode()) < 400, line
    for command in COMMANDS:
        assert len(f"{command.usage}: {command.summary}".encode()) < 400


@pytest.mark.parametrize("command", COMMANDS, ids=lambda c: f"{c.noun} {c.verb}")
def test_every_command_has_a_summary(command):
    assert command.summary
    assert command.summary.isascii()


@pytest.mark.parametrize(
    ("text", "noun", "verb", "ok"),
    [
        ("person list", "person", "list", True),
        ("PERSON  List", "person", "list", True),
        ("help", "help", "", True),
        ("person show nobody", "person", "show", False),
        ("person add", "person", "add", False),
        ("person", "person", "list", True),
        ("budget", "budget", "show", True),
        ("schedule", "schedule", "show", True),
        ("presence", "presence", "show", True),
        ("status", "status", "", True),
        ("help person", "help", "", True),
        ("person frob", "unknown", "unknown", False),
        ("frob", "unknown", "unknown", False),
        ("", "unknown", "unknown", False),
    ],
)
def test_result_names_the_command_without_its_arguments(store, text, noun, verb, ok):
    result = run(store, CONFIG, LOCAL, text)

    assert (result.noun, result.verb, result.ok) == (noun, verb, ok)


def test_help_lists_the_nouns_in_a_fixed_order(store):
    lines = all_help(store)
    assert lines == [
        "Core:",
        "  person: people the bot knows",
        "  mask: how a person is recognized",
        "  channel: channels and chattiness",
        "  budget: model spend",
        "  status: the status page link",
        "Chat:",
        "  directive: standing instructions",
        "  schedule: the weekly windows and one-off windows",
        "  presence: whether the bot is here, and arriving or leaving on request",
        "  flag: bookmark channel moments for eval samples",
        "  review: answer the review's checks and list the open ones",
        "Activities:",
        "  campaign: West Marches campaigns and their channels",
        '"help <noun>" shows its commands',
    ]


def test_help_lists_the_sections_it_is_given_in_that_order_then_the_rest(store):
    from camosur.brain.commands import run_in
    from camosur.brain.commands.help import register_help
    from camosur.brain.commands.registry import BOTH, CommandRegistry, Traits

    reg = CommandRegistry(prefix="!test")
    register_help(reg, sections=("Second", "First"))
    for noun, section in (("a", "First"), ("b", "Second"), ("c", "Third")):
        traits = Traits(about=f"does {noun}", section=section)
        reg.command(noun, "", "", f"does {noun}", audience=BOTH, traits=traits)(
            lambda ctx: []
        )

    res = run_in(reg, store, CONFIG, LOCAL, "help", sender="alice")
    assert [line for line in res.lines if line.endswith(":")] == [
        "Second:",
        "First:",
        "Third:",
    ]


def test_registry_hidden_and_aliases(store):
    from camosur.brain.commands.help import register_help
    from camosur.brain.commands.registry import BOTH, PLAYER, CommandRegistry, Traits

    reg = CommandRegistry(prefix="!test")
    register_help(reg)

    @reg.command(
        "ping", "", "", "ping the bot", audience=BOTH, traits=Traits(aliases=("p",))
    )
    def ping(ctx):
        return ["pong"]

    @reg.command(
        "secret", "", "", "hidden command", audience=PLAYER, traits=Traits(hidden=True)
    )
    def secret(ctx):
        return ["shh"]

    @reg.command(
        "item",
        "show",
        "",
        "show item",
        audience=BOTH,
        traits=Traits(aliases=("s", "get")),
    )
    def item_show(ctx):
        return ["shown"]

    @reg.command(
        "item",
        "debug",
        "",
        "debug item",
        audience=BOTH,
        traits=Traits(aliases=("dbg",), hidden=True),
    )
    def item_debug(ctx):
        return ["debugged"]

    help_cmd, _ = reg.lookup("help", PLAYER)
    assert help_cmd.noun == "help"
    assert [c.noun for c in reg.commands if listed(c, PLAYER)] == [
        "help",
        "ping",
        "item",
    ]
    assert reg.lookup("p", PLAYER)[0].run is ping
    assert reg.lookup("secret", PLAYER)[0].run is secret
    assert reg.lookup("item s", PLAYER)[0].run is item_show
    assert reg.lookup("item dbg", PLAYER)[0].run is item_debug

    from camosur.brain.commands import run_in

    res = run_in(reg, store, CONFIG, LOCAL, "help item", sender="alice")
    assert res.lines == ["!test item show: show item"]
    res_all = run_in(reg, store, CONFIG, LOCAL, "help", sender="alice")
    assert all("secret" not in line for line in res_all.lines)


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


def test_a_long_line_splits_between_words():
    words = ["Percival-Thistlewhistle"] * 40
    lines = ascii_lines(" ".join(words))
    assert all(len(line) <= MAX_LINE for line in lines)
    assert " ".join(lines).split() == words
