from camosur.brain.west_marches.store import campaign_store


def test_campaign_create_refuses_a_second_campaign_on_a_channel(store):
    gs = campaign_store(store)
    store.put_channel("efnet", "#a", {"joined": True})
    store.put_channel("efnet", "#b", {"joined": True})
    assert gs.create_campaign("west", "efnet##a", "2026-11-20", 7, "Oakby") is True
    assert gs.create_campaign("other", "efnet##a", "2026-11-20", 7, "Oakby") is False
    assert gs.campaign("other") == {}
    assert gs.campaign("west") == {
        "channel": "efnet##a",
        "created": "2026-11-20",
        "seed": 7,
        "town": "Oakby",
    }
    channels = {i["name"]: i for i in store.channel_items()}
    assert channels["#a"]["campaign"] == "west"
    assert "campaign" not in channels["#b"]


def test_campaign_create_refuses_a_reused_name_and_a_missing_channel(store):
    gs = campaign_store(store)
    store.put_channel("efnet", "#a", {"joined": True})
    store.put_channel("efnet", "#b", {"joined": True})
    assert gs.create_campaign("west", "efnet##a", "2026-11-20", 7, "Oakby") is True
    assert gs.create_campaign("west", "efnet##b", "2026-11-21", 7, "Oakby") is False
    assert (
        gs.create_campaign("north", "efnet##missing", "2026-11-21", 7, "Oakby") is False
    )
    assert gs.campaign("north") == {}


def test_campaign_close_marks_meta_and_frees_the_channel(store):
    gs = campaign_store(store)
    store.put_channel("efnet", "#a", {"joined": True})
    gs.create_campaign("west", "efnet##a", "2026-11-20", 7, "Oakby")
    assert gs.close_campaign("west", "efnet##a", "2026-11-25") is True
    assert gs.campaign("west")["closed"] == "2026-11-25"
    assert "campaign" not in store.channel_items()[0]
    assert gs.close_campaign("west", "efnet##a", "2026-11-26") is False
    assert gs.campaign("west")["closed"] == "2026-11-25"
    assert gs.create_campaign("west", "efnet##a", "2026-11-27", 7, "Oakby") is False
    assert gs.create_campaign("east", "efnet##a", "2026-11-27", 7, "Oakby") is True


def test_campaign_at_finds_the_open_campaign_of_a_channel_pk(store):
    gs = campaign_store(store)
    store.put_channel("efnet", "#West", {"joined": True})
    store.put_channel("efnet", "#b", {"joined": True})
    gs.create_campaign("west", "efnet##West", "2026-11-20", 7, "Oakby")
    assert gs.campaign_at("CHAN#efnet##west") == "west"
    assert gs.campaign_at("CHAN#efnet##b") is None
    assert gs.campaign_at("PRIV#efnet#ada") is None
    gs.close_campaign("west", "efnet##West", "2026-11-25")
    assert gs.campaign_at("CHAN#efnet##west") is None
