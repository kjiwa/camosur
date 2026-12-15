from camosur.brain.tests.commands_support import (
    ask,
)


def test_channel_list_join_part_and_chattiness(store):
    assert ask(store, "channel list") == ["no channels"]
    assert ask(store, "channel join #Den") == [
        "joining #Den; the relay follows within a minute"
    ]
    store.put_channel("efnet", "#quiet", {"joined": False, "chattiness": 1})
    assert ask(store, "channel list") == [
        "#Den: joined, chattiness 3 normal, no campaign",
        "#quiet: parted, chattiness 1 shy, no campaign",
    ]
    assert ask(store, "channel set #den 4") == [
        (
            "#Den chattiness 4 chatty: chimes in 45%, room questions 85%, "
            "opens 40% of sessions, follows up 80% (was 3 normal)"
        )
    ]
    assert ask(store, "channel set #den quiet") == [
        (
            "#Den chattiness 2 quiet: chimes in 20%, room questions 50%, "
            "opens 10% of sessions, follows up 60% (was 4 chatty)"
        )
    ]
    assert ask(store, "channel set #den 4")[0].startswith("#Den chattiness 4 chatty")
    assert ask(store, "channel part #DEN") == [
        "leaving #Den; the relay follows within a minute"
    ]
    assert ask(store, "channel join #quiet") == [
        "joining #quiet; the relay follows within a minute"
    ]
    items = {i["name"]: i for i in store.channel_items()}
    assert items["#Den"]["joined"] is False
    assert items["#Den"]["chattiness"] == 4
    assert items["#quiet"]["joined"] is True
    assert set(items) == {"#Den", "#quiet"}


def test_channel_errors(store):
    for text in (
        "channel join cyber",
        f"channel join #{'a' * 50}",
        "channel join #a,b",
    ):
        assert ask(store, text)[0].startswith("bad channel ")
    assert ask(store, "channel join &local") == [
        "joining &local; the relay follows within a minute"
    ]
    missing = ['no channel "#nope"; "channel list" shows channels']
    assert ask(store, "channel part #nope") == missing
    assert ask(store, "channel set #nope 2") == missing
    for value in ("6", "9", "x"):
        assert ask(store, f"channel set &local {value}") == [
            (
                f'bad chattiness "{value}"; use 0-5 or silent, shy, quiet, normal, chatty, lively '
                "(channel list shows each channel's level)"
            )
        ]
    assert ask(store, "channel join #a\x07b")[0].startswith("bad channel ")


def test_multi_network_channel_commands_and_ambiguity(store):
    from dataclasses import replace

    from camosur.brain.config import NetworkConfig
    from camosur.brain.tests.commands_support import CONFIG

    multi = replace(
        CONFIG,
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ()),
            "tilde": NetworkConfig("tilde", ("camosur",), ()),
        },
    )
    assert ask(store, "channel join efnet #bots", config=multi) == [
        "joining efnet/#bots; the relay follows within a minute"
    ]
    assert ask(store, "channel join tilde/#bots", config=multi) == [
        "joining tilde/#bots; the relay follows within a minute"
    ]
    assert ask(store, "channel list", config=multi) == [
        "efnet/#bots: joined, chattiness 3 normal, no campaign",
        "tilde/#bots: joined, chattiness 3 normal, no campaign",
    ]
    assert ask(store, "channel part tilde/#bots", config=multi) == [
        "leaving tilde/#bots; the relay follows within a minute"
    ]
    assert ask(store, "channel set tilde/#bots 4", config=multi)[0].startswith(
        "tilde/#bots chattiness 4 chatty"
    )
    assert ask(store, "channel join bogus #bots", config=multi) == [
        'unknown network "bogus"; configured: efnet, tilde'
    ]


def test_channel_list_marks_a_network_that_is_not_configured(store):
    store.put_channel("efnet", "#bots", {"joined": True})
    store.put_channel("tilde", "#bots", {"joined": True})
    assert ask(store, "channel list") == [
        "efnet/#bots: joined, chattiness 3 normal, no campaign",
        "tilde/#bots: network not configured, chattiness 3 normal, no campaign",
    ]
    store.put_channel("tilde", "#bots", {"joined": False})
    store.put_channel("efnet", "#bots", {"joined": False})
    store.db.delete("CHAN#efnet##bots", "META")
    assert ask(store, "channel list") == [
        "tilde/#bots: parted, network not configured, chattiness 3 normal, no campaign"
    ]


def test_channel_calendars_and_timezone_commands(store):
    from dataclasses import replace

    from camosur.brain.tests.commands_support import CONFIG

    cfg = replace(CONFIG, calendars=("US",))
    ask(store, "channel join #Den", config=cfg)

    assert ask(store, "channel calendars #den", config=cfg) == [
        "#Den calendars: US (default)"
    ]
    assert ask(store, "channel calendars #den ca, gb", config=cfg) == [
        "#Den calendars: CA, GB (channel)"
    ]
    assert ask(store, "channel calendars #den", config=cfg) == [
        "#Den calendars: CA, GB (channel)"
    ]
    assert ask(store, "channel list", config=cfg) == [
        "#Den: joined, chattiness 3 normal, calendars CA,GB, no campaign"
    ]
    assert ask(store, "channel calendars #den none", config=cfg) == [
        "#Den calendars: none (channel)"
    ]
    assert ask(store, "channel list", config=cfg) == [
        "#Den: joined, chattiness 3 normal, calendars none, no campaign"
    ]
    assert ask(store, "channel calendars #den default", config=cfg) == [
        "#Den calendars: US (reset to default)"
    ]
    assert ask(store, "channel calendars #den bogus", config=cfg)[0].startswith(
        "unknown calendar"
    )

    assert ask(store, "channel timezone #den", config=cfg) == [
        "#Den timezone: America/Los_Angeles (default)"
    ]
    assert ask(store, "channel timezone #den Europe/London", config=cfg) == [
        "#Den timezone: Europe/London (channel)"
    ]
    assert ask(store, "channel list", config=cfg) == [
        "#Den: joined, chattiness 3 normal, timezone Europe/London, no campaign"
    ]
    assert ask(store, "channel timezone #den default", config=cfg) == [
        "#Den timezone: America/Los_Angeles (reset to default)"
    ]
    assert ask(store, "channel list", config=cfg) == [
        "#Den: joined, chattiness 3 normal, no campaign"
    ]
    assert ask(store, "channel timezone #den Mars/Olympus", config=cfg)[0].startswith(
        'unknown timezone "Mars/Olympus"'
    )


def levels(store):
    return {i["name"]: i for i in store.channel_items()}


def test_channel_set_pins_the_channel_and_keeps_an_owner_move(store):
    store.put_channel("efnet", "#den", {"joined": True, "chattiness": 3})

    ask(store, "channel set #den 4")

    assert levels(store)["#den"]["pinned"] is True
    (move,) = store.knobs()
    assert (move["source"], move["old"], move["new"]) == ("owner", 3, 4)
    assert move["channel"] == "#den"


def test_channel_set_to_the_level_it_has_keeps_no_move_but_still_pins(store):
    store.put_channel("efnet", "#den", {"joined": True, "chattiness": 3})

    ask(store, "channel set #den normal")

    assert store.knobs() == []
    assert levels(store)["#den"]["pinned"] is True


def test_channel_set_auto_unpins_and_leaves_the_level(store):
    store.put_channel(
        "efnet", "#den", {"joined": True, "chattiness": 4, "pinned": True}
    )

    got = ask(store, "channel set #den auto")

    assert got == ["#den unpinned; the review may tune it again (chattiness 4 chatty)"]
    assert "pinned" not in levels(store)["#den"]
    assert levels(store)["#den"]["chattiness"] == 4
    assert store.knobs() == []


def test_channel_list_shows_a_pinned_channel(store):
    store.put_channel(
        "efnet", "#den", {"joined": True, "chattiness": 4, "pinned": True}
    )

    assert "pinned" in ask(store, "channel list")[0]


def test_a_channel_name_with_two_hashes_and_a_pipe_works_in_every_command(store):
    assert ask(store, "channel join ##Ada|") == [
        "joining ##Ada|; the relay follows within a minute"
    ]
    assert ask(store, "channel set ##ada\\ shy")[0].startswith(
        "##Ada| chattiness 1 shy"
    )
    assert ask(store, "channel list") == [
        "##Ada|: joined, chattiness 1 shy, pinned, no campaign"
    ]
    store.db.put("NET#efnet", "WAITING", {"channels": ["##ada|"]})
    assert ask(store, "channel list") == [
        "##Ada|: waiting for its owner, chattiness 1 shy, pinned, no campaign"
    ]
    assert ask(store, "channel part ##ADA|") == [
        "leaving ##Ada|; the relay follows within a minute"
    ]
    assert [i["name"] for i in store.channel_items()] == ["##Ada|"]
