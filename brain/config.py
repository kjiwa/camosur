"""Typed readers for brain.json (rendered by Terraform) and persona.toml."""

import json
import re
import tomllib
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from brain import pricing
from brain.calendar import parse_calendars
from shared.keys import check_network
from shared.version import package_version

CHATTINESS_NAMES = ("silent", "shy", "quiet", "normal", "chatty", "lively")
DEFAULT_CHATTINESS = 3
MAX_CHATTINESS = len(CHATTINESS_NAMES) - 1
_CHATTINESS_BY_NAME = {name: i for i, name in enumerate(CHATTINESS_NAMES)}


def parse_chattiness(raw: int | str) -> int:
    """Parses a chattiness level from `0-5` or a level name (`silent`..`lively`)."""
    if isinstance(raw, bool):
        raise ValueError(f"bad chattiness {raw!r}")
    if isinstance(raw, int):
        if 0 <= raw <= MAX_CHATTINESS:
            return raw
        raise ValueError(f"bad chattiness {raw!r}")
    if isinstance(raw, str):
        cleaned = raw.strip().lower()
        if cleaned.isascii() and cleaned.isdigit():
            n = int(cleaned)
            if 0 <= n <= MAX_CHATTINESS:
                return n
        if cleaned in _CHATTINESS_BY_NAME:
            return _CHATTINESS_BY_NAME[cleaned]
    raise ValueError(f"bad chattiness {raw!r}")


REQUIRED_ROUTES = ("banter", "guard", "reflection")
DEFAULT_IGNORE_PREFIXES: tuple[str, ...] = ("!", ".")
DEFAULT_LINK_TITLES = True
SLAP_KEYS = frozenset({"trout_chance", "cooldown_seconds"})
REFLECTION_KEYS = frozenset({"enabled", "at", "lookback_hours", "max_events"})
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
NICK_RE = re.compile(r"[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}-]{0,31}")
PERSONA_KEYS = frozenset(
    {
        "name",
        "voice",
        "background",
        "interests",
        "typing",
        "samples",
        "never",
        "lines",
        "activities",
    }
)
LINES_KEYS = frozenset({"signoff", "camp"})


@dataclass(frozen=True)
class Owner:
    handle: str
    masks: tuple[str, ...]
    accounts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Route:
    model_id: str
    speaks: bool
    max_output_tokens: int
    input_usd_per_mtok: float
    output_usd_per_mtok: float
    max_context_tokens: int | None = None


def _load_route(name: str, raw: dict) -> Route:
    max_context = raw.get("max_context_tokens")
    if max_context is not None and (
        not isinstance(max_context, int)
        or isinstance(max_context, bool)
        or max_context <= 0
    ):
        raise ValueError(f"route {name} max_context_tokens must be a positive integer")
    in_price = raw.get("input_usd_per_mtok")
    out_price = raw.get("output_usd_per_mtok")
    if in_price is None or out_price is None:
        resolved = pricing.prices_for(raw["model_id"])
        if resolved is None:
            raise ValueError(
                f"route {name} missing prices and {raw['model_id']} is not in genai-prices"
            )
        if in_price is None:
            in_price = resolved[0]
        if out_price is None:
            out_price = resolved[1]
    return Route(
        model_id=raw["model_id"],
        speaks=raw["speaks"],
        max_output_tokens=raw["max_output_tokens"],
        input_usd_per_mtok=in_price,
        output_usd_per_mtok=out_price,
        max_context_tokens=max_context,
    )


@dataclass(frozen=True)
class Budget:
    usd_per_day: float
    usd_per_month: float
    soft_ratio: float
    lines_per_hour: int


@dataclass(frozen=True)
class CatchUp:
    age_half_life_hours: float = 12.0
    lines_half_life: float = 14.0


@dataclass(frozen=True)
class Slap:
    trout_chance: float = 0.15
    cooldown_seconds: int = 15


def _load_slap(raw: dict) -> Slap:
    slap = raw.get("slap")
    if slap is None:
        return Slap()
    if not isinstance(slap, dict):
        raise ValueError("slap must be an object")
    unknown = sorted(set(slap) - SLAP_KEYS)
    if unknown:
        raise ValueError(f"slap has unknown keys: {', '.join(unknown)}")
    trout = slap.get("trout_chance", Slap.trout_chance)
    if (
        isinstance(trout, bool)
        or not isinstance(trout, int | float)
        or not 0.0 <= float(trout) <= 1.0
    ):
        raise ValueError("slap.trout_chance must be a number between 0.0 and 1.0")
    cooldown = slap.get("cooldown_seconds", Slap.cooldown_seconds)
    if isinstance(cooldown, bool) or not isinstance(cooldown, int) or cooldown < 0:
        raise ValueError("slap.cooldown_seconds must be a non-negative integer")
    return Slap(trout_chance=float(trout), cooldown_seconds=cooldown)


@dataclass(frozen=True)
class Reflection:
    enabled: bool = True
    at: str = "04:30"
    lookback_hours: float = 26.0
    max_events: int = 1500

    @property
    def at_time(self) -> time:
        hour, _, minute = self.at.partition(":")
        return time(int(hour), int(minute))


def _load_reflection(raw: dict) -> Reflection:
    section = raw.get("reflection")
    if section is None:
        return Reflection()
    if not isinstance(section, dict):
        raise ValueError("reflection must be an object")
    unknown = sorted(set(section) - REFLECTION_KEYS)
    if unknown:
        raise ValueError(f"reflection has unknown keys: {', '.join(unknown)}")
    enabled = section.get("enabled", Reflection.enabled)
    if not isinstance(enabled, bool):
        raise ValueError("reflection.enabled must be a boolean")
    at = section.get("at", Reflection.at)
    if not isinstance(at, str) or not TIME_RE.fullmatch(at):
        raise ValueError("reflection.at must be HH:MM in 24-hour time")
    lookback = section.get("lookback_hours", Reflection.lookback_hours)
    if (
        isinstance(lookback, bool)
        or not isinstance(lookback, int | float)
        or float(lookback) <= 0
    ):
        raise ValueError("reflection.lookback_hours must be positive")
    max_events = section.get("max_events", Reflection.max_events)
    if (
        isinstance(max_events, bool)
        or not isinstance(max_events, int)
        or max_events <= 0
    ):
        raise ValueError("reflection.max_events must be a positive integer")
    return Reflection(
        enabled=enabled,
        at=at,
        lookback_hours=float(lookback),
        max_events=max_events,
    )


def _load_chattiness(raw: dict, label: str) -> int | None:
    if "default_chattiness" not in raw or raw["default_chattiness"] is None:
        return None
    try:
        return parse_chattiness(raw["default_chattiness"])
    except ValueError:
        names = ", ".join(CHATTINESS_NAMES)
        raise ValueError(
            f"{label} default_chattiness must be 0-{MAX_CHATTINESS} or {names}"
        ) from None


@dataclass(frozen=True)
class StatusPage:
    url: str
    parameter: str
    bucket: str = ""


MAP_STYLES = ("plain", "generated")


@dataclass(frozen=True)
class MapConfig:
    url: str
    style: str = "plain"
    directory: str = ""
    bucket: str = ""
    prefix: str = "map"
    endpoint_url: str = ""
    region: str = ""
    image_model: str = ""
    usd_per_image: float = 0.04

    @classmethod
    def from_dict(cls, raw: dict) -> "MapConfig":
        if not isinstance(raw, dict):
            raise ValueError("map config must be an object")
        url = str(raw.get("url", "")).strip()
        if not url:
            raise ValueError("map.url must be a non-empty string")
        style = str(raw.get("style", "plain")).strip()
        if style not in MAP_STYLES:
            raise ValueError(f"map.style must be one of {MAP_STYLES}, got {style!r}")
        directory = str(raw.get("directory", "")).strip()
        bucket = str(raw.get("bucket", "")).strip()
        if directory and bucket:
            raise ValueError("map.directory and map.bucket are mutually exclusive")
        prefix = str(raw.get("prefix", "map")).strip().strip("/")
        endpoint_url = str(raw.get("endpoint_url", "")).strip()
        region = str(raw.get("region", "")).strip()
        image_model = str(raw.get("image_model", "")).strip()
        if style == "generated" and not image_model:
            raise ValueError(
                "map.image_model is required when map.style is 'generated'"
            )
        usd_per_image = float(raw.get("usd_per_image", 0.04))
        if usd_per_image <= 0:
            raise ValueError("map.usd_per_image must be positive")
        return cls(
            url=url.rstrip("/"),
            style=style,
            directory=directory,
            bucket=bucket,
            prefix=prefix,
            endpoint_url=endpoint_url,
            region=region,
            image_model=image_model,
            usd_per_image=usd_per_image,
        )


def _load_ignore_prefixes(raw: dict, label: str) -> tuple[str, ...] | None:
    if "ignore_prefixes" not in raw or raw["ignore_prefixes"] is None:
        return None
    prefixes = raw["ignore_prefixes"]
    if not isinstance(prefixes, list):
        raise ValueError(f"{label} ignore_prefixes must be a list of strings")
    out: list[str] = []
    for i, item in enumerate(prefixes):
        if (
            not isinstance(item, str)
            or not item
            or item.isspace()
            or not item.isascii()
        ):
            raise ValueError(
                f"{label} ignore_prefixes[{i}] must be a non-empty ASCII string"
            )
        out.append(item)
    return tuple(dict.fromkeys(out))


def _load_bool(raw: dict, key: str, label: str) -> bool | None:
    if key not in raw or raw[key] is None:
        return None
    val = raw[key]
    if not isinstance(val, bool):
        raise ValueError(f"{label} {key} must be a boolean")
    return val


def _load_calendars(raw: dict, label: str) -> tuple[str, ...] | None:
    if "calendars" not in raw or raw["calendars"] is None:
        return None
    items = raw["calendars"]
    if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
        raise ValueError(f"{label} calendars must be a list of strings")
    try:
        return parse_calendars(items)
    except ValueError as err:
        raise ValueError(f"{label} calendars: {err}") from None


@dataclass(frozen=True)
class NetworkConfig:
    name: str
    nicks: tuple[str, ...]
    owner_masks: tuple[str, ...] = ()
    owner_accounts: tuple[str, ...] = ()
    ignore_prefixes: tuple[str, ...] | None = None
    default_chattiness: int | None = None
    link_titles: bool | None = None
    calendars: tuple[str, ...] | None = None

    @classmethod
    def from_dict(cls, name: str, raw: dict) -> "NetworkConfig":
        nicks = tuple(raw["nicks"])
        if not nicks:
            raise ValueError(f"network {name!r} nicks must not be empty")
        return cls(
            name=check_network(name),
            nicks=nicks,
            owner_masks=tuple(raw.get("owner_masks", ())),
            owner_accounts=tuple(raw.get("owner_accounts", ())),
            ignore_prefixes=_load_ignore_prefixes(raw, f"network {name!r}"),
            default_chattiness=_load_chattiness(raw, f"network {name!r}"),
            link_titles=_load_bool(raw, "link_titles", f"network {name!r}"),
            calendars=_load_calendars(raw, f"network {name!r}"),
        )


@dataclass(frozen=True)
class Config:
    timezone: str
    bedrock_region: str
    owner_handle: str
    networks: dict[str, NetworkConfig]
    routes: dict[str, Route]
    budget: Budget
    status: StatusPage | None = None
    map: MapConfig | None = None
    bedrock_function: str = ""
    weather_function: str = ""
    log_group: str = ""
    version: str = field(default_factory=package_version)
    catchup: CatchUp = field(default_factory=CatchUp)
    ignore_prefixes: tuple[str, ...] = DEFAULT_IGNORE_PREFIXES
    slap: Slap = field(default_factory=Slap)
    reflection: Reflection = field(default_factory=Reflection)
    default_chattiness: int = DEFAULT_CHATTINESS
    link_titles: bool = DEFAULT_LINK_TITLES
    calendars: tuple[str, ...] = ()

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def default_network(self) -> str:
        return next(iter(self.networks))

    @property
    def all_nicks(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(nick for net in self.networks.values() for nick in net.nicks)
        )

    def nicks_for(self, network: str) -> tuple[str, ...]:
        if network in self.networks:
            return self.networks[network].nicks
        return self.networks[self.default_network].nicks

    def owner_for(self, network: str) -> Owner:
        net = self.networks.get(network)
        if net is None:
            return Owner(self.owner_handle, (), ())
        return Owner(self.owner_handle, net.owner_masks, net.owner_accounts)

    def ignore_prefixes_for(self, network: str) -> tuple[str, ...]:
        net = self.networks.get(network)
        if net is not None and net.ignore_prefixes is not None:
            return net.ignore_prefixes
        return self.ignore_prefixes

    def default_chattiness_for(self, network: str) -> int:
        net = self.networks.get(network)
        if net is not None and net.default_chattiness is not None:
            return net.default_chattiness
        return self.default_chattiness

    def link_titles_for(self, network: str) -> bool:
        net = self.networks.get(network)
        if net is not None and net.link_titles is not None:
            return net.link_titles
        return self.link_titles

    def calendars_for(self, network: str) -> tuple[str, ...]:
        net = self.networks.get(network)
        if net is not None and net.calendars is not None:
            return net.calendars
        return self.calendars

    @classmethod
    def from_dict(cls, raw: dict) -> "Config":
        reflection = _load_reflection(raw)
        required = REQUIRED_ROUTES if reflection.enabled else ("banter", "guard")
        missing = [r for r in required if r not in raw["routes"]]
        if missing:
            raise ValueError(f"brain.json routes missing: {', '.join(missing)}")
        raw_networks = raw.get("networks")
        if not isinstance(raw_networks, dict) or not raw_networks:
            raise ValueError("brain.json networks must be a non-empty object")
        owner_handle = raw.get("owner_handle") or raw.get("owner", {}).get(
            "handle", "owner"
        )
        ignore_prefixes = _load_ignore_prefixes(raw, "brain.json")
        default_chattiness = _load_chattiness(raw, "brain.json")
        link_titles = _load_bool(raw, "link_titles", "brain.json")
        calendars = _load_calendars(raw, "brain.json")
        return cls(
            timezone=raw["timezone"],
            bedrock_region=raw["bedrock_region"],
            owner_handle=owner_handle,
            networks={
                check_network(name): NetworkConfig.from_dict(name, net)
                for name, net in raw_networks.items()
            },
            routes={
                name: _load_route(name, route) for name, route in raw["routes"].items()
            },
            budget=Budget(**raw["budget"]),
            status=StatusPage(**raw["status"]) if "status" in raw else None,
            map=MapConfig.from_dict(raw["map"]) if raw.get("map") else None,
            bedrock_function=raw.get("bedrock_function", ""),
            weather_function=raw.get("weather_function", ""),
            log_group=raw.get("log_group", ""),
            version=raw.get("version") or package_version(),
            catchup=CatchUp(**raw["catchup"]) if "catchup" in raw else CatchUp(),
            ignore_prefixes=(
                DEFAULT_IGNORE_PREFIXES if ignore_prefixes is None else ignore_prefixes
            ),
            slap=_load_slap(raw),
            reflection=reflection,
            default_chattiness=(
                DEFAULT_CHATTINESS if default_chattiness is None else default_chattiness
            ),
            link_titles=DEFAULT_LINK_TITLES if link_titles is None else link_titles,
            calendars=() if calendars is None else calendars,
        )

    @classmethod
    def load(cls, path: str | Path) -> "Config":
        return cls.from_dict(json.loads(Path(path).read_text()))


def _require_str(raw: dict, key: str, errors: list[str], prefix: str = "") -> str:
    label = f"{prefix}.{key}" if prefix else key
    val = raw.get(key)
    if not isinstance(val, str) or not val.strip():
        errors.append(f"{label}: must be a non-empty string")
        return ""
    if not val.isascii():
        errors.append(f"{label}: must be ASCII")
    return val


def _require_list(
    raw: dict, key: str, errors: list[str], prefix: str = "", required: bool = True
) -> tuple[str, ...]:
    label = f"{prefix}.{key}" if prefix else key
    if key not in raw:
        if required:
            errors.append(f"{label}: missing required list of strings")
        return ()
    val = raw[key]
    if not isinstance(val, list) or (required and not val):
        errors.append(f"{label}: must be a non-empty list of strings")
        return ()
    out = []
    for i, item in enumerate(val):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{label}[{i}]: must be a non-empty string")
        elif not item.isascii():
            errors.append(f"{label}[{i}]: must be ASCII")
        else:
            out.append(item)
    return tuple(out)


@dataclass(frozen=True)
class Persona:
    name: str
    voice: str
    background: str
    interests: tuple[str, ...]
    typing: str
    samples: tuple[str, ...]
    never: tuple[str, ...]
    signoff: tuple[str, ...]
    camp: tuple[str, ...] = ()
    activities: dict[str, dict[str, str]] = field(default_factory=dict)

    def activity_prompt(self, name: str) -> str:
        """Returns the prompt configured for `[activities.<name>]`, or empty string."""
        return self.activities.get(name, {}).get("prompt", "")

    @property
    def west_marches(self) -> str:
        return self.activity_prompt("west_marches")

    @classmethod
    def load(cls, path: str | Path) -> "Persona":
        target = Path(path)
        try:
            raw = tomllib.loads(target.read_text())
        except tomllib.TOMLDecodeError as err:
            raise ValueError(f"{target}: invalid TOML ({err})") from err

        errors: list[str] = []
        if "sheet" in raw:
            errors.append(
                "legacy [sheet] section is not supported; move its fields to the top level"
            )
            if isinstance(raw["sheet"], dict) and "people" in raw["sheet"]:
                errors.append(
                    "legacy [sheet.people] is not supported; use `/msg <bot> directive add <handle> <text>` instead"
                )
        if "people" in raw:
            errors.append(
                "[people] is not supported in persona.toml; use `/msg <bot> directive add <handle> <text>` instead"
            )

        for key in sorted(set(raw) - PERSONA_KEYS - {"sheet", "people"}):
            errors.append(f"unknown key {key!r}")

        name = _require_str(raw, "name", errors)
        if name and not NICK_RE.fullmatch(name):
            errors.append(
                f"name {name!r}: must be a valid ASCII IRC nick (1-32 chars, no spaces)"
            )
        voice = _require_str(raw, "voice", errors)
        background = _require_str(raw, "background", errors)
        interests = _require_list(raw, "interests", errors)
        typing = _require_str(raw, "typing", errors)
        samples = _require_list(raw, "samples", errors)
        never = _require_list(raw, "never", errors)

        lines = raw.get("lines")
        if not isinstance(lines, dict):
            errors.append("[lines]: missing required table with signoff")
            signoff: tuple[str, ...] = ()
            camp: tuple[str, ...] = ()
        else:
            for key in sorted(set(lines) - LINES_KEYS):
                errors.append(f"[lines]: unknown key {key!r}")
            signoff = _require_list(lines, "signoff", errors, prefix="lines")
            camp = _require_list(lines, "camp", errors, prefix="lines", required=False)

        parsed_activities: dict[str, dict[str, str]] = {}
        activities = raw.get("activities")
        if activities is not None:
            if not isinstance(activities, dict):
                errors.append("[activities]: must be a table")
            else:
                for act_name, act_cfg in activities.items():
                    if not isinstance(act_cfg, dict):
                        errors.append(f"[activities.{act_name}]: must be a table")
                        continue
                    section: dict[str, str] = {}
                    for k, v in act_cfg.items():
                        if not isinstance(v, str):
                            errors.append(
                                f"activities.{act_name}.{k}: must be a string"
                            )
                        elif not v.isascii():
                            errors.append(f"activities.{act_name}.{k}: must be ASCII")
                        else:
                            section[k] = v
                    parsed_activities[act_name] = section

        if errors:
            joined = "\n  - ".join(errors)
            raise ValueError(f"{target}: invalid persona:\n  - {joined}")

        return cls(
            name=name,
            voice=voice,
            background=background,
            interests=interests,
            typing=typing,
            samples=samples,
            never=never,
            signoff=signoff,
            camp=camp,
            activities=parsed_activities,
        )
