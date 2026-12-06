"""Open-Meteo geocoding/forecast client, two-tier TTL cache, and fallbacks."""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

from brain import LOG, fetch, outbox
from brain.limits import screen
from shared.events import SAY

WEATHER_PREFIX = re.compile(r"^!weather(?:\s+|$)", re.IGNORECASE)
MAX_QUERY_CHARS = 80
FETCH_TIMEOUT = 4.0
FETCH_MAX_BYTES = 64 * 1024
GEOCODE_TTL_SECONDS = 7 * 86400.0
GEOCODE_MISS_TTL_SECONDS = 300.0
FORECAST_TTL_SECONDS = 15 * 60.0
CACHE_MAX_ENTRIES = 512

GEOCODE_URL = (
    "https://geocoding-api.open-meteo.com/v1/search"
    "?name={query}&count=3&language=en&format=json"
)
FORECAST_URL = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude={lat:.4f}&longitude={lon:.4f}"
    "&current=temperature_2m,apparent_temperature,relative_humidity_2m,"
    "weather_code,wind_speed_10m,wind_direction_10m"
    "&temperature_unit=celsius&wind_speed_unit=kmh"
)

WMO_CODES: dict[int, str] = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "slight snow",
    73: "moderate snow",
    75: "heavy snow",
    77: "snow grains",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "slight snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}

COMPASS_POINTS: tuple[str, ...] = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


class WeatherError(Exception):
    """Raised when an Open-Meteo lookup returns invalid or unexpected data."""


def _clean_text(raw: object) -> str:
    """Strips control characters and collapses whitespace into single spaces."""
    return " ".join(
        "".join(ch for ch in str(raw) if ch >= " " and ch != "\x7f").split()
    )


def _to_ascii(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if ord(ch) < 128)


def parse_weather(text: str) -> str:
    """Extracts and caps the location query from a `!weather <location>` line."""
    body = WEATHER_PREFIX.sub("", text.lstrip(), count=1)
    return _clean_text(body)[:MAX_QUERY_CHARS].strip()


def wmo_text(code: int) -> str:
    """Maps a WMO weather interpretation code to a concise ASCII description."""
    return WMO_CODES.get(code, f"weather code {code}")


def compass_direction(degrees: float | None) -> str:
    """Converts wind bearing in degrees to an 8-point compass direction."""
    if degrees is None:
        return ""
    idx = int(((degrees % 360) + 22.5) // 45) % 8
    return COMPASS_POINTS[idx]


def c_to_f(celsius: float) -> float:
    return celsius * 9.0 / 5.0 + 32.0


def kmh_to_mph(kmh: float) -> float:
    return kmh * 0.621371


@dataclass(frozen=True)
class Location:
    name: str
    admin1: str
    country: str
    country_code: str
    latitude: float
    longitude: float
    timezone: str = ""

    @property
    def label(self) -> str:
        parts: list[str] = []
        for raw in (self.name, self.admin1, self.country_code or self.country):
            cleaned = _clean_text(raw)
            if cleaned and cleaned not in parts:
                parts.append(cleaned)
        return ", ".join(parts)


@dataclass(frozen=True)
class Conditions:
    temp_c: float
    feels_like_c: float
    humidity: int
    weather_code: int
    condition: str
    wind_kmh: float
    wind_dir: str


@dataclass(frozen=True)
class WeatherFact:
    status: str  # "ok" | "not_found" | "unavailable"
    query: str
    location: Location | None = None
    conditions: Conditions | None = None


_GEOCODE_CACHE: dict[str, tuple[float, Location | None]] = {}
_FORECAST_CACHE: dict[tuple[float, float], tuple[float, Conditions]] = {}


def clear_cache() -> None:
    """Clears the in-memory Open-Meteo geocode and forecast caches."""
    _GEOCODE_CACHE.clear()
    _FORECAST_CACHE.clear()


def _evict_if_full(cache: dict, max_entries: int = CACHE_MAX_ENTRIES) -> None:
    if len(cache) >= max_entries:
        oldest = next(iter(cache))
        cache.pop(oldest, None)


def _fetch_json(url: str, fetch_fn: Callable[..., fetch.Response]) -> dict:
    resp = fetch_fn(
        url,
        timeout=FETCH_TIMEOUT,
        policy=fetch.BodyPolicy(
            max_bytes=FETCH_MAX_BYTES,
            allowed_content_types=("application/json",),
        ),
    )
    if resp.status != 200:
        raise WeatherError(f"HTTP {resp.status} from {url}")
    data = json.loads(resp.body.decode("utf-8"))
    if not isinstance(data, dict):
        raise WeatherError("unexpected JSON root type")
    return data


def _geocode(
    query: str,
    *,
    proxy: Callable[[dict], dict] | None,
    fetch_fn: Callable[..., fetch.Response],
    clock: Callable[[], float],
) -> Location | None:
    key = query.casefold()
    now = clock()
    cached = _GEOCODE_CACHE.get(key)
    if cached is not None and cached[0] > now:
        return cached[1]
    if proxy is not None:
        data = proxy({"action": "geocode", "query": query})
    else:
        url = GEOCODE_URL.format(query=quote(query, safe=""))
        data = _fetch_json(url, fetch_fn)
    results = data.get("results") or []
    if not results:
        _evict_if_full(_GEOCODE_CACHE)
        _GEOCODE_CACHE[key] = (now + GEOCODE_MISS_TTL_SECONDS, None)
        return None
    top = results[0]
    loc = Location(
        name=_clean_text(top["name"]),
        admin1=_clean_text(top.get("admin1", "")),
        country=_clean_text(top.get("country", "")),
        country_code=_clean_text(top.get("country_code", "")),
        latitude=float(top["latitude"]),
        longitude=float(top["longitude"]),
        timezone=_clean_text(top.get("timezone", "")),
    )
    _evict_if_full(_GEOCODE_CACHE)
    _GEOCODE_CACHE[key] = (now + GEOCODE_TTL_SECONDS, loc)
    return loc


def _forecast(
    loc: Location,
    *,
    proxy: Callable[[dict], dict] | None,
    fetch_fn: Callable[..., fetch.Response],
    clock: Callable[[], float],
) -> Conditions:
    key = (round(loc.latitude, 2), round(loc.longitude, 2))
    now = clock()
    cached = _FORECAST_CACHE.get(key)
    if cached is not None and cached[0] > now:
        return cached[1]
    if proxy is not None:
        data = proxy(
            {
                "action": "forecast",
                "latitude": loc.latitude,
                "longitude": loc.longitude,
            }
        )
    else:
        url = FORECAST_URL.format(lat=loc.latitude, lon=loc.longitude)
        data = _fetch_json(url, fetch_fn)
    current = data["current"]
    code = int(current["weather_code"])
    cond = Conditions(
        temp_c=float(current["temperature_2m"]),
        feels_like_c=float(current["apparent_temperature"]),
        humidity=int(round(float(current["relative_humidity_2m"]))),
        weather_code=code,
        condition=wmo_text(code),
        wind_kmh=float(current["wind_speed_10m"]),
        wind_dir=compass_direction(
            float(current["wind_direction_10m"])
            if current.get("wind_direction_10m") is not None
            else None
        ),
    )
    _evict_if_full(_FORECAST_CACHE)
    _FORECAST_CACHE[key] = (now + FORECAST_TTL_SECONDS, cond)
    return cond


def lookup(
    query: str,
    *,
    proxy: Callable[[dict], dict] | None = None,
    fetch_fn: Callable[..., fetch.Response] = fetch.fetch,
    clock: Callable[[], float] = time.monotonic,
) -> WeatherFact:
    """Resolves `query` via Open-Meteo geocoding and current forecast."""
    try:
        loc = _geocode(query, proxy=proxy, fetch_fn=fetch_fn, clock=clock)
        if loc is None:
            return WeatherFact("not_found", query)
        cond = _forecast(loc, proxy=proxy, fetch_fn=fetch_fn, clock=clock)
        return WeatherFact("ok", query, location=loc, conditions=cond)
    except (
        fetch.FetchError,
        WeatherError,
        ValueError,
        KeyError,
        TypeError,
        OSError,
        RuntimeError,
    ) as err:
        LOG.warning("weather_lookup_failed query=%r error=%s", query, err)
        return WeatherFact("unavailable", query)


def fact_block(fact: WeatherFact, sender_nick: str, channel: str) -> str:
    """Formats `fact` inside a `<weather_data>` untrusted-data block for the user prompt."""
    lines = [
        f"channel: {_clean_text(channel)}",
        f"requester: {_clean_text(sender_nick)}",
        f"query: {_clean_text(fact.query)}",
        f"status: {fact.status}",
    ]
    if (
        fact.status == "ok"
        and fact.location is not None
        and fact.conditions is not None
    ):
        c = fact.conditions
        lines.extend(
            [
                f"location: {fact.location.label}",
                f"temp_c: {c.temp_c:.1f}",
                f"temp_f: {c_to_f(c.temp_c):.1f}",
                f"feels_like_c: {c.feels_like_c:.1f}",
                f"feels_like_f: {c_to_f(c.feels_like_c):.1f}",
                f"condition: {c.condition}",
                f"humidity_pct: {c.humidity}",
                f"wind_kmh: {c.wind_kmh:.1f}",
                f"wind_mph: {kmh_to_mph(c.wind_kmh):.1f}",
                f"wind_dir: {c.wind_dir or 'calm'}",
            ]
        )
    return "<weather_data>\n" + "\n".join(lines) + "\n</weather_data>"


def _format_ok(label: str, c: Conditions) -> str:
    temp = f"{round(c.temp_c)}C/{round(c_to_f(c.temp_c))}F"
    feels = f"{round(c.feels_like_c)}C/{round(c_to_f(c.feels_like_c))}F"
    wind_dir = f" {c.wind_dir}" if c.wind_dir else ""
    wind = f"{round(c.wind_kmh)} km/h ({round(kmh_to_mph(c.wind_kmh))} mph){wind_dir}"
    return (
        f"{label}: {c.condition}, {temp} (feels like {feels}), "
        f"humidity {c.humidity}%, wind {wind}."
    )


def fallback_line(fact: WeatherFact) -> outbox.Line:
    """Deterministic, ASCII-only, screened fallback reply for `fact`."""
    if fact.status == "not_found":
        for q in (fact.query, _to_ascii(fact.query)):
            candidate = f"Couldn't find weather for {q}." if q else ""
            if candidate and candidate.isascii() and screen(candidate):
                return outbox.Line(SAY, candidate)
        return outbox.Line(SAY, "Couldn't find weather for that location.")
    if fact.status == "unavailable" or fact.location is None or fact.conditions is None:
        return outbox.Line(SAY, "Weather service is unavailable right now.")
    for label in (fact.location.label, _to_ascii(fact.location.label)):
        if label:
            candidate = _format_ok(label, fact.conditions)
            if candidate.isascii() and screen(candidate):
                return outbox.Line(SAY, candidate)
    return outbox.Line(SAY, _format_ok("Weather", fact.conditions))
