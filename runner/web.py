"""The owner's pages over HTTP, served from a directory `out`: sign-in, status and review
behind a signed token, and the public campaign maps."""

import errno
import json
import logging
import socket
import threading
import time
from collections.abc import Callable, Mapping
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import NamedTuple
from urllib.parse import parse_qs, unquote, urlsplit

from brain import links
from brain.config import Config
from brain.store import Store
from brain.web import protocol, status
from runner.store import ObjectStore, open_store
from shared.config import s3_target

LOG = logging.getLogger("brain.pages")

HTML = "text/html; charset=utf-8"
TEXT = "text/plain; charset=utf-8"
# Content type and cache policy of what a campaign publishes.
MAP_TYPES = {
    ".html": (HTML, "no-cache"),
    ".svg": ("image/svg+xml; charset=utf-8", "public, max-age=60"),
}
# What an over-long request body is read up to, so the refusal reaches the sender.
DRAIN_BYTES = 65536
# Seconds an idle connection is held.
IDLE_SECONDS = 30


class Response(NamedTuple):
    status: int
    body: bytes
    content_type: str
    headers: Mapping[str, str]


def _text(code: int, body: str = "") -> Response:
    return Response(code, body.encode(), TEXT, protocol.private_headers())


def _page(code: int, page: status.Page) -> Response:
    html, source = page
    return Response(code, html.encode(), HTML, protocol.private_headers(source))


def _message(code: int, title: str, sentence: str) -> Response:
    return _page(code, status.message_page(title, sentence))


def _not_found() -> Response:
    return _message(404, "Page not found", "There is no page at this address.")


def _unavailable() -> Response:
    return _message(503, "Unavailable", "The signing key could not be read. Reload.")


def _redirect(target: str) -> Response:
    headers = {**protocol.private_headers(), "Location": target}
    return Response(302, b"", TEXT, headers)


def _cookies(header: str, name: str) -> list[str]:
    pairs = (part.strip().partition("=") for part in header.split(";"))
    return [value for key, _, value in pairs if key == name]


class Site:
    """What each request is answered with."""

    def __init__(
        self,
        store: ObjectStore,
        key: Callable[[], bytes | None],
        clock: Callable[[], float] = time.time,
    ):
        self.store = store
        self.key = key
        self.clock = clock

    def get(self, target: str, cookie: str = "") -> Response:
        url = urlsplit(target)
        if url.path == "/":
            return _redirect("/status")
        if url.path == "/signin":
            return _page(200, status.signin_page())
        if url.path == "/status":
            return self._status(_cookies(cookie, status.COOKIE))
        if url.path.startswith("/map/"):
            return self._map(unquote(url.path.removeprefix("/")))
        match = protocol.REVIEW_PATH.fullmatch(url.path)
        return self._report(match[1], url.query) if match else _not_found()

    def post(self, target: str, body: bytes) -> Response:
        url = urlsplit(target)
        match = protocol.ANSWER_PATH.fullmatch(url.path)
        if match is None:
            return _text(404, "Not found")
        return self._answer(match[1], url.query, body)

    def _status(self, tokens: list[str]) -> Response:
        key = self.key()
        if key is None:
            return _unavailable()
        if not any(links.valid(key, t, self.clock()) for t in tokens):
            return _message(403, "Link expired", protocol.STATUS_EXPIRED)
        try:
            found = self.store.get(protocol.STATUS_OBJECT)
            sections = None if found is None else json.loads(found.body)["sections"]
            return _page(200, status.status_page(sections))
        except (*self.store.errors, ValueError, KeyError, TypeError, AttributeError):
            return _page(503, status.unreadable_page())

    def _map(self, key: str) -> Response:
        suffix = key[key.rfind(".") :]
        if suffix not in MAP_TYPES:
            return _not_found()
        try:
            found = self.store.get(key)
        except (*self.store.errors, ValueError):
            return _not_found()
        if found is None:
            return _not_found()
        content_type, cache = MAP_TYPES[suffix]
        headers = {**protocol.PUBLIC_HEADERS, "Cache-Control": cache}
        return Response(200, found.body, content_type, headers)

    def _denied(self, run: str, query: str) -> int | None:
        """The status refusing a link that does not open `run`, None when it does."""
        key = self.key()
        if key is None:
            return 503
        token = parse_qs(query).get("t", [""])[0]
        scope = links.review_scope(run)
        return None if links.valid(key, token, self.clock(), scope) else 403

    def _report(self, run: str, query: str) -> Response:
        refused = self._denied(run, query)
        if refused == 503:
            return _unavailable()
        if refused:
            return _message(403, "Link expired", protocol.REVIEW_EXPIRED)
        found = self.store.get(protocol.report_key(run))
        if found is None:
            return _not_found()
        headers = protocol.private_headers(found.metadata.get("script-hashes", ""))
        return Response(200, found.body, HTML, headers)

    def _answer(self, run: str, query: str, body: bytes) -> Response:
        refused = self._denied(run, query)
        if refused:
            return _text(refused, HTTPStatus(refused).phrase)
        if len(body) > protocol.MAX_ANSWER_BYTES:
            return _text(413, "Too large")
        answer = protocol.answer_object(body, run)
        if answer is None:
            return _text(400, "Bad request")
        self.store.put(*answer, "application/json")
        LOG.info("action=review_answer_received")
        return _text(204)


class Handler(BaseHTTPRequestHandler):
    timeout = IDLE_SECONDS
    server: "PagesServer"

    def do_GET(self) -> None:
        cookie = self.headers.get("Cookie", "")
        self._reply(partial(self.server.site.get, self.path, cookie))

    do_HEAD = do_GET

    def do_POST(self) -> None:
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()):
            self._send(_text(400, "Bad request"))
            return
        body = self.rfile.read(min(int(length), DRAIN_BYTES))
        self._reply(partial(self.server.site.post, self.path, body))

    def _reply(self, respond: Callable[[], Response]) -> None:
        try:
            response = respond()
        except Exception as err:  # noqa: BLE001 - no traceback reaches the client
            LOG.warning("action=page_failed error=%s", type(err).__name__)
            response = _text(500, "Internal server error")
        self._send(response)

    def _send(self, response: Response) -> None:
        self.send_response(response.status)
        for name, value in response.headers.items():
            self.send_header(name, value)
        if response.status != 204:
            self.send_header("Content-Type", response.content_type)
            self.send_header("Content-Length", str(len(response.body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(response.body)

    def send_error(self, code, message=None, explain=None) -> None:
        """The base class's refusals, without echoing the request."""
        self._send(_text(code, HTTPStatus(code).phrase))

    def version_string(self) -> str:
        return "camosur"

    def log_message(self, format, *args) -> None:
        """Silent: a request line holds the token."""


class PagesServer(ThreadingHTTPServer):
    def __init__(self, host: str, port: int, site: Site):
        self.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        self.site = site
        super().__init__((host, port), Handler)
        self.thread = threading.Thread(target=self.serve_forever, daemon=True)

    def server_bind(self) -> None:
        # HTTPServer's own looks the host name up, which can stall startup.
        TCPServer.server_bind(self)

    def handle_error(self, request, client_address) -> None:
        LOG.debug("action=page_connection_dropped")

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
        self.thread.join()


def serves(config: Config) -> bool:
    """True when the pages are this process's to serve: `out` is a directory."""
    return bool(config.out) and not s3_target(config.out)


def start(config: Config, store: Store) -> PagesServer | None:
    """The pages served on `[pages] listen`; None without a directory `out`, or when the
    address cannot be bound, which the bot runs on without."""
    if not serves(config):
        return None
    listen = config.pages.listen
    host, _, port = listen.rpartition(":")
    key = partial(links.signing_key, config.pages, config.aws.region, store.signing_key)
    site = Site(open_store(config.out), key)
    try:
        server = PagesServer(host.strip("[]"), int(port), site)
    except OSError as err:
        taken = err.errno == errno.EADDRINUSE
        why = "the address is in use" if taken else type(err).__name__
        LOG.warning(
            "pages not served: cannot listen on %s (%s); set [pages] listen",
            listen,
            why,
        )
        return None
    server.thread.start()
    LOG.debug("pages served on %s", listen)
    return server
