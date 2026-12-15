import pytest

from camosur.brain.app import ignore
from camosur.brain.config import Config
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
