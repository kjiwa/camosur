"""Zero-config runner configuration: URL parsing, camosur.toml, disclosure, and init."""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import fields
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from brain import detect
from brain.app import EXAMPLE_PERSONA
from brain.chat import chattiness
from brain.chat.schedule import Span, Week, parse_days
from brain.config import CatchUp, MapConfig, Route
from brain.config import Config as BrainConfig
from brain.llm import split_model
from brain.persona import Persona
from camosur import irc
from camosur.irc import casefold
from relay.config import Config as RelayConfig
from relay.config import normalize_fingerprint
from shared.keys import SCHEDULE_KEY, chan_pk, check_network
from shared.sqlite import Db

EXAMPLE_CONFIG = Path(__file__).parent / "camosur.example.toml"
DEFAULT_DISCLOSURE_NOTE = "AI bot - https://camosur.com"
DISCLOSURE_VENDORS = frozenset({"anthropic", "meta"})
DEFAULT_BUDGET = {
    "usd_per_day": 1.0,
    "usd_per_month": 10.0,
    "soft_ratio": 0.8,
    "lines_per_hour": 30,
}
BRAIN_NETWORK_KEYS = (
    "ignore_prefixes",
    "default_chattiness",
    "link_titles",
    "calendars",
)
BRAIN_KEYS = (*BRAIN_NETWORK_KEYS, "catchup", "slap", "reflection", "review", "map")
RELAY_NETWORK_KEYS = (
    "botlist",
    "maintainer",
    "description",
    "botlist_commands",
    "sasl_username",
    "sasl_password_env",
)
TOP_KEYS = frozenset(
    {
        "persona",
        "db",
        "timezone",
        "bedrock_region",
        "routes",
        "owner",
        "owner_handle",
        "disclosure",
        "disclosure_note",
        "networks",
        "budget",
        *BRAIN_KEYS,
    }
)
NETWORK_KEYS = frozenset(
    {
        "servers",
        "channels",
        "nicks",
        "realname",
        "disclosure",
        "disclosure_note",
        "owner_masks",
        "owner_accounts",
        "family",
        "ident",
        # Known so that `_toml_network` rejects it with its own message.
        "sasl_password",
        *BRAIN_NETWORK_KEYS,
        *RELAY_NETWORK_KEYS,
    }
)
OWNER_KEYS = frozenset({"handle", "masks"})
SERVER_KEYS = frozenset({"host", "port", "tls", "fingerprint"})
# `slap`, `reflection` and `review` are shape-checked by `BrainConfig`.
TOP_TABLES = ("owner", "budget", "catchup", "map", "routes")
NETWORK_ARRAYS = (
    "servers",
    "channels",
    "nicks",
    "owner_masks",
    "owner_accounts",
    "botlist_commands",
)


class ParsedUrl(NamedTuple):
    network: str
    host: str
    port: int
    tls: bool
    channels: tuple[str, ...]
    fingerprint: str | None


class RunSpec(NamedTuple):
    relay: RelayConfig
    brain: BrainConfig
    persona_path: Path
    db_path: str
    channels: dict[str, tuple[str, ...]]
    seed_default_schedule: bool


class Probes(NamedTuple):
    """Seams for model detection; None selects the real environment and probes."""

    env: Mapping[str, str] | None = None
    ollama_probe: Callable[[str], list[str] | None] | None = None
    aws_probe: Callable[[Mapping[str, str]], str | None] | None = None


LIVE_PROBES = Probes()


class _Network(NamedTuple):
    brain: dict
    relay: dict
    channels: tuple[str, ...]
    table: Mapping


def effective_realname(
    realname: str,
    disclosure: str = "on",
    disclosure_note: str = DEFAULT_DISCLOSURE_NOTE,
    routes: Mapping[str, Route] | None = None,
) -> str:
    """Appends `disclosure_note` to `realname` per `disclosure` ('on' or 'auto')."""
    if disclosure not in ("on", "auto"):
        raise ValueError("disclosure must be 'on' or 'auto'")
    disclosed = disclosure == "on"
    if not disclosed and routes:
        disclosed = any(
            r.speaks and _model_vendor(r.model_id) in DISCLOSURE_VENDORS
            for r in routes.values()
        )
    if not disclosed or not disclosure_note:
        return realname
    return f"{realname} ({disclosure_note})"


def _model_vendor(model_id: str) -> str:
    provider, name = split_model(model_id)
    if provider != "bedrock":
        return provider
    stripped = re.sub(r"^(?:us|global|eu|apac)\.", "", name)
    return stripped.split(".", 1)[0]


def local_timezone() -> str:
    tz = os.environ.get("TZ", "").strip()
    if tz:
        return tz
    localtime = Path("/etc/localtime")
    if localtime.is_symlink():
        parts = localtime.resolve().parts
        if "zoneinfo" in parts:
            idx = parts.index("zoneinfo")
            candidate = "/".join(parts[idx + 1 :])
            if candidate:
                return candidate
    return "UTC"


def resolve_persona_path(explicit: str | Path | None, base_dir: Path) -> Path:
    if explicit is not None:
        return Path(explicit)
    local = base_dir / "persona.toml"
    if local.exists():
        return local
    return EXAMPLE_PERSONA


def derive_network(host: str) -> str:
    cleaned = host.lower()
    if cleaned.startswith("irc."):
        cleaned = cleaned[4:]
    label = cleaned.split(".", 1)[0]
    slug = re.sub(r"[^a-z0-9-]+", "-", label).strip("-") or "irc"
    return check_network(slug)


def parse_irc_url(url: str) -> ParsedUrl:
    """Parses `ircs://host[:port]/#chan[,#chan2][?fingerprint=...]` or `irc://...`."""
    parts = urlsplit(url)
    if parts.scheme not in ("irc", "ircs"):
        raise ValueError(
            f"unsupported URL scheme {parts.scheme!r}; use ircs:// or irc://"
        )
    if not parts.hostname:
        raise ValueError(f"missing IRC host in {url!r}")
    use_tls = parts.scheme == "ircs"
    port = parts.port or (irc.PORT if use_tls else irc.PLAIN_PORT)
    raw_query = parts.query
    raw_chan = parts.fragment
    if "?" in raw_chan and not raw_query:
        raw_chan, raw_query = raw_chan.split("?", 1)
    if raw_chan:
        raw_channels = [
            f"#{c.lstrip('#')}" for c in raw_chan.split(",") if c.strip("# ")
        ]
    else:
        path = parts.path.lstrip("/")
        raw_channels = [f"#{c.lstrip('#')}" for c in path.split(",") if c.strip("# ")]
    if not raw_channels:
        raise ValueError(
            f"missing channel in {url!r}; pass e.g. ircs://{parts.hostname}/#channel"
        )
    query = parse_qs(raw_query)
    fp_list = query.get("fingerprint") or query.get("fp")
    fp = normalize_fingerprint(fp_list[0]) if fp_list else None
    return ParsedUrl(
        network=derive_network(parts.hostname),
        host=parts.hostname,
        port=port,
        tls=use_tls,
        channels=tuple(raw_channels),
        fingerprint=fp,
    )


def _nicks_for(persona: Persona, explicit_nick: str | None) -> tuple[str, ...]:
    base = explicit_nick or persona.name
    return (base, f"{base}_", f"{base}^")


def _resolve_routes(
    explicit_model: str | None,
    raw_routes: dict | None,
    bedrock_region: str,
    probes: Probes,
) -> tuple[dict[str, dict], str]:
    if explicit_model:
        return detect.routes_for_model(explicit_model), bedrock_region or "us-west-2"
    if raw_routes is not None:
        return raw_routes, bedrock_region or "us-west-2"
    detected = detect.detect_routes(
        env=probes.env,
        ollama_probe=probes.ollama_probe,
        aws_probe=probes.aws_probe,
    )
    return detected.routes, bedrock_region or detected.bedrock_region or "us-west-2"


def _present(src: Mapping, keys: Sequence[str]) -> dict:
    return {key: src[key] for key in keys if key in src}


def _network(
    table: Mapping,
    nicks: Sequence[str],
    servers: list[dict],
    channels: tuple[str, ...],
) -> _Network:
    """Builds one network's brain and relay settings from its `[networks.<name>]` table."""
    brain = {
        "nicks": list(nicks),
        "owner_masks": list(table.get("owner_masks", ())),
        "owner_accounts": list(table.get("owner_accounts", ())),
        **_present(table, BRAIN_NETWORK_KEYS),
    }
    relay = {
        "servers": servers,
        "nicks": list(nicks),
        "family": table.get("family", "any"),
        "ident": bool(table.get("ident", False)),
        **_present(table, RELAY_NETWORK_KEYS),
    }
    if "botlist" in relay:
        relay["botlist"] = bool(relay["botlist"])
    return _Network(brain, relay, channels, table)


def _realnames(
    networks: Mapping[str, _Network],
    defaults: Mapping,
    persona_name: str,
    routes: Mapping[str, Route],
) -> dict[str, dict]:
    """Returns relay settings per network, each with its disclosed realname."""
    relay_networks: dict[str, dict] = {}
    for name, network in networks.items():
        table = network.table
        realname = effective_realname(
            table.get("realname", persona_name),
            table.get("disclosure", defaults.get("disclosure", "on")),
            table.get(
                "disclosure_note",
                defaults.get("disclosure_note", DEFAULT_DISCLOSURE_NOTE),
            ),
            routes,
        )
        relay_networks[name] = {**network.relay, "realname": realname}
    return relay_networks


def _run_spec(
    settings: Mapping,
    networks: Mapping[str, _Network],
    defaults: Mapping,
    persona: Persona,
    persona_path: Path,
    db: str,
) -> RunSpec:
    brain = BrainConfig.from_dict(
        {**settings, "networks": {name: net.brain for name, net in networks.items()}}
    )
    relay = RelayConfig.from_dict(
        {"networks": _realnames(networks, defaults, persona.name, brain.routes)}
    )
    channels = {name: net.channels for name, net in networks.items()}
    return RunSpec(relay, brain, persona_path, db, channels, True)


def from_urls(
    urls: Sequence[str],
    *,
    persona_path: str | Path | None = None,
    model: str | None = None,
    nick: str | None = None,
    fingerprint: str | None = None,
    db: str = "camosur.db",
    probes: Probes = LIVE_PROBES,
) -> RunSpec:
    if not urls:
        raise ValueError("at least one IRC URL is required")
    p_path = resolve_persona_path(persona_path, Path.cwd())
    persona = Persona.load(p_path)
    nicks = _nicks_for(persona, nick)
    routes, region = _resolve_routes(model, None, "", probes)

    grouped: dict[str, tuple[ParsedUrl, list[str]]] = {}
    for url in urls:
        parsed = parse_irc_url(url)
        fp = normalize_fingerprint(fingerprint) if fingerprint else parsed.fingerprint
        normalized = parsed._replace(fingerprint=fp)
        if parsed.network in grouped:
            prev, chans = grouped[parsed.network]
            if (prev.host, prev.port, prev.tls, prev.fingerprint) != (
                normalized.host,
                normalized.port,
                normalized.tls,
                normalized.fingerprint,
            ):
                raise ValueError(
                    f"conflicting servers for derived network {parsed.network!r}; use camosur.toml"
                )
            for ch in parsed.channels:
                if ch not in chans:
                    chans.append(ch)
        else:
            grouped[parsed.network] = (normalized, list(parsed.channels))

    networks: dict[str, _Network] = {}
    for net_name, (parsed, chans) in grouped.items():
        server: dict = {"host": parsed.host, "port": parsed.port, "tls": parsed.tls}
        if parsed.fingerprint:
            server["fingerprint"] = parsed.fingerprint
        networks[net_name] = _network({}, nicks, [server], tuple(chans))

    settings = {
        "timezone": local_timezone(),
        "bedrock_region": region,
        "owner_handle": "owner",
        "routes": routes,
        "budget": DEFAULT_BUDGET,
    }
    return _run_spec(settings, networks, {}, persona, p_path, db)


def _parse_server(entry) -> dict:
    if isinstance(entry, str):
        host, sep, raw_port = entry.rpartition(":")
        if sep and raw_port.isdigit():
            return {"host": host, "port": int(raw_port)}
        return {"host": entry}
    if isinstance(entry, dict):
        if "host" not in entry:
            raise ValueError("camosur.toml: server entry missing 'host'")
        return dict(entry)
    raise ValueError(f"camosur.toml: invalid server entry {entry!r}")


def _read_toml(target: Path) -> dict:
    try:
        raw = tomllib.loads(target.read_text())
    except tomllib.TOMLDecodeError as err:
        raise ValueError(f"{target}: invalid TOML ({err})") from err
    networks = raw.get("networks")
    if not isinstance(networks, dict) or not networks:
        raise ValueError(f"{target}: missing [networks.<name>] section")
    return raw


def _require(target: Path, label: str, value: object, shape: type) -> None:
    if not isinstance(value, shape):
        noun = "a table" if shape is dict else "an array"
        raise ValueError(f"{target}: {label} must be {noun}")


def _check_shapes(target: Path, raw: dict) -> None:
    """Rejects a value that is not the table or array its readers expect."""
    for key in TOP_TABLES:
        if key in raw:
            _require(target, f"[{key}]", raw[key], dict)
    for name, route in raw.get("routes", {}).items():
        _require(target, f"[routes.{name}]", route, dict)
    owner = raw.get("owner", {})
    if "masks" in owner:
        _require(target, "[owner].masks", owner["masks"], list)
    for name, network in raw["networks"].items():
        _require(target, f"[networks.{name}]", network, dict)
        for key in NETWORK_ARRAYS:
            if key in network:
                _require(target, f"[networks.{name}] {key}", network[key], list)


def _field_names(cls: type) -> frozenset[str]:
    return frozenset(field.name for field in fields(cls))


def _tables(raw: dict) -> list[tuple[str, object, frozenset[str]]]:
    """Each table of the file with the keys read from it; `[slap]`, `[reflection]` and `[review]`
    are checked by `BrainConfig`."""
    tables = [
        ("", raw, TOP_KEYS),
        ("[owner]: ", raw.get("owner"), OWNER_KEYS),
        ("[budget]: ", raw.get("budget"), frozenset(DEFAULT_BUDGET)),
        ("[catchup]: ", raw.get("catchup"), _field_names(CatchUp)),
        ("[map]: ", raw.get("map"), _field_names(MapConfig)),
    ]
    tables += [
        (f"[routes.{name}]: ", table, _field_names(Route))
        for name, table in raw.get("routes", {}).items()
    ]
    for name, network in raw["networks"].items():
        tables.append((f"[networks.{name}]: ", network, NETWORK_KEYS))
        tables += [
            (f"[networks.{name}] server: ", server, SERVER_KEYS)
            for server in network.get("servers", ())
        ]
    return tables


def _check_keys(target: Path, raw: dict) -> None:
    errors = [
        f"{label}unknown key {key!r}"
        for label, table, known in _tables(raw)
        if isinstance(table, dict)
        for key in sorted(set(table) - known)
    ]
    if errors:
        joined = "\n  - ".join(errors)
        raise ValueError(f"{target}: invalid config:\n  - {joined}")


def _persona_path(
    explicit: str | Path | None, configured: str | None, base_dir: Path
) -> Path:
    """Resolves a configured relative path against `base_dir`, an explicit one as given."""
    chosen = explicit or configured
    if chosen is not None and not Path(chosen).is_absolute():
        return Path(chosen) if explicit is not None else base_dir / chosen
    return resolve_persona_path(chosen, base_dir)


def _owner(target: Path, raw: dict) -> tuple[str, list[str]]:
    """Returns the owner handle and the `[owner].masks` of a single-network file."""
    owner = raw.get("owner", {})
    handle = raw.get("owner_handle") or owner.get("handle", "owner")
    masks = list(owner.get("masks", []))
    if masks and len(raw["networks"]) > 1:
        raise ValueError(
            f"{target}: [owner].masks cannot be used with multiple networks; set owner_masks per [networks.<name>]"
        )
    return handle, masks


def _toml_network(
    target: Path,
    name: str,
    table: Mapping,
    persona: Persona,
    nick: str | None,
    owner_masks: list[str],
) -> _Network:
    check_network(name)
    raw_servers = table.get("servers")
    if not raw_servers:
        raise ValueError(f"{target}: [networks.{name}] requires non-empty servers")
    nicks = tuple(table.get("nicks") or ())
    if nick or not nicks:
        nicks = _nicks_for(persona, nick)
    if "sasl_password" in table:
        raise ValueError(
            f"{target}: [networks.{name}] must not contain sasl_password; set sasl_password_env"
        )
    channels = tuple(
        f"#{c.lstrip('#')}" for c in table.get("channels", []) if str(c).strip("# ")
    )
    servers = [_parse_server(s) for s in raw_servers]
    return _network({"owner_masks": owner_masks, **table}, nicks, servers, channels)


def load_toml(
    path: str | Path,
    *,
    persona_path: str | Path | None = None,
    model: str | None = None,
    nick: str | None = None,
    db: str | None = None,
    probes: Probes = LIVE_PROBES,
) -> RunSpec:
    target = Path(path)
    raw = _read_toml(target)
    _check_shapes(target, raw)
    _check_keys(target, raw)
    p_path = _persona_path(persona_path, raw.get("persona"), target.parent)
    persona = Persona.load(p_path)
    routes, region = _resolve_routes(
        model, raw.get("routes"), raw.get("bedrock_region", ""), probes
    )
    owner_handle, owner_masks = _owner(target, raw)
    networks = {
        name: _toml_network(target, name, table, persona, nick, owner_masks)
        for name, table in raw["networks"].items()
    }
    settings = {
        "timezone": raw.get("timezone") or local_timezone(),
        "bedrock_region": region,
        "owner_handle": owner_handle,
        "routes": routes,
        "budget": {**DEFAULT_BUDGET, **raw.get("budget", {})},
        **_present(raw, BRAIN_KEYS),
    }
    db_path = db or raw.get("db", "camosur.db")
    return _run_spec(settings, networks, raw, persona, p_path, db_path)


def seed_startup(
    db: Db,
    channels: Mapping[str, Sequence[str]],
    default_schedule: bool,
    *,
    default_chattiness: Callable[[str], int] | None = None,
) -> None:
    """Seeds channels per network and an always-on default schedule without overwriting existing state."""
    for network, names in channels.items():
        level = (
            default_chattiness(network)
            if default_chattiness is not None
            else chattiness.DEFAULT
        )
        for name in names:
            db.put_new(
                chan_pk(network, casefold(name)),
                "META",
                {
                    "network": network,
                    "name": name,
                    "joined": True,
                    "chattiness": level,
                },
            )
    if default_schedule:
        span = Span.parse("00:00-23:59")
        week = Week().with_days(parse_days("daily"), [span])
        db.put_new(*SCHEDULE_KEY, week.to_item())


def init_dir(directory: Path, force: bool = False) -> tuple[Path, Path]:
    """Writes starter `camosur.toml` and `persona.toml` in `directory`."""
    directory.mkdir(parents=True, exist_ok=True)
    config_path = directory / "camosur.toml"
    persona_path = directory / "persona.toml"
    if not force:
        existing = [p for p in (config_path, persona_path) if p.exists()]
        if existing:
            names = ", ".join(p.name for p in existing)
            raise ValueError(
                f"{names} already exist in {directory}; pass --force to overwrite"
            )

    config_path.write_text(EXAMPLE_CONFIG.read_text())
    persona_path.write_text(EXAMPLE_PERSONA.read_text())
    return config_path, persona_path
