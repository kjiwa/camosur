import pytest

from camosur.brain.app import ignore
from camosur.brain.config import Config
from camosur.brain.tests.west_marches_support import discover_hex
from camosur.brain.west_marches import campaigns
from camosur.runner.maps import map_publisher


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


def test_filesystem_publisher_writes_atomically_and_blocks_traversal(tmp_path):
    pub = map_publisher(_base_config(str(tmp_path)))
    pub(
        "efnet/west",
        {
            "map.html": (b"<h1>ok</h1>", "text/html"),
            "art/P.webp": (b"img", "image/webp"),
        },
    )

    assert (
        tmp_path / "map" / "efnet" / "west" / "map.html"
    ).read_bytes() == b"<h1>ok</h1>"
    assert (
        tmp_path / "map" / "efnet" / "west" / "art" / "P.webp"
    ).read_bytes() == b"img"

    with pytest.raises(ValueError, match="invalid store path"):
        pub("../escape", {"map.html": (b"x", "text/html")})
    with pytest.raises(ValueError, match="invalid store path"):
        pub("efnet/west", {"../evil.html": (b"x", "text/html")})


@pytest.mark.parametrize(
    ("out", "key"),
    [
        ("s3://maps-bucket", "map/efnet/west/map.html"),
        ("s3://maps-bucket/custom/", "custom/map/efnet/west/map.html"),
    ],
)
def test_s3_publisher_puts_under_the_map_prefix_of_out(out, key, monkeypatch):
    calls = []

    class FakeS3:
        def put_object(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr("camosur.shared.aws.client", lambda service, **kwargs: FakeS3())
    pub = map_publisher(_base_config(out))
    pub("efnet/west", {"map.html": (b"<html>", "text/html; charset=utf-8")})

    assert calls == [
        {
            "Bucket": "maps-bucket",
            "Key": key,
            "Body": b"<html>",
            "ContentType": "text/html; charset=utf-8",
            "CacheControl": "no-cache",
        }
    ]


def test_s3_publisher_caches_only_non_html_objects(monkeypatch):
    calls = []

    class FakeS3:
        def put_object(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr("camosur.shared.aws.client", lambda service, **kwargs: FakeS3())
    pub = map_publisher(_base_config("s3://b"))
    pub(
        "efnet/west",
        {
            "map.html": (b"<html>", "text/html; charset=utf-8"),
            "tile.png": (b"png", "image/png"),
            "map.css": (b"css", "text/css"),
        },
    )

    cache = {c["Key"].rsplit("/", 1)[1]: c["CacheControl"] for c in calls}
    assert cache == {
        "map.html": "no-cache",
        "tile.png": "public, max-age=60",
        "map.css": "public, max-age=60",
    }


def test_s3_publisher_builds_its_client_with_short_timeouts(monkeypatch):
    made = []
    monkeypatch.setattr(
        "boto3.client", lambda service, **kwargs: made.append((service, kwargs))
    )

    map_publisher(_base_config("s3://b", "r"))

    ((service, kwargs),) = made
    assert (service, kwargs["region_name"]) == ("s3", "r")
    config = kwargs["config"]
    assert (config.connect_timeout, config.read_timeout) == (5, 10)


def test_without_an_out_the_map_is_not_published():
    assert map_publisher(_base_config()) is ignore


def test_worker_publishes_map_only_when_public_state_changes(db):
    from camosur.brain.app import build
    from camosur.brain.store import Store
    from camosur.brain.west_marches import expedition
    from camosur.brain.west_marches.maps import publish_all
    from camosur.brain.west_marches.store import campaign_store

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
