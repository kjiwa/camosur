"""Zero-config runner configuration: URL parsing, camosur.toml, disclosure, and init."""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from brain import detect
from brain.app import EXAMPLE_PERSONA
from brain.chat import chattiness
from brain.chat.schedule import Span, Week, parse_days
from brain.config import Config as BrainConfig
from brain.config import Persona, Route
from brain.llm import split_model
from camosur import irc
from camosur.irc import casefold
from relay.config import Config as RelayConfig
from relay.config import normalize_fingerprint
from shared.keys import SCHEDULE_KEY, chan_pk, check_network
from shared.sqlite import Db

DEFAULT_DISCLOSURE_NOTE = "AI bot - https://camosur.com"
DISCLOSURE_VENDORS = frozenset({"anthropic", "meta"})
DEFAULT_BUDGET = {
    "usd_per_day": 1.0,
    "usd_per_month": 10.0,
    "soft_ratio": 0.8,
    "lines_per_hour": 30,
}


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
    env: Mapping[str, str] | None,
    ollama_probe: Callable[[str], list[str] | None] | None,
    aws_probe: Callable[[Mapping[str, str]], str | None] | None,
) -> tuple[dict[str, dict], str]:
    if explicit_model:
        return detect.routes_for_model(explicit_model), bedrock_region or "us-west-2"
    if raw_routes is not None:
        return raw_routes, bedrock_region or "us-west-2"
    detected = detect.detect_routes(
        env=env, ollama_probe=ollama_probe, aws_probe=aws_probe
    )
    return detected.routes, bedrock_region or detected.bedrock_region or "us-west-2"


def from_urls(
    urls: Sequence[str],
    *,
    persona_path: str | Path | None = None,
    model: str | None = None,
    nick: str | None = None,
    fingerprint: str | None = None,
    db: str = "camosur.db",
    env: Mapping[str, str] | None = None,
    ollama_probe: Callable[[str], list[str] | None] | None = None,
    aws_probe: Callable[[Mapping[str, str]], str | None] | None = None,
) -> RunSpec:
    if not urls:
        raise ValueError("at least one IRC URL is required")
    p_path = resolve_persona_path(persona_path, Path.cwd())
    persona = Persona.load(p_path)
    nicks = _nicks_for(persona, nick)
    routes, region = _resolve_routes(model, None, "", env, ollama_probe, aws_probe)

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

    brain_networks: dict[str, dict] = {}
    relay_networks: dict[str, dict] = {}
    channels_by_net: dict[str, tuple[str, ...]] = {}
    for net_name, (parsed, chans) in grouped.items():
        server: dict = {"host": parsed.host, "port": parsed.port, "tls": parsed.tls}
        if parsed.fingerprint:
            server["fingerprint"] = parsed.fingerprint
        brain_networks[net_name] = {
            "nicks": list(nicks),
            "owner_masks": [],
            "owner_accounts": [],
        }
        relay_networks[net_name] = {
            "servers": [server],
            "nicks": list(nicks),
            "family": "any",
            "ident": False,
        }
        channels_by_net[net_name] = tuple(chans)

    brain = BrainConfig.from_dict(
        {
            "timezone": local_timezone(),
            "bedrock_region": region,
            "owner_handle": "owner",
            "networks": brain_networks,
            "routes": routes,
            "budget": DEFAULT_BUDGET,
        }
    )
    realname = effective_realname(
        persona.name, "on", DEFAULT_DISCLOSURE_NOTE, brain.routes
    )
    for net in relay_networks.values():
        net["realname"] = realname
    relay = RelayConfig.from_dict({"networks": relay_networks})
    return RunSpec(relay, brain, p_path, db, channels_by_net, True)


def from_url(
    url: str,
    *,
    persona_path: str | Path | None = None,
    model: str | None = None,
    nick: str | None = None,
    fingerprint: str | None = None,
    db: str = "camosur.db",
    env: Mapping[str, str] | None = None,
    ollama_probe: Callable[[str], list[str] | None] | None = None,
    aws_probe: Callable[[Mapping[str, str]], str | None] | None = None,
) -> RunSpec:
    return from_urls(
        [url],
        persona_path=persona_path,
        model=model,
        nick=nick,
        fingerprint=fingerprint,
        db=db,
        env=env,
        ollama_probe=ollama_probe,
        aws_probe=aws_probe,
    )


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


def load_toml(
    path: str | Path,
    *,
    persona_path: str | Path | None = None,
    model: str | None = None,
    nick: str | None = None,
    db: str | None = None,
    env: Mapping[str, str] | None = None,
    ollama_probe: Callable[[str], list[str] | None] | None = None,
    aws_probe: Callable[[Mapping[str, str]], str | None] | None = None,
) -> RunSpec:
    target = Path(path)
    try:
        raw = tomllib.loads(target.read_text())
    except tomllib.TOMLDecodeError as err:
        raise ValueError(f"{target}: invalid TOML ({err})") from err

    networks = raw.get("networks")
    if not isinstance(networks, dict) or not networks:
        raise ValueError(f"{target}: missing [networks.<name>] section")

    raw_persona = persona_path or raw.get("persona")
    if raw_persona is not None and not Path(raw_persona).is_absolute():
        p_path = (
            Path(raw_persona)
            if persona_path is not None
            else target.parent / raw_persona
        )
    else:
        p_path = resolve_persona_path(raw_persona, target.parent)
    persona = Persona.load(p_path)

    routes, region = _resolve_routes(
        model,
        raw.get("routes"),
        raw.get("bedrock_region", ""),
        env,
        ollama_probe,
        aws_probe,
    )
    owner = raw.get("owner", {})
    owner_handle = raw.get("owner_handle") or owner.get("handle", "owner")
    legacy_masks = list(owner.get("masks", []))
    if legacy_masks and len(networks) > 1:
        raise ValueError(
            f"{target}: [owner].masks cannot be used with multiple networks; set owner_masks per [networks.<name>]"
        )

    brain_networks: dict[str, dict] = {}
    relay_networks: dict[str, dict] = {}
    channels_by_net: dict[str, tuple[str, ...]] = {}
    for network_name, net in networks.items():
        check_network(network_name)
        if not isinstance(net, dict):
            raise ValueError(f"{target}: [networks.{network_name}] must be a table")
        raw_servers = net.get("servers")
        if not isinstance(raw_servers, list) or not raw_servers:
            raise ValueError(
                f"{target}: [networks.{network_name}] requires non-empty servers"
            )
        raw_nicks = net.get("nicks")
        nicks = tuple(raw_nicks) if raw_nicks else _nicks_for(persona, nick)
        if nick:
            nicks = _nicks_for(persona, nick)
        if "sasl_password" in net:
            raise ValueError(
                f"{target}: [networks.{network_name}] must not contain sasl_password; set sasl_password_env"
            )
        masks = list(net.get("owner_masks", legacy_masks if len(networks) == 1 else []))
        accounts = list(net.get("owner_accounts", []))
        brain_networks[network_name] = {
            "nicks": list(nicks),
            "owner_masks": masks,
            "owner_accounts": accounts,
            **(
                {"ignore_prefixes": net["ignore_prefixes"]}
                if "ignore_prefixes" in net
                else {}
            ),
            **(
                {"default_chattiness": net["default_chattiness"]}
                if "default_chattiness" in net
                else {}
            ),
            **({"link_titles": net["link_titles"]} if "link_titles" in net else {}),
            **({"calendars": net["calendars"]} if "calendars" in net else {}),
        }
        channels_by_net[network_name] = tuple(
            f"#{c.lstrip('#')}" for c in net.get("channels", []) if str(c).strip("# ")
        )
        relay_networks[network_name] = {
            "servers": [_parse_server(s) for s in raw_servers],
            "nicks": list(nicks),
            "family": net.get("family", "any"),
            "ident": bool(net.get("ident", False)),
            **({"botlist": bool(net["botlist"])} if "botlist" in net else {}),
            **({"maintainer": net["maintainer"]} if "maintainer" in net else {}),
            **({"description": net["description"]} if "description" in net else {}),
            **(
                {"botlist_commands": net["botlist_commands"]}
                if "botlist_commands" in net
                else {}
            ),
            **(
                {"sasl_username": net["sasl_username"]}
                if "sasl_username" in net
                else {}
            ),
            **(
                {"sasl_password_env": net["sasl_password_env"]}
                if "sasl_password_env" in net
                else {}
            ),
            "_raw": net,
        }

    budget = {**DEFAULT_BUDGET, **raw.get("budget", {})}
    brain = BrainConfig.from_dict(
        {
            "timezone": raw.get("timezone") or local_timezone(),
            "bedrock_region": region,
            "owner_handle": owner_handle,
            "networks": brain_networks,
            "routes": routes,
            "budget": budget,
            **({"catchup": raw["catchup"]} if "catchup" in raw else {}),
            **(
                {"ignore_prefixes": raw["ignore_prefixes"]}
                if "ignore_prefixes" in raw
                else {}
            ),
            **({"slap": raw["slap"]} if "slap" in raw else {}),
            **({"reflection": raw["reflection"]} if "reflection" in raw else {}),
            **(
                {"default_chattiness": raw["default_chattiness"]}
                if "default_chattiness" in raw
                else {}
            ),
            **({"link_titles": raw["link_titles"]} if "link_titles" in raw else {}),
            **({"calendars": raw["calendars"]} if "calendars" in raw else {}),
            **({"map": raw["map"]} if "map" in raw else {}),
        }
    )

    for net_cfg in relay_networks.values():
        net = net_cfg.pop("_raw")
        disclosure = net.get("disclosure", raw.get("disclosure", "on"))
        disclosure_note = net.get(
            "disclosure_note", raw.get("disclosure_note", DEFAULT_DISCLOSURE_NOTE)
        )
        net_cfg["realname"] = effective_realname(
            net.get("realname", persona.name), disclosure, disclosure_note, brain.routes
        )

    relay = RelayConfig.from_dict({"networks": relay_networks})
    db_path = db or raw.get("db", "camosur.db")
    return RunSpec(relay, brain, p_path, db_path, channels_by_net, True)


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

    starter_toml = (
        "# camosur configuration\n"
        "# Models are auto-detected from ANTHROPIC_API_KEY, OPENAI_API_KEY, Ollama, or AWS.\n"
        "# Add [routes] below to pin specific models.\n\n"
        'persona = "persona.toml"\n'
        'db = "camosur.db"\n'
        f'disclosure = "on"\n'
        f'disclosure_note = "{DEFAULT_DISCLOSURE_NOTE}"\n\n'
        "[networks.irc]\n"
        'servers = [{ host = "irc.example.org", port = 6697, tls = true }]\n'
        'channels = ["#test"]\n\n'
        "[budget]\n"
        "usd_per_day = 1.0\n"
        "usd_per_month = 10.0\n"
        "soft_ratio = 0.8\n"
        "lines_per_hour = 30\n"
    )
    config_path.write_text(starter_toml)
    persona_path.write_text(EXAMPLE_PERSONA.read_text())
    return config_path, persona_path
