import pytest

from camosur.runner.store import DirectoryStore, S3Store, open_store

ESCAPES = (
    "",
    "/etc/passwd",
    "../escape",
    "map/../../escape",
    "map//escape",
    "map/./escape",
    "map\\..\\escape",
    "map/a\x00b",
    "map/.hidden",
)


@pytest.mark.parametrize("key", ESCAPES)
@pytest.mark.parametrize(
    "action",
    [
        lambda store, key: store.put(key, b"x", "text/plain"),
        lambda store, key: store.get(key),
        lambda store, key: store.delete(key),
        lambda store, key: store.keys(f"{key}/"),
        lambda store, key: store.folders(f"{key}/"),
    ],
    ids=["put", "get", "delete", "keys", "folders"],
)
def test_no_directory_access_leaves_the_root(key, action, tmp_path):
    with pytest.raises(ValueError, match="invalid store path"):
        action(DirectoryStore(str(tmp_path / "out")), key)
    assert not list(tmp_path.rglob("*"))


@pytest.mark.parametrize("key", ESCAPES)
def test_an_s3_put_refuses_the_same_keys(key):
    with pytest.raises(ValueError, match="invalid store path"):
        S3Store(None, "bucket", "").put(key, b"x", "text/plain")


def test_an_object_comes_back_with_its_metadata_until_deleted(tmp_path):
    store = DirectoryStore(str(tmp_path))

    where = store.put("review/r/report.html", b"<p>", "text/html", metadata={"k": "v"})

    assert where == str(tmp_path / "review" / "r" / "report.html")
    assert store.get("review/r/report.html") == (b"<p>", {"k": "v"})
    assert store.keys("review/") == ["review/r/report.html"]
    store.put("review/r/report.html", b"<b>", "text/html")
    assert store.get("review/r/report.html") == (b"<b>", {})
    store.delete("review/r/report.html")
    store.delete("review/r/report.html")
    assert store.get("review/r/report.html") is None
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_a_folder_is_listed_only_once_it_holds_an_object(tmp_path):
    store = DirectoryStore(str(tmp_path))
    assert (store.folders("review/"), store.keys("review/")) == ([], [])
    (tmp_path / "review" / "half").mkdir(parents=True)
    (tmp_path / "review" / "half" / ".tmp-1").write_bytes(b"partial")
    store.put("review/whole/artifact.json", b"{}", "application/json")
    store.put("review/loose.json", b"{}", "application/json")

    assert store.folders("review/") == ["whole"]
    assert store.keys("review/") == [
        "review/loose.json",
        "review/whole/artifact.json",
    ]


def test_a_missing_object_is_none_even_below_a_file(tmp_path):
    store = DirectoryStore(str(tmp_path))
    store.put("map/a", b"x", "text/plain")

    assert store.get("map") is None
    assert store.get("map/a/b") is None


def test_open_store_picks_the_implementation_from_out(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(
        "camosur.shared.aws.client", lambda service, **kw: made.append((service, kw))
    )

    assert isinstance(open_store(str(tmp_path)), DirectoryStore)
    store = open_store("s3://bucket/bot", "r")
    assert (store.bucket, store.prefix) == ("bucket", "bot/")
    assert made == [("s3", {"region_name": "r"})]
