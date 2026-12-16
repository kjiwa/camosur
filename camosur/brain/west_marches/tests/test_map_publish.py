"""Publishing the campaign page when the public state of a campaign changes."""

from margrave import campaigns, expedition

from camosur.brain.config import Config
from camosur.brain.west_marches.maps import publish_all
from camosur.brain.west_marches.store import campaign_store
from camosur.brain.west_marches.tests.support import discover_hex


def _base_config(out: str = "", region: str = "") -> Config:
    return Config.from_dict(
        {
            "networks": {"efnet": {"nicks": ["bot"]}},
            "routes": {"banter": "us.amazon.nova-lite-v1:0"},
            "out": out,
            "pages": {"url": "https://example.com"},
            "aws": {"region": region},
        }
    )


def test_worker_publishes_map_only_when_public_state_changes(db):
    from camosur.brain.app import build
    from camosur.brain.store import Store

    published = []

    def capture(key, files):
        published.append((key, sorted(files.keys()), files["map.html"][0].decode()))

    store = Store(db, clock=lambda: 1_700_000_000.0)
    cfg = _base_config("s3://b")
    app = build(cfg, store, object(), publish_map=capture)
    store.put_channel("efnet", "#tavern", {"joined": True})
    store.put_channel("efnet", "#old", {"joined": True})
    gs = campaign_store(store)
    assert gs.create_campaign("west", "efnet##tavern", "2026-12-01", 42, "Ashford")
    assert gs.create_campaign("old", "efnet##old", "2026-11-01", 99, "Oldtown")
    assert gs.close_campaign("old", "efnet##old", "2026-11-15")

    state: dict[str, str] = {}
    publish_all(app, state)
    assert len(published) == 1
    assert published[0][0] == "efnet/west"
    assert published[0][1] == ["map.html", "map.svg"]

    # Unchanged state skips publish
    publish_all(app, state)
    assert len(published) == 1

    # Adding a hex note does NOT republish
    discover_hex(
        gs, "west", 1, 0, {"terrain": "F", "feature": "ruins", "stage": 0, "notes": []}
    )
    publish_all(app, state)
    assert len(published) == 2

    discover_hex(
        gs,
        "west",
        1,
        0,
        {"terrain": "F", "feature": "ruins", "stage": 0, "notes": ["secret"]},
    )
    publish_all(app, state)
    assert len(published) == 2

    # Party move republishes
    exp = expedition.Expedition(
        id="0001",
        status=expedition.ACTIVE,
        goal="explore",
        leader="ada",
        party=("ada",),
        started=1_700_000_000.0,
        hex=(1, 0),
    )
    campaigns.save_expedition(gs, "west", exp, {})
    publish_all(app, state)
    assert len(published) == 3
    assert "Party at 1,0: forest (ruins)" in published[2][2]
