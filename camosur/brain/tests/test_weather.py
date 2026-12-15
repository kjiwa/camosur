# ruff: noqa: F401, F811
import json
from urllib.parse import urlsplit

from camosur.brain import fetch
from camosur.brain import outbox as brain_outbox
from camosur.brain.lookup import LOOKUP_COOLDOWN_SECONDS as WEATHER_COOLDOWN_SECONDS
from camosur.brain.lookup import MAX_QUEUED_LOOKUPS as MAX_QUEUED_WEATHER
from camosur.brain.tests.test_handler import (
    ALICE,
    BOB,
    PK,
    app,
    bedrock,
    clock,
    deliver,
    feed,
    here,
    outbox,
)
from camosur.brain.turn.session import open_session
from camosur.brain.weather import WEATHER
from camosur.brain.weather.client import (
    FORECAST_TTL_SECONDS,
    GEOCODE_MISS_TTL_SECONDS,
    GEOCODE_TTL_SECONDS,
    MAX_QUERY_CHARS,
    Conditions,
    Location,
    WeatherFact,
    c_to_f,
    compass_direction,
    fact_block,
    fallback_line,
    kmh_to_mph,
    lookup,
    parse_weather,
    wmo_text,
)
from camosur.shared.events import NOTICE, SAY
from camosur.shared.keys import priv_pk

GEO_OK = {
    "results": [
        {
            "name": "Seattle",
            "admin1": "Washington",
            "country": "United States",
            "country_code": "US",
            "latitude": 47.6062,
            "longitude": -122.3321,
            "timezone": "America/Los_Angeles",
        }
    ]
}

FORECAST_OK = {
    "current": {
        "temperature_2m": 12.4,
        "apparent_temperature": 10.8,
        "relative_humidity_2m": 82,
        "weather_code": 61,
        "wind_speed_10m": 14.5,
        "wind_direction_10m": 225,
    }
}


def _json_response(url: str, data: dict, status: int = 200) -> fetch.Response:
    return fetch.Response(
        url=url,
        status=status,
        content_type="application/json",
        body=json.dumps(data).encode("utf-8"),
    )


def _caches() -> dict[str, dict]:
    return {"geocode_cache": {}, "forecast_cache": {}}


def test_parse_weather_strips_control_chars_and_caps_length():
    assert parse_weather("!weather Seattle") == "Seattle"
    assert parse_weather("  !WEATHER   Portland,   OR\r\n\x00 ") == "Portland, OR"
    assert parse_weather("!weather") == ""
    long_query = "a" * (MAX_QUERY_CHARS + 25)
    assert len(parse_weather(f"!weather {long_query}")) == MAX_QUERY_CHARS


def test_unit_helpers_and_wmo_codes():
    assert wmo_text(0) == "clear sky"
    assert wmo_text(95) == "thunderstorm"
    assert wmo_text(999) == "weather code 999"
    assert compass_direction(0) == "N"
    assert compass_direction(225) == "SW"
    assert compass_direction(None) == ""
    assert round(c_to_f(0.0), 1) == 32.0
    assert round(kmh_to_mph(10.0), 1) == 6.2


def test_lookup_success_and_two_tier_caching():
    caches = _caches()
    calls = []
    now = [1000.0]

    def fake_fetch(url, **kwargs):
        calls.append(url)
        if urlsplit(url).hostname == "geocoding-api.open-meteo.com":
            return _json_response(url, GEO_OK)
        return _json_response(url, FORECAST_OK)

    fact = lookup("Seattle", **caches, fetch_fn=fake_fetch, clock=lambda: now[0])
    assert fact.status == "ok"
    assert fact.location is not None
    assert fact.location.label == "Seattle, Washington, US"
    assert fact.conditions is not None
    assert fact.conditions.condition == "slight rain"
    assert fact.conditions.wind_dir == "SW"
    assert len(calls) == 2

    # Within forecast TTL (15m): both caches hit.
    now[0] += 300.0
    lookup("seattle", **caches, fetch_fn=fake_fetch, clock=lambda: now[0])
    assert len(calls) == 2

    # Past forecast TTL, within geocode TTL (7d): only forecast re-fetches.
    now[0] += FORECAST_TTL_SECONDS + 1.0
    lookup("Seattle", **caches, fetch_fn=fake_fetch, clock=lambda: now[0])
    assert len(calls) == 3
    assert urlsplit(calls[-1]).hostname == "api.open-meteo.com"

    # Past geocode TTL: both re-fetch.
    now[0] += GEOCODE_TTL_SECONDS + 1.0
    lookup("Seattle", **caches, fetch_fn=fake_fetch, clock=lambda: now[0])
    assert len(calls) == 5


def test_lookup_not_found_and_negative_cache():
    caches = _caches()
    calls = []
    now = [100.0]

    def fake_fetch(url, **kwargs):
        calls.append(url)
        return _json_response(url, {})

    fact = lookup("Nowhereville", **caches, fetch_fn=fake_fetch, clock=lambda: now[0])
    assert fact.status == "not_found"
    assert len(calls) == 1

    now[0] += 60.0
    assert (
        lookup(
            "nowhereville", **caches, fetch_fn=fake_fetch, clock=lambda: now[0]
        ).status
        == "not_found"
    )
    assert len(calls) == 1

    now[0] += GEOCODE_MISS_TTL_SECONDS + 1.0
    lookup("Nowhereville", **caches, fetch_fn=fake_fetch, clock=lambda: now[0])
    assert len(calls) == 2


def test_lookup_handles_fetch_and_json_errors():
    def boom(url, **kwargs):
        raise fetch.FetchError("timed out")

    assert lookup("Seattle", **_caches(), fetch_fn=boom).status == "unavailable"

    def bad_status(url, **kwargs):
        return _json_response(url, {}, status=503)

    assert lookup("Seattle", **_caches(), fetch_fn=bad_status).status == "unavailable"

    def bad_json(url, **kwargs):
        return fetch.Response(
            url=url, status=200, content_type="application/json", body=b"{bad"
        )

    assert lookup("Seattle", **_caches(), fetch_fn=bad_json).status == "unavailable"


def test_a_failed_lookup_logs_neither_the_query_nor_the_exception_text(caplog):
    def boom(url, **kwargs):
        raise fetch.FetchError("secret-detail")

    lookup("Graceville", **_caches(), fetch_fn=boom)

    (logged,) = [r for r in caplog.records if "weather_lookup" in r.getMessage()]
    assert logged.getMessage() == "weather_lookup_failed error=FetchError"
    assert "Graceville" not in caplog.text and "secret-detail" not in caplog.text


def test_lookup_uses_proxy_when_configured():
    seen_requests = []

    def proxy(req):
        seen_requests.append(req)
        if req["action"] == "geocode":
            return GEO_OK
        return FORECAST_OK

    fact = lookup("Seattle", **_caches(), proxy=proxy)
    assert fact.status == "ok"
    assert seen_requests[0] == {"action": "geocode", "query": "Seattle"}
    assert seen_requests[1]["action"] == "forecast"


def test_fact_block_and_ascii_fallback():
    loc = Location("Z\u00fcrich", "Z\u00fcrich", "Switzerland", "CH", 47.37, 8.54)
    cond = Conditions(10.0, 8.5, 70, 3, "overcast", 12.0, "NW")
    fact = WeatherFact("ok", "Zurich", location=loc, conditions=cond)
    block = fact_block(fact, "alice\n", "#irc")
    assert block.startswith("<weather_data>\n")
    assert block.endswith("\n</weather_data>")
    assert "requester: alice" in block
    assert "temp_c: 10.0" in block

    line = fallback_line(fact)
    assert line.kind == SAY
    assert line.text.isascii()
    assert "Zurich" in line.text
    assert "10C/50F" in line.text


def test_weather_activity_delivers_llm_reply_with_untrusted_block(
    app, here, feed, bedrock, db
):
    app.weather_proxy = lambda req: (
        GEO_OK if req["action"] == "geocode" else FORECAST_OK
    )
    bedrock.text = "Seattle is 12C (54F) with slight rain and a SW breeze."
    bedrock.guard_text = "KEEP"

    deliver(app, feed.line(PK, ALICE, "!weather Seattle"))

    assert len(bedrock.calls) == 1  # banter call; guard returns KEEP
    banter = bedrock.calls[0]
    system_text = banter["system"][0]["text"]
    user_text = banter["messages"][0]["content"][0]["text"]
    assert "location: Seattle, Washington, US" not in system_text
    assert "<weather_data>" in user_text
    assert "location: Seattle, Washington, US" in user_text
    sent = outbox(db)
    assert len(sent) == 1
    assert sent[0]["kind"] == SAY
    assert "12C (54F)" in sent[0]["text"]


def test_weather_activity_falls_back_when_budget_exhausted_or_guard_drops(
    app, here, feed, bedrock, db, clock
):
    app.weather_proxy = lambda req: (
        GEO_OK if req["action"] == "geocode" else FORECAST_OK
    )
    bedrock.text = "Dropped text."
    bedrock.guard_text = "DROP: test"

    deliver(app, feed.line(PK, ALICE, "!weather Seattle"))
    sent = outbox(db)
    assert len(sent) == 1
    assert "Seattle, Washington, US: slight rain, 12C/54F" in sent[0]["text"]

    bedrock.calls.clear()
    app.store.update_budget_state({"hard_until": "2026-11-21"})
    clock.now += WEATHER_COOLDOWN_SECONDS + 1
    deliver(app, feed.line(PK, BOB, "!weather Seattle"))

    assert bedrock.calls == []
    assert len(outbox(db)) == 2


def test_weather_ignores_dm_and_rate_limits_help_and_cooldown(
    app, here, feed, bedrock, db, clock
):
    dm_pk = priv_pk("efnet", "alice")
    session = open_session(app, dm_pk, 300, 50)
    assert WEATHER.claim(session, []) == []

    # !weather and !weather help send NOTICE, rate-limited within cooldown.
    deliver(app, feed.line(PK, ALICE, "!weather"))
    deliver(app, feed.line(PK, ALICE, "!weather help"))
    notices = [item for item in outbox(db) if item["kind"] == NOTICE]
    assert len(notices) == 1
    assert "!weather <location>" in notices[0]["text"]

    # Cooldown paces subsequent !weather lookups and MAX_QUEUED_WEATHER caps the queue.
    app.weather_proxy = lambda req: (
        GEO_OK if req["action"] == "geocode" else FORECAST_OK
    )
    for i in range(MAX_QUEUED_WEATHER + 2):
        deliver(app, feed.line(PK, ALICE if i % 2 == 0 else BOB, "!weather Seattle"))
    say_items = [item for item in outbox(db) if item["kind"] == SAY]
    assert len(say_items) == MAX_QUEUED_WEATHER
    assert brain_outbox.outbox_epoch(say_items[1]["sk"]) >= (
        brain_outbox.outbox_epoch(say_items[0]["sk"]) + WEATHER_COOLDOWN_SECONDS - 5
    )
