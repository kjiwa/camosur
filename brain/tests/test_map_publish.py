import pytest

from brain.app import ignore
from brain.config import Config, MapConfig
from brain.tests.west_marches_support import discover_hex
from runner.maps import map_publisher


def _base_config(map_cfg: dict | None = None) -> Config:
    raw = {
        "timezone": "UTC",
        "bedrock_region": "us-west-2",
        "owner_handle": "owner",
        "networks": {"efnet": {"nicks": ["bot"]}},
        "routes": {
            "banter": {
                "model_id": "us.amazon.nova-lite-v1:0",
                "speaks": True,
                "max_output_tokens": 100,
                "input_usd_per_mtok": 0.06,
                "output_usd_per_mtok": 0.24,
            },
            "guard": {
                "model_id": "us.amazon.nova-lite-v1:0",
                "speaks": False,
                "max_output_tokens": 30,
                "input_usd_per_mtok": 0.06,
                "output_usd_per_mtok": 0.24,
            },
            "reflection": {
                "model_id": "us.amazon.nova-lite-v1:0",
                "speaks": False,
                "max_output_tokens": 200,
                "input_usd_per_mtok": 0.06,
                "output_usd_per_mtok": 0.24,
            },
        },
        "budget": {
            "usd_per_day": 1.0,
            "usd_per_month": 10.0,
            "soft_ratio": 0.8,
            "lines_per_hour": 10,
        },
    }
    if map_cfg is not None:
        raw["map"] = map_cfg
    return Config.from_dict(raw)


def test_map_config_validation():
    assert _base_config(None).map is None

    cfg = _base_config({"url": "https://example.com/map/", "bucket": "my-bucket"})
    assert cfg.map == MapConfig(url="https://example.com/map", bucket="my-bucket")

    with pytest.raises(ValueError, match="map.url"):
        _base_config({"url": ""})
    with pytest.raises(ValueError, match="map.style"):
        _base_config({"url": "https://x/map", "style": "watercolor"})
    with pytest.raises(ValueError, match="mutually exclusive"):
        _base_config({"url": "https://x/map", "directory": "/tmp/m", "bucket": "b"})
    with pytest.raises(ValueError, match="image_model"):
        _base_config({"url": "https://x/map", "style": "generated"})


def test_filesystem_publisher_writes_atomically_and_blocks_traversal(tmp_path):
    cfg = _base_config({"url": "https://x/map", "directory": str(tmp_path)})
    pub = map_publisher(cfg)
    pub(
        "efnet/west",
        {
            "map.html": (b"<h1>ok</h1>", "text/html"),
            "tiles/P.webp": (b"img", "image/webp"),
        },
    )

    assert (tmp_path / "efnet" / "west" / "map.html").read_bytes() == b"<h1>ok</h1>"
    assert (tmp_path / "efnet" / "west" / "tiles" / "P.webp").read_bytes() == b"img"

    with pytest.raises(ValueError, match="invalid map path"):
        pub("../escape", {"map.html": (b"x", "text/html")})
    with pytest.raises(ValueError, match="invalid map path"):
        pub("efnet/west", {"../evil.html": (b"x", "text/html")})


def test_s3_compatible_publisher_sets_endpoint_and_cache_control():
    calls = []

    class FakeS3:
        def put_object(self, **kwargs):
            calls.append(kwargs)

    factory_args = []

    def fake_factory(service, **kwargs):
        factory_args.append((service, kwargs))
        return FakeS3()

    cfg = _base_config(
        {
            "url": "https://r2.example.com/map",
            "bucket": "maps-bucket",
            "prefix": "custom",
            "endpoint_url": "https://123.r2.cloudflarestorage.com",
            "region": "auto",
        }
    )
    pub = map_publisher(cfg, client_factory=fake_factory)
    pub("efnet/west", {"map.html": (b"<html>", "text/html; charset=utf-8")})

    assert factory_args == [
        (
            "s3",
            {
                "region_name": "auto",
                "endpoint_url": "https://123.r2.cloudflarestorage.com",
            },
        )
    ]
    assert calls == [
        {
            "Bucket": "maps-bucket",
            "Key": "custom/efnet/west/map.html",
            "Body": b"<html>",
            "ContentType": "text/html; charset=utf-8",
            "CacheControl": "no-cache",
        }
    ]


def test_s3_publisher_caches_only_non_html_objects():
    calls = []

    class FakeS3:
        def put_object(self, **kwargs):
            calls.append(kwargs)

    pub = map_publisher(
        _base_config({"url": "https://x/map", "bucket": "b"}),
        client_factory=lambda service, **kwargs: FakeS3(),
    )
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

    map_publisher(_base_config({"url": "https://x/map", "bucket": "b", "region": "r"}))

    ((service, kwargs),) = made
    assert (service, kwargs["region_name"]) == ("s3", "r")
    config = kwargs["config"]
    assert (config.connect_timeout, config.read_timeout) == (5, 10)


def test_disabled_map_returns_ignore():
    assert map_publisher(_base_config(None)) is ignore
    assert map_publisher(_base_config({"url": "https://x/map"})) is ignore


def test_worker_publishes_map_only_when_public_state_changes(db):
    from brain.app import build
    from brain.store import Store
    from brain.west_marches import expedition
    from brain.west_marches.maps import publish_all
    from brain.west_marches.store import campaign_store

    published = []

    def capture(key, files):
        published.append((key, sorted(files.keys()), files["map.html"][0].decode()))

    store = Store(db, clock=lambda: 1_700_000_000.0)
    cfg = _base_config({"url": "https://example.com/map", "bucket": "b"})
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
    gs.save_expedition("west", exp, {})
    publish_all(app, state)
    assert len(published) == 3
    assert "Party at 1,0: forest (ruins)" in published[2][2]
