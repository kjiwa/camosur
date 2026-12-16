"""Tests for camosur.brain.chat.titles: URL extraction, oEmbed, HTML title parsing, and cache."""

from __future__ import annotations

import json

from camosur.brain import fetch
from camosur.brain.chat import titles


def test_extract_urls_trims_punctuation_and_preserves_balanced_parens():
    text = (
        "check https://youtu.be/dQw4w9WgXcQ, "
        "https://en.wikipedia.org/wiki/Python_(programming_language) and "
        "(https://example.com/a(b)). Also http://insecure.example/skip "
        "and https://youtu.be/dQw4w9WgXcQ"
    )
    assert titles.extract_urls(text) == [
        "https://youtu.be/dQw4w9WgXcQ",
        "https://en.wikipedia.org/wiki/Python_(programming_language)",
        "https://example.com/a(b)",
    ]


def test_lookup_youtube_uses_oembed_and_caches():
    calls: list[str] = []

    def fake_fetch(url, **kwargs):
        calls.append(url)
        return fetch.Response(
            url=url,
            status=200,
            content_type="application/json",
            body=json.dumps(
                {"title": "Never Gonna Give You Up", "provider_name": "YouTube"}
            ).encode(),
        )

    t = 100.0
    cache = {}
    first = titles.lookup(
        "https://youtu.be/dQw4w9WgXcQ", cache=cache, fetcher=fake_fetch, now=lambda: t
    )
    second = titles.lookup(
        "https://youtu.be/dQw4w9WgXcQ",
        cache=cache,
        fetcher=fake_fetch,
        now=lambda: t + 10,
    )
    assert first == titles.LinkTitle(
        "https://youtu.be/dQw4w9WgXcQ", "Never Gonna Give You Up", "YouTube"
    )
    assert first.formatted() == "[link: Never Gonna Give You Up — YouTube]"
    assert second == first
    assert len(calls) == 1


def test_lookup_falls_back_to_html_when_oembed_fails():
    calls: list[str] = []

    def fake_fetch(url, **kwargs):
        calls.append(url)
        if "oembed" in url:
            raise fetch.FetchError("oembed unavailable")
        html = (
            "<html><head>"
            '<meta property="og:title" content="Cool Video &amp; More">'
            '<meta property="og:site_name" content="YouTube">'
            "<title>Fallback Title</title>"
            "</head><body>ignored</body></html>"
        )
        return fetch.Response(
            url=url,
            status=200,
            content_type="text/html",
            body=html.encode(),
        )

    res = titles.lookup(
        "https://www.youtube.com/watch?v=abc", cache={}, fetcher=fake_fetch
    )
    assert res == titles.LinkTitle(
        "https://www.youtube.com/watch?v=abc", "Cool Video & More", "YouTube"
    )
    assert len(calls) == 2


def test_lookup_html_uses_title_tag_and_sanitizes_control_and_angle_chars():
    def fake_fetch(url, **kwargs):
        html = (
            "<html><head><title>  Hello\n\tWorld </title></head>"
            "<body><title>Body Title</title></body></html>"
        )
        return fetch.Response(
            url="https://www.example.org/post",
            status=200,
            content_type="text/html",
            body=html.encode(),
        )

    res = titles.lookup("https://www.example.org/post", cache={}, fetcher=fake_fetch)
    assert res == titles.LinkTitle(
        "https://www.example.org/post", "Hello World", "example.org"
    )


def test_lookup_sanitizes_injection_characters_and_negative_caches():
    calls = 0

    def failing_fetch(url, **kwargs):
        nonlocal calls
        calls += 1
        raise fetch.FetchError("IPv4-only host unreachable")

    t = 50.0
    cache = {}
    assert (
        titles.lookup(
            "https://ipv4.example/",
            cache=cache,
            fetcher=failing_fetch,
            now=lambda: t,
        )
        is None
    )
    assert (
        titles.lookup(
            "https://ipv4.example/",
            cache=cache,
            fetcher=failing_fetch,
            now=lambda: t + 60.0,
        )
        is None
    )
    assert calls == 1

    # After NEGATIVE_TTL_SECONDS, it retries
    assert (
        titles.lookup(
            "https://ipv4.example/",
            cache=cache,
            fetcher=failing_fetch,
            now=lambda: t + titles.NEGATIVE_TTL_SECONDS + 1.0,
        )
        is None
    )
    assert calls == 2


def test_for_events_caps_urls_per_turn_and_skips_failures():
    events = [
        {
            "kind": "say",
            "text": "see https://a.example/1 https://b.example/2 https://c.example/3 https://d.example/4",
        },
        {"kind": "join", "text": "https://ignored.example/join"},
    ]

    seen: list[str] = []

    def fake_fetch(url, **kwargs):
        seen.append(url)
        if "b.example" in url:
            raise fetch.FetchError("timeout")
        return fetch.Response(
            url=url,
            status=200,
            content_type="text/html",
            body=f"<html><head><title>Title for {url}</title></head></html>".encode(),
        )

    out = titles.for_events(events, cache={}, fetcher=fake_fetch)
    assert len(seen) == titles.MAX_URLS_PER_TURN
    assert [t.url for t in out] == ["https://a.example/1", "https://c.example/3"]


def test_reply_converse_respects_link_titles_toggle(monkeypatch, store, persona):
    from dataclasses import replace
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from camosur.brain import app as app_mod
    from camosur.brain.chat import reply
    from camosur.brain.config import Config
    from camosur.brain.tests.test_config import RAW
    from camosur.brain.turn.session import Session

    called = []

    def fake_for_events(events, **kwargs):
        called.append(events)
        return [titles.LinkTitle("https://youtu.be/1", "Demo", "YouTube")]

    monkeypatch.setattr(titles, "for_events", fake_for_events)
    captured = {}

    def fake_converse(session, output, system, messages, scene, tools):
        captured["messages"] = messages
        return []

    monkeypatch.setattr(reply.shared, "converse", fake_converse)

    cfg_on = Config.from_dict(RAW)
    app_on = app_mod.App(cfg_on, persona, store, app_mod.random.Random())
    focus = [
        {
            "kind": "say",
            "source": "alice!a@h",
            "text": "check https://youtu.be/1",
            "sk": "EV#2026-11-20T12:00:00+00:00#1",
        }
    ]
    sess_on = Session(
        app=app_on,
        pk="CHAN#efnet##chan",
        now=1_800_000_000.0,
        local=datetime(2026, 11, 20, 12, 0, tzinfo=ZoneInfo("UTC")),
        runtime={},
        auth={},
        pk_state={},
        masks={},
        seens={},
        recent=focus,
    )
    reply.converse(sess_on, focus, directed=True)
    assert len(called) == 1
    assert "<link_titles>" in captured["messages"][0]["content"]
    assert "[link: Demo — YouTube]" in captured["messages"][0]["content"]

    called.clear()
    cfg_off = replace(cfg_on, link_titles=False)
    sess_off = replace(sess_on, app=replace(app_on, config=cfg_off))
    reply.converse(sess_off, focus, directed=True)
    assert called == []
    assert "<link_titles>" not in captured["messages"][0]["content"]
