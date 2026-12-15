import json
import logging
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import replace

import pytest

from camosur.brain import links
from camosur.brain.config import Pages
from camosur.brain.review import inbox
from camosur.brain.store import Store
from camosur.brain.tests.commands_support import CONFIG, ask
from camosur.brain.web import protocol, status
from camosur.runner import web
from camosur.runner.review import review_answer_dropper, review_answers
from camosur.runner.store import DirectoryStore
from camosur.shared.sqlite import Db

KEY = b"test-signing-key"
NOW = 1_800_000_000.0
RUN = "2026-12-14T0900Z"
SCRIPT = "alert(1)"
SOURCE = protocol.script_source(SCRIPT)
STATUS_TOKEN = links.issue(KEY, NOW, 60)
REVIEW_TOKEN = links.issue(KEY, NOW, 60, scope=f"review/{RUN}")
COOKIE = f"{status.COOKIE}={STATUS_TOKEN}"
ANSWER = f"/review/{RUN}/answer?t={REVIEW_TOKEN}"
SECTIONS = {
    "presence": {
        "title": "Presence",
        "rows": [{"label": "Link", "value": "<up>", "caption": "a & b"}],
    },
    "channels": {"title": "Channels", "rows": []},
}


@pytest.fixture
def objects(tmp_path):
    return DirectoryStore(str(tmp_path / "out"))


@pytest.fixture
def store():
    return Store(Db())


@pytest.fixture
def site(objects):
    return web.Site(objects, lambda: KEY, lambda: NOW)


def publish_report(objects, hashes=SOURCE):
    objects.put(
        protocol.report_key(RUN),
        b"<html>report</html>",
        "text/html",
        metadata={"script-hashes": hashes},
    )


def test_the_shared_modules_import_without_boto3_or_third_party_code():
    probe = (
        "import sys; import camosur.brain.links, camosur.brain.web.protocol; "
        "bad = [m for m in sys.modules if m.split('.')[0] in "
        "('boto3', 'botocore', 'pydantic', 'genai_prices') or m == 'camosur.brain.config']; "
        "sys.exit(', '.join(bad) or 0)"
    )
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_root_redirects_to_the_status_page(site):
    response = site.get("/")
    assert (response.status, response.headers["Location"]) == (302, "/status")


def test_sign_in_allows_only_its_own_script(site):
    response = site.get("/signin")
    csp = response.headers["Content-Security-Policy"]
    html = response.body.decode()
    script = html[html.index("<script>") + 8 : html.index("</script>")]
    assert response.status == 200
    assert f"script-src {protocol.script_source(script)};" in csp
    assert f'"{status.COOKIE}="' in script
    assert f"Max-Age={links.TOKEN_TTL_SECONDS}" in script


@pytest.mark.parametrize(
    "cookie",
    [
        "",
        f"{status.COOKIE}=nonsense",
        f"{status.COOKIE}={links.issue(KEY, NOW - 120, 60)}",
        f"{status.COOKIE}={links.issue(b'other', NOW, 60)}",
        f"{status.COOKIE}={REVIEW_TOKEN}",
        f"{status.COOKIE}=1é.é",
    ],
)
def test_status_refuses_a_bad_token(site, objects, cookie):
    objects.put(protocol.STATUS_OBJECT, b'{"sections": {}}', "application/json")
    response = site.get("/status", cookie)
    assert response.status == 403
    assert protocol.STATUS_EXPIRED.encode() in response.body


def test_status_renders_the_published_sections_escaped(site, objects):
    body = json.dumps({"sections": SECTIONS}).encode()
    objects.put(protocol.STATUS_OBJECT, body, "application/json")
    response = site.get("/status", f"other=1; bad cookie; {COOKIE}")
    html = response.body.decode()
    assert response.status == 200
    assert "&lt;up&gt;" in html and "a &amp; b" in html
    assert "No channels joined yet." in html
    assert "unavailable" in html  # the three unpublished sections
    assert response.headers["Cache-Control"] == "no-store"


def test_status_before_the_first_publish_says_so(site):
    assert status.NOT_PUBLISHED.encode() in site.get("/status", COOKIE).body


@pytest.mark.parametrize("body", [b"{", b"[]", b'{"sections": {"spend": 3}}', b"{}"])
def test_status_that_cannot_be_read_offers_a_retry(site, objects, body):
    objects.put(protocol.STATUS_OBJECT, body, "application/json")
    response = site.get("/status", COOKIE)
    assert response.status == 503
    assert status.UNREADABLE.encode() in response.body
    assert b'href="/status"' in response.body


def test_the_report_is_served_with_its_script_hashes(site, objects):
    publish_report(objects)
    response = site.get(f"/review/{RUN}?t={REVIEW_TOKEN}")
    assert response.status == 200
    assert response.body == b"<html>report</html>"
    assert response.headers["Content-Security-Policy"] == (
        f"{protocol.PRIVATE_CSP}; script-src {SOURCE}; connect-src 'self'"
    )
    assert response.headers["Referrer-Policy"] == "no-referrer"


def test_metadata_that_is_not_hashes_allows_no_script(site, objects):
    publish_report(objects, "'unsafe-inline'")
    response = site.get(f"/review/{RUN}?t={REVIEW_TOKEN}")
    assert response.headers["Content-Security-Policy"] == protocol.PRIVATE_CSP


@pytest.mark.parametrize(
    "query", ["", "?t=", f"?t={STATUS_TOKEN}", f"?x={REVIEW_TOKEN}"]
)
def test_review_refuses_a_link_that_does_not_open_the_run(site, objects, query):
    publish_report(objects)
    assert site.get(f"/review/{RUN}{query}").status == 403
    assert site.post(f"/review/{RUN}/answer{query}", b"{}").status == 403
    assert objects.keys("review/answers/") == []


def test_an_unreadable_key_is_unavailable(objects):
    site = web.Site(objects, lambda: None)
    assert site.get("/status", COOKIE).status == 503
    assert site.get(f"/review/{RUN}?t={REVIEW_TOKEN}").status == 503
    assert site.post(ANSWER, b"{}").status == 503


def test_an_answer_is_stored_for_the_brain(site, objects):
    response = site.post(ANSWER, b'{"check": 3, "verdict": "no", "extra": 1}')
    assert response.status == 204
    stored = json.loads(objects.get(protocol.answer_key(3)).body)
    assert stored == {"check": 3, "verdict": "no", "run": RUN}


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"[]",
        b"{",
        b"\xff",
        b'{"check": 0, "verdict": "yes"}',
        b'{"check": true, "verdict": "yes"}',
        b'{"check": "3", "verdict": "yes"}',
        b'{"check": 3, "verdict": "maybe"}',
        b'{"check": 3, "verdict": ["yes"]}',
    ],
)
def test_a_body_that_is_not_an_answer_is_refused(site, objects, body):
    assert site.post(ANSWER, body).status == 400
    assert objects.keys("review/answers/") == []


def test_an_answer_over_the_size_limit_is_refused(site):
    assert site.post(ANSWER, b" " * (protocol.MAX_ANSWER_BYTES + 1)).status == 413


@pytest.mark.parametrize("name", ["map.html", "map.svg"])
def test_a_map_is_public(site, objects, name):
    objects.put(f"map/irc/The Long Reach/{name}", b"<x/>", "text/plain")
    response = site.get(f"/map/irc/The%20Long%20Reach/{name}")
    assert (response.status, response.body) == (200, b"<x/>")
    assert "frame-ancestors" in response.headers["Content-Security-Policy"]


@pytest.mark.parametrize(
    "target",
    [
        "/map/",
        "/map/irc",
        "/map/irc/",
        "/map/irc/none/map.html",
        "/map/../secret.html",
        "/map/%2e%2e/secret.html",
        "/map/..%2f..%2fsecret.html",
        "/map/%2fetc%2fpasswd.html",
        "/map/a%5c..%5csecret.html",
        "/map/%00.html",
        "/map/.hidden.html",
        "/map/" + "a" * 5000 + ".html",
        "/map/irc/map.json",
        "/status/sections.json",
        "/review/answers/1.json",
        "//map/irc/map.html",
        "/index.html",
        "/review/2026",
    ],
)
def test_nothing_else_is_served(site, objects, tmp_path, target):
    (tmp_path / "secret.html").write_text("secret")
    objects.put("map/irc/c/map.html", b"<x/>", "text/html")
    objects.put("map/irc/map.json", b"{}", "application/json")
    response = site.get(target)
    assert response.status == 404
    assert b"secret" not in response.body


def free_port() -> int:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        return held.getsockname()[1]


def local_config(tmp_path, port):
    listen = f"127.0.0.1:{port}"
    return replace(
        CONFIG,
        out=str(tmp_path / "out"),
        pages=Pages(f"http://{listen}", listen),
    )


@pytest.fixture
def served(tmp_path):
    config = local_config(tmp_path, free_port())
    store = Store(Db(str(tmp_path / "camosur.db")))
    server = web.start(config, store)
    yield config, store
    server.stop()


def fetch(url, data=None, headers=None, method=None):
    request = urllib.request.Request(url, data, headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def test_the_owners_links_open_with_no_config(served):
    config, store = served
    status_line = ask(store, "status", config=config)[-1]
    token = status_line.rpartition("#token=")[2]
    assert status_line.startswith(f"page: {config.pages.url}/signin#token=")
    code, _, body = fetch(
        f"{config.pages.url}/status", headers={"Cookie": f"{status.COOKIE}={token}"}
    )
    assert code == 200
    assert status.NOT_PUBLISHED.encode() in body


def test_the_key_is_made_once_per_database(tmp_path):
    store = Store(Db(str(tmp_path / "camosur.db")))
    first = store.signing_key()
    assert len(first) == 64
    assert Store(Db(str(tmp_path / "camosur.db"))).signing_key() == first
    assert Store(Db(str(tmp_path / "other.db"))).signing_key() != first


@pytest.mark.parametrize("out", ["", "s3://bucket/prefix"])
def test_nothing_is_served_without_a_directory(store, out):
    pages = Pages("https://example.test")
    assert web.start(replace(CONFIG, out=out, pages=pages), store) is None
    assert len(ask(store, "status", config=replace(CONFIG, out=out, pages=pages))) == 1


def test_a_port_in_use_says_why(tmp_path, store):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        config = local_config(tmp_path, taken.getsockname()[1])
        with pytest.raises(web.Unbound, match="the address is in use"):
            web.start(config, store)


def test_responses_name_no_version_and_requests_log_no_token(served, caplog, capfd):
    config, _ = served
    caplog.set_level(logging.DEBUG)
    url = f"{config.pages.url}/review/{RUN}?t=sekrit"
    for method in ("GET", "HEAD", "DELETE"):
        code, headers, body = fetch(url, method=method)
        assert headers["Server"] == "camosur"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert b"sekrit" not in body and b"Traceback" not in body
    assert code == 501
    code, _, body = fetch(f"{url}", data=b"x" * 100_000)
    assert code == 404
    assert "sekrit" not in caplog.text + "".join(capfd.readouterr())


def test_a_malformed_request_echoes_nothing(served, capfd):
    config, _ = served
    port = int(config.pages.listen.rpartition(":")[2])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        raw.sendall(b"GET /?t=sekrit one two three\r\n\r\n")
        reply = raw.recv(4096)
    assert b"sekrit" not in reply
    assert "sekrit" not in "".join(capfd.readouterr())


def test_a_failure_is_a_plain_500(served, monkeypatch, caplog):
    config, _ = served

    def boom(*args):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(web.Site, "get", boom)
    code, _, body = fetch(f"{config.pages.url}/status")
    assert (code, body) == (500, b"Internal server error")
    assert "secret detail" not in caplog.text


def test_a_post_without_a_length_is_refused(served):
    config, _ = served
    port = int(config.pages.listen.rpartition(":")[2])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        raw.sendall(f"POST {ANSWER} HTTP/1.1\r\n\r\n".encode())
        assert raw.recv(4096).startswith(b"HTTP/1.0 400")


def test_a_posted_answer_settles_the_check(served, monkeypatch):
    config, store = served
    flag = store.add_flag(
        "#lobby", "EV#2026-12-14T09:00:00.000Z#000001", "note", "t", [],
        status="check", property="talked_over", reason="r", run=RUN,
        network="efnet", judge_verdict="unsure",
    )  # fmt: skip
    token = links.issue(store.signing_key(), time.time(), 60, f"review/{RUN}")
    code, _, _ = fetch(
        f"{config.pages.url}/review/{RUN}/answer?t={token}",
        data=json.dumps({"check": flag, "verdict": "no"}).encode(),
    )
    assert code == 204
    app = type("App", (), {})()
    app.store, app.config = store, config
    app.fetch_answers = review_answers(config)
    app.drop_answer = review_answer_dropper(config)
    inbox.answers(app)
    assert [f["status"] for f in store.flags()] == ["no"]
    assert app.fetch_answers() == []
