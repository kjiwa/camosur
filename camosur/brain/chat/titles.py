"""Extracting HTTPS URLs from chat lines and looking up page or oEmbed titles."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable
from html.parser import HTMLParser
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from camosur.brain import fetch
from camosur.brain.lines import HUMAN_KINDS

MAX_URLS_PER_TURN = 3
HTML_MAX_BYTES = 128 * 1024
OEMBED_MAX_BYTES = 64 * 1024
MAX_TITLE_CHARS = 120
MAX_SITE_CHARS = 40
CACHE_MAX_ENTRIES = 256
CACHE_TTL_SECONDS = 3600.0
NEGATIVE_TTL_SECONDS = 300.0

_URL_RE = re.compile(r"https://[^\s<>\"'{}|\\^`]+", re.IGNORECASE)
_TRAILING_PUNCT = ".,;:!?\"']"

_OEMBED_PROVIDERS: tuple[tuple[frozenset[str], str], ...] = (
    (
        frozenset(
            {
                "youtube.com",
                "www.youtube.com",
                "m.youtube.com",
                "music.youtube.com",
                "youtu.be",
            }
        ),
        "https://www.youtube.com/oembed?url={url}&format=json",
    ),
    (
        frozenset({"vimeo.com", "www.vimeo.com"}),
        "https://vimeo.com/api/oembed.json?url={url}",
    ),
    (
        frozenset({"soundcloud.com", "www.soundcloud.com", "m.soundcloud.com"}),
        "https://soundcloud.com/oembed?url={url}&format=json",
    ),
    (
        frozenset({"reddit.com", "www.reddit.com", "old.reddit.com"}),
        "https://www.reddit.com/oembed?url={url}",
    ),
    (
        frozenset({"open.spotify.com"}),
        "https://open.spotify.com/oembed?url={url}",
    ),
    (
        frozenset({"flickr.com", "www.flickr.com", "flic.kr"}),
        "https://www.flickr.com/services/oembed/?url={url}&format=json",
    ),
    (
        frozenset({"tiktok.com", "www.tiktok.com"}),
        "https://www.tiktok.com/oembed?url={url}",
    ),
)


class LinkTitle(NamedTuple):
    url: str
    title: str
    site: str

    def formatted(self) -> str:
        return f"[link: {self.title} — {self.site}]"


def _trim_url(raw: str) -> str:
    url = raw
    while url:
        if url[-1] == ")" and url.count(")") > url.count("("):
            url = url[:-1]
            continue
        if url[-1] in _TRAILING_PUNCT:
            url = url[:-1]
            continue
        break
    return url


def extract_urls(text: str) -> list[str]:
    """Extracts unique `https://` URLs from `text` in order of appearance."""
    urls: list[str] = []
    seen: set[str] = set()
    for match in _URL_RE.finditer(text):
        url = _trim_url(match.group(0))
        if not url or url in seen:
            continue
        parts = urlsplit(url)
        if parts.scheme.lower() != "https" or not parts.hostname:
            continue
        seen.add(url)
        urls.append(url)
    return urls


def _clean(text: str, limit: int) -> str:
    stripped = "".join(
        " " if ord(c) < 32 or c == "\x7f" or c in "<>" else c for c in text
    )
    collapsed = " ".join(stripped.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 3].rstrip() + "..."


def _site_from_url(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return _clean(host, MAX_SITE_CHARS)


def _oembed_url(url: str) -> str | None:
    host = (urlsplit(url).hostname or "").lower()
    for hosts, template in _OEMBED_PROVIDERS:
        if host in hosts:
            return template.format(url=quote(url, safe=""))
    return None


class _HeadParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.og_title = ""
        self.twitter_title = ""
        self.site_name = ""
        self.title = ""
        self._in_title = False
        self._title_parts: list[str] = []
        self.done = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.done:
            return
        lower = tag.lower()
        if lower == "title":
            self._in_title = True
            return
        if lower != "meta":
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        key = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
        content = attr_map.get("content", "").strip()
        if not content:
            return
        if key == "og:title" and not self.og_title:
            self.og_title = content
        elif key == "twitter:title" and not self.twitter_title:
            self.twitter_title = content
        elif key == "og:site_name" and not self.site_name:
            self.site_name = content

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "title" and self._in_title:
            self._in_title = False
            if not self.title:
                self.title = "".join(self._title_parts)
        elif lower == "head":
            self.done = True

    def handle_data(self, data: str) -> None:
        if self._in_title and not self.done:
            self._title_parts.append(data)


def _get(
    url: str,
    fetcher: Callable[..., fetch.Response],
    accept: str,
    policy: fetch.BodyPolicy,
) -> fetch.Response | None:
    """The response to a 200; None for a fetch error or any other status."""
    try:
        resp = fetcher(url, accept=accept, policy=policy)
    except fetch.FetchError:
        return None
    return resp if resp.status == 200 else None


def _oembed_data(endpoint: str, fetcher: Callable[..., fetch.Response]) -> dict | None:
    resp = _get(
        endpoint,
        fetcher,
        "application/json",
        fetch.BodyPolicy(
            max_bytes=OEMBED_MAX_BYTES,
            allowed_content_types=("application/json", "text/javascript"),
        ),
    )
    if resp is None:
        return None
    try:
        data = json.loads(resp.body.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _fetch_oembed(url: str, fetcher: Callable[..., fetch.Response]) -> LinkTitle | None:
    endpoint = _oembed_url(url)
    if endpoint is None:
        return None
    data = _oembed_data(endpoint, fetcher)
    if data is None:
        return None
    raw_title = data.get("title")
    title = _clean(raw_title, MAX_TITLE_CHARS) if isinstance(raw_title, str) else ""
    if not title:
        return None
    raw_site = data.get("provider_name")
    site = (
        _clean(raw_site, MAX_SITE_CHARS)
        if isinstance(raw_site, str) and raw_site.strip()
        else _site_from_url(url)
    )
    return LinkTitle(url=url, title=title, site=site or _site_from_url(url))


def _fetch_html(url: str, fetcher: Callable[..., fetch.Response]) -> LinkTitle | None:
    resp = _get(
        url,
        fetcher,
        "text/html, application/xhtml+xml;q=0.9",
        fetch.BodyPolicy(
            max_bytes=HTML_MAX_BYTES,
            allow_truncate=True,
            allowed_content_types=("text/html", "application/xhtml+xml"),
        ),
    )
    if resp is None:
        return None
    parser = _HeadParser()
    parser.feed(resp.body.decode("utf-8", errors="replace"))
    parser.close()
    raw_title = parser.og_title or parser.twitter_title or parser.title
    title = _clean(raw_title, MAX_TITLE_CHARS)
    if not title:
        return None
    site = _clean(parser.site_name, MAX_SITE_CHARS) or _site_from_url(resp.url)
    return LinkTitle(url=url, title=title, site=site)


def _prune_cache(
    cache: dict[str, tuple[float, LinkTitle | None]], current: float
) -> None:
    expired = [k for k, (exp, _) in cache.items() if exp <= current]
    for k in expired:
        cache.pop(k, None)
    while len(cache) >= CACHE_MAX_ENTRIES:
        oldest = next(iter(cache))
        cache.pop(oldest, None)


def lookup(
    url: str,
    *,
    cache: dict[str, tuple[float, LinkTitle | None]],
    fetcher: Callable[..., fetch.Response] = fetch.fetch,
    now: Callable[[], float] = time.monotonic,
) -> LinkTitle | None:
    """Looks up the title for `url` (oEmbed first, then HTML), using a bounded TTL cache."""
    current = now()
    cached = cache.get(url)
    if cached is not None:
        expires, value = cached
        if current < expires:
            return value
        cache.pop(url, None)

    result = _fetch_oembed(url, fetcher) or _fetch_html(url, fetcher)
    ttl = CACHE_TTL_SECONDS if result is not None else NEGATIVE_TTL_SECONDS
    _prune_cache(cache, current)
    cache[url] = (current + ttl, result)
    return result


def for_events(
    events: Iterable[dict],
    *,
    cache: dict[str, tuple[float, LinkTitle | None]],
    fetcher: Callable[..., fetch.Response] = fetch.fetch,
    now: Callable[[], float] = time.monotonic,
) -> list[LinkTitle]:
    """Resolves up to `MAX_URLS_PER_TURN` unique `https://` URLs from `events`."""
    urls: list[str] = []
    seen: set[str] = set()
    for event in events:
        if event.get("kind") not in HUMAN_KINDS:
            continue
        for url in extract_urls(event.get("text", "")):
            if url in seen:
                continue
            seen.add(url)
            urls.append(url)
            if len(urls) >= MAX_URLS_PER_TURN:
                break
        if len(urls) >= MAX_URLS_PER_TURN:
            break

    resolved: list[LinkTitle] = []
    for url in urls:
        item = lookup(url, cache=cache, fetcher=fetcher, now=now)
        if item is not None:
            resolved.append(item)
    return resolved
