import base64
import json
import sys

from botocore.exceptions import ClientError

from brain.app import build
from brain.config import Config
from brain.store import Store
from brain.west_marches.store import campaign_store
from brain.west_marches.tiles import TILE_INTERVAL_SECONDS, TILE_PROMPTS, ensure_tiles


def _config(usd_per_day: float = 1.0, usd_per_image: float = 0.04) -> Config:
    return Config.from_dict(
        {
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
                "usd_per_day": usd_per_day,
                "usd_per_month": 10.0,
                "soft_ratio": 0.8,
                "lines_per_hour": 10,
            },
            "map": {
                "url": "https://example.com/map",
                "style": "generated",
                "bucket": "b",
                "image_model": "stability.stable-image-core-v1:1",
                "usd_per_image": usd_per_image,
            },
        }
    )


class Clock:
    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def minute(self) -> None:
        self.now += TILE_INTERVAL_SECONDS


def _webp(n: int) -> dict:
    img = base64.b64encode(f"webp-{n}".encode()).decode("ascii")
    return {
        "body": json.dumps({"images": [img]}).encode(),
        "contentType": "application/json",
    }


def _campaign(db, clock, **config):
    store = Store(db, clock=clock)
    app = build(_config(**config), store, object())
    store.put_channel("efnet", "#tavern", {"joined": True})
    campaign_store(store).create_campaign(
        "west", "efnet##tavern", "2026-12-01", 42, "Ashford"
    )
    return store, app


def test_ensure_tiles_generates_one_tile_a_minute_and_caches_them(db):
    calls = []

    class FakeClient:
        def invoke_model(self, **kwargs):
            calls.append(kwargs)
            return _webp(len(calls))

    clock = Clock()
    store, app = _campaign(db, clock)

    for made in range(1, len(TILE_PROMPTS) + 1):
        hrefs, files, hashes = ensure_tiles(
            app, "west", "Ashford", client_factory=lambda _a: FakeClient()
        )
        assert len(calls) == made
        assert len(hrefs) == len(files) == len(hashes) == made
        clock.minute()

    assert set(hrefs) == set(TILE_PROMPTS)
    assert set(files) == {f"tiles/{k}.webp" for k in TILE_PROMPTS}

    # Spend recorded: 7 * $0.04 = $0.28
    day_spend, _ = store.spend("2023-11-14", "2023-11")
    assert abs(day_spend - 0.28) < 1e-6

    # Once every tile is cached, no minute makes a Bedrock call
    hrefs2, files2, hashes2 = ensure_tiles(
        app, "west", "Ashford", client_factory=lambda _a: FakeClient()
    )
    assert len(calls) == len(TILE_PROMPTS)
    assert hrefs2 == hrefs and files2 == files and hashes2 == hashes


def test_ensure_tiles_makes_one_attempt_in_a_minute_however_often_it_is_called(db):
    calls = []

    class FakeClient:
        def invoke_model(self, **kwargs):
            calls.append(kwargs)
            return _webp(len(calls))

    clock = Clock()
    _store, app = _campaign(db, clock)

    for _ in range(30):
        ensure_tiles(app, "west", "Ashford", client_factory=lambda _a: FakeClient())
        clock.now += 2
    assert len(calls) == 1


def test_a_failed_tile_waits_for_the_next_minute_and_the_others_still_publish(db):
    calls = []

    class FlakyClient:
        def invoke_model(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise RuntimeError("throttled")
            return _webp(len(calls))

    clock = Clock()
    _store, app = _campaign(db, clock)

    def again():
        return ensure_tiles(
            app, "west", "Ashford", client_factory=lambda _a: FlakyClient()
        )[0]

    assert again() == {}
    assert len(calls) == 1
    clock.now += TILE_INTERVAL_SECONDS - 1
    assert again() == {}
    assert len(calls) == 1
    clock.now += 1
    assert len(again()) == 1
    assert len(calls) == 2


def test_ensure_tiles_stops_generating_when_the_budget_is_spent(db):
    calls = []

    class FakeClient:
        def invoke_model(self, **kwargs):
            calls.append(kwargs)
            return _webp(len(calls))

    # A daily cap of $0.10 pays for two tiles at $0.04 each
    clock = Clock()
    _store, app = _campaign(db, clock, usd_per_day=0.10, usd_per_image=0.04)

    for _ in range(5):
        hrefs, _files, _hashes = ensure_tiles(
            app, "west", "Ashford", client_factory=lambda _a: FakeClient()
        )
        clock.minute()
    assert len(hrefs) == 2
    assert len(calls) == 2


def test_ensure_tiles_access_denied_marks_hard_budget(db):
    class DeniedClient:
        def invoke_model(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "denied"}},
                "InvokeModel",
            )

    store = Store(db, clock=lambda: 1_700_000_000.0)
    app = build(_config(), store, object())
    store.put_channel("efnet", "#tavern", {"joined": True})
    campaign_store(store).create_campaign(
        "west", "efnet##tavern", "2026-12-01", 42, "Ashford"
    )

    hrefs, _files, _hashes = ensure_tiles(
        app, "west", "Ashford", client_factory=lambda _a: DeniedClient()
    )
    assert hrefs == {}
    assert store.budget_state().get("hard_until", "") > "2023-11-14"


def test_ensure_tiles_without_boto3_keeps_cached_tiles_and_leaves_the_rest_plain(
    db, monkeypatch, caplog
):
    monkeypatch.setitem(sys.modules, "boto3", None)
    store = Store(db, clock=lambda: 1_700_000_000.0)
    app = build(_config(), store, object())
    store.put_channel("efnet", "#tavern", {"joined": True})
    campaign_store(store).create_campaign(
        "west", "efnet##tavern", "2026-12-01", 42, "Ashford"
    )
    cached = base64.b64encode(b"cached").decode("ascii")
    campaign_store(store).put_tile("west", "town", cached, "image/webp")

    with caplog.at_level("WARNING", logger="brain"):
        hrefs, _files, _hashes = ensure_tiles(app, "west", "Ashford")

    assert list(hrefs) == ["town"]
    assert caplog.text.count("boto3") == 1
