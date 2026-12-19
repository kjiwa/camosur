"""The one config loader: a `.toml` or `.json` file, or IRC URLs, to what `run` needs."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple
from urllib.parse import parse_qs, unquote, urlsplit

from camosur.brain import detect
from camosur.brain.app import EXAMPLE_PERSONA
from camosur.brain.chat import chattiness
from camosur.brain.chat.schedule import Span, Week, parse_days
from camosur.brain.config import Config as BrainConfig
from camosur.brain.config import Route
from camosur.brain.llm import OFFLINE, split_model
from camosur.brain.persona import Persona
from camosur.irc import casefold
from camosur.relay.config import Config as RelayConfig
from camosur.relay.config import address_family, default_port, normalize_fingerprint
from camosur.runner import schema
from camosur.shared.config import ConfigError
from camosur.shared.keys import SCHEDULE_KEY, chan_pk, check_network
from camosur.shared.sqlite import Db

EXAMPLE_CONFIG = Path(__file__).parent / "camosur.example.toml"
DEFAULT_CONFIG = "camosur.toml"
DEFAULT_DB = "camosur.db"
DEFAULT_DISCLOSURE = "on"
DEFAULT_DISCLOSURE_NOTE = "AI bot - https://camosur.com"
DEFAULT_FAMILY = "any"
DISCLOSURES = ("on", "auto")
DISCLOSURE_VENDORS = frozenset({"anthropic", "meta"})
PARSERS = {".toml": tomllib.loads, ".json": json.loads}
BRAIN_NETWORK_KEYS = (
    "ignore_prefixes",
    "default_chattiness",
    "link_titles",
    "calendars",
)
BRAIN_KEYS = (
    *BRAIN_NETWORK_KEYS,
    "timezone",
    "owner",
    "pages",
    "budget",
    "catchup",
    "slap",
    "reflection",
    "review",
)
RELAY_NETWORK_KEYS = (
    "botlist",
    "maintainer",
    "description",
    "botlist_commands",
    "sasl_username",
    "sasl_password_env",
    "supervised",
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
    # The resolved top-level `disclosure`, `disclosure_note` and `family`.
    defaults: dict[str, str]


class Probes(NamedTuple):
    """Seams for model detection; None selects the real environment and probes."""

    env: Mapping[str, str] | None = None
    ollama_probe: Callable[[str], list[str] | None] | None = None
    aws_probe: Callable[[Mapping[str, str]], str | None] | None = None


LIVE_PROBES = Probes()


class Options(NamedTuple):
    """What the command line overrides in a config."""

    persona_path: str | Path | None = None
    model: str | None = None
    nick: str | None = None
    db: str | None = None
    probes: Probes = LIVE_PROBES
    # The relay alone calls no model, so none is detected or required.
    relay_only: bool = False


DEFAULTS = Options()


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
    if disclosure not in DISCLOSURES:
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
    """Whose model it is, wherever it is hosted."""
    provider, name = split_model(model_id)
    if provider == "anthropic" or "claude" in name.lower():
        return "anthropic"
    if "llama" in name.lower():
        return "meta"
    if provider != "bedrock":
        return provider
    stripped = re.sub(r"^(?:us|global|eu|apac)\.", "", name)
    return stripped.split(".", 1)[0]


def local_timezone() -> str:
    tz = os.environ.get("TZ", "").strip().removeprefix(":")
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


def default_out(db_path: str) -> str:
    """`<db stem>-out` beside the database, a name no package of a clone has."""
    db = Path(db_path)
    return str(db.with_name(f"{db.stem}-out"))


def resolve_persona_path(explicit: str | Path | None, base_dir: Path) -> Path:
    if explicit is not None:
        return Path(explicit)
    local = base_dir / "persona.toml"
    if local.exists():
        return local
    return EXAMPLE_PERSONA


def _is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def derive_network(host: str) -> str:
    cleaned = host.lower()
    if cleaned.startswith("irc."):
        cleaned = cleaned[4:]
    label = cleaned if _is_address(cleaned) else cleaned.split(".", 1)[0]
    slug = re.sub(r"[^a-z0-9-]+", "-", label).strip("-") or "irc"
    return check_network(slug)


def _channel_names(raw: Iterable[str]) -> list[str]:
    """Channel names with their prefix: a bare name is a `#` channel."""
    return [c if c.startswith("#") else f"#{c}" for c in raw if c.strip("# ")]


def parse_irc_url(url: str) -> ParsedUrl:
    """Parses `[ircs://]host[:port][/#chan[,#chan2]][?fingerprint=...]` or `irc://...`; a
    bare host is `ircs`."""
    parts = urlsplit(url if "://" in url else f"ircs://{url}")
    if parts.scheme not in ("irc", "ircs"):
        raise ValueError(
            f"unsupported URL scheme {parts.scheme!r}; use ircs:// or irc://"
        )
    if not parts.hostname:
        raise ValueError(f"missing IRC host in {url!r}")
    use_tls = parts.scheme == "ircs"
    port = parts.port or default_port(use_tls)
    raw_query = parts.query
    raw_chan = parts.fragment
    if "?" in raw_chan and not raw_query:
        raw_chan, raw_query = raw_chan.split("?", 1)
    # The fragment's own `#` is the first channel's prefix.
    listed = f"#{raw_chan}" if raw_chan else unquote(parts.path.lstrip("/"))
    raw_channels = _channel_names(listed.split(","))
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


def _with_model(configured: Mapping, model: str | None) -> dict:
    """`[routes]` with `--model` as `banter`, which keeps its settings when the file
    names the same model."""
    routes = dict(configured)
    entry = routes.get("banter")
    same = isinstance(entry, dict) and entry.get("model") == model
    if model and not same:
        routes["banter"] = model
    return routes


def _routes(configured: Mapping, region: str, options: Options) -> tuple[dict, str]:
    """The routes, detection supplying a missing `banter`; with no routes at all and
    nothing usable detected the run is offline, and the second value says why when a
    provider was found."""
    routes = _with_model(configured, options.model)
    if "banter" in routes:
        return routes, ""
    if options.relay_only:
        return {"banter": OFFLINE, **routes}, ""
    probes = options.probes
    detected = detect.detect_routes(
        env=probes.env,
        ollama_probe=probes.ollama_probe,
        aws_probe=probes.aws_probe,
        region=region,
    )
    if detected and not detected.problem:
        return {**detected.routes, **routes}, ""
    problem = detected.problem if detected else ""
    if routes:
        raise ConfigError(problem or detect.NO_PROVIDER)
    return {"banter": OFFLINE}, problem


def _require_providers(routes: Mapping, region: str) -> None:
    """Every route's provider is installed and, on Bedrock, has a region."""
    for entry in routes.values():
        model = entry if isinstance(entry, str) else entry.get("model")
        if model and model != OFFLINE:
            detect.require_extra(model)
            detect.require_region(model, region)


def _present(src: Mapping, keys: Sequence[str]) -> dict:
    return {key: src[key] for key in keys if key in src}


def _network(
    table: Mapping,
    nicks: Sequence[str],
    servers: list[dict],
    channels: tuple[str, ...],
) -> _Network:
    """Builds one network's brain and relay settings from its `[networks.<name>]` table."""
    owner_accounts = list(table.get("owner_accounts", ()))
    brain = {
        "nicks": list(nicks),
        "owner_masks": list(table.get("owner_masks", ())),
        "owner_accounts": owner_accounts,
        **_present(table, BRAIN_NETWORK_KEYS),
    }
    relay = {
        "servers": servers,
        "nicks": list(nicks),
        "ident": table.get("ident", False),
        "owner_accounts": owner_accounts,
        **_present(table, RELAY_NETWORK_KEYS),
    }
    return _Network(brain, relay, channels, table)


def _relay_networks(
    networks: Mapping[str, _Network],
    defaults: Mapping[str, str],
    persona_name: str,
    routes: Mapping[str, Route] | None,
) -> dict[str, dict]:
    """Returns relay settings per network, each with its family and disclosed realname."""
    relay_networks: dict[str, dict] = {}
    for name, network in networks.items():
        table = {**defaults, **network.table}
        # Without the models to judge `auto` by, the bot discloses.
        disclosure = "on" if routes is None else table["disclosure"]
        realname = effective_realname(
            table.get("realname", persona_name),
            disclosure,
            table["disclosure_note"],
            routes,
        )
        relay_networks[name] = {
            **network.relay,
            "family": table["family"],
            "realname": realname,
        }
    return relay_networks


def _defaults(raw: Mapping) -> dict[str, str]:
    defaults = {
        "disclosure": raw.get("disclosure", DEFAULT_DISCLOSURE),
        "disclosure_note": raw.get("disclosure_note", DEFAULT_DISCLOSURE_NOTE),
        "family": raw.get("family", DEFAULT_FAMILY),
    }
    address_family(defaults["family"])
    if defaults["disclosure"] not in DISCLOSURES:
        raise ValueError("disclosure must be 'on' or 'auto'")
    return defaults


def _parse_server(entry: str | dict) -> dict:
    server = dict(entry) if isinstance(entry, dict) else {"host": entry}
    if isinstance(entry, str):
        host, sep, raw_port = entry.rpartition(":")
        if sep and raw_port.isdigit():
            server = {"host": host, "port": int(raw_port)}
    if "port" in server and not 0 < server["port"] < 65536:
        raise ValueError(f"server {server['host']}: port must be 1-65535")
    return server


def _persona_path(
    explicit: str | Path | None, configured: str | None, base_dir: Path
) -> Path:
    """Resolves a configured relative path against `base_dir`, an explicit one as given."""
    chosen = explicit or configured
    if chosen is not None and not Path(chosen).is_absolute():
        return Path(chosen) if explicit is not None else base_dir / chosen
    return resolve_persona_path(chosen, base_dir)


def _persona(path: Path) -> Persona:
    try:
        return Persona.load(path)
    except OSError as err:
        raise ConfigError(f"persona {path}: {err.strerror}") from err


def _owner(raw: Mapping) -> dict[str, list[str]]:
    """The `[owner]` masks and accounts, as the network keys they stand for."""
    owner = raw.get("owner", {})
    found = {
        f"owner_{key}": owner[key] for key in ("masks", "accounts") if owner.get(key)
    }
    if found and len(raw.get("networks", {})) > 1:
        raise ValueError(
            "[owner] masks and accounts cannot be used with multiple networks; "
            "set owner_masks and owner_accounts per [networks.<name>]"
        )
    return found


def _file_network(
    name: str,
    table: Mapping,
    persona: Persona,
    nick: str | None,
    owner: Mapping,
) -> _Network:
    check_network(name)
    raw_servers = table.get("servers")
    if not raw_servers:
        raise ValueError(f"[networks.{name}] requires non-empty servers")
    nicks = tuple(table.get("nicks") or ())
    if nick or not nicks:
        nicks = _nicks_for(persona, nick)
    channels = tuple(_channel_names(table.get("channels", [])))
    servers = [_parse_server(s) for s in raw_servers]
    return _network({**owner, **table}, nicks, servers, channels)


def _brain_settings(raw: Mapping, db_path: str, options: Options) -> tuple[dict, str]:
    """The brain's settings with the values derived from outside the file, and why no
    model was detected."""
    aws = dict(raw.get("aws", {}))
    aws["region"] = aws.get("region") or detect.aws_region(options.probes.env)
    routes, no_model = _routes(raw.get("routes", {}), aws["region"], options)
    # The Converse proxy needs no provider library or model region on this machine.
    if not (options.relay_only or aws.get("converse_function")):
        _require_providers(routes, aws["region"])
    settings = {
        "timezone": local_timezone(),
        **_present(raw, BRAIN_KEYS),
        "routes": routes,
        "aws": aws,
        "out": raw.get("out") or default_out(db_path),
    }
    return settings, no_model


def _character(path: Path, persona: Persona, nick: str | None) -> str:
    """The name the bot goes by: `--nick` renames the packaged example, nobody's own."""
    return (nick or persona.name) if path == EXAMPLE_PERSONA else persona.name


def _resolve(raw: object, base_dir: Path, options: Options) -> RunSpec:
    schema.validate(raw)
    p_path = _persona_path(options.persona_path, raw.get("persona"), base_dir)
    persona = _persona(p_path)
    defaults = _defaults(raw)
    owner = _owner(raw)
    networks = {
        name: _file_network(name, table, persona, options.nick, owner)
        for name, table in raw.get("networks", {}).items()
    }
    db_path = options.db or raw.get("db") or DEFAULT_DB
    settings, no_model = _brain_settings(raw, db_path, options)
    brain = BrainConfig.from_dict(
        {**settings, "networks": {name: net.brain for name, net in networks.items()}}
    )
    brain = replace(brain, no_model=no_model)
    character = _character(p_path, persona, options.nick)
    unresolved = options.relay_only and brain.offline
    routes = None if unresolved else brain.routes
    relay = RelayConfig.from_dict(
        {
            "networks": _relay_networks(networks, defaults, character, routes),
            "log_group": brain.aws.log_group,
        }
    )
    channels = {name: net.channels for name, net in networks.items()}
    return RunSpec(relay, brain, p_path, db_path, channels, True, defaults)


@contextmanager
def _naming(source: str | Path | None) -> Iterator[None]:
    """Turns a rejected setting into a `ConfigError` naming the file it came from."""
    try:
        yield
    except ValueError as err:
        where = f"{source}: " if source else ""
        raise ConfigError(f"{where}{err}") from err


def _read(path: Path) -> object:
    parse = PARSERS.get(path.suffix)
    if parse is None:
        raise ValueError("config must be a .toml or .json file")
    try:
        text = path.read_text()
    except OSError as err:
        raise ValueError(err.strerror) from err
    try:
        return parse(text)
    except ValueError as err:
        raise ValueError(f"invalid {path.suffix[1:].upper()} ({err})") from err


def load(path: str | Path | None, options: Options = DEFAULTS) -> RunSpec:
    """The config at `path`; every setting has a default, so None is an empty file."""
    with _naming(path):
        if path is None:
            return _resolve({}, Path.cwd(), options)
        target = Path(path)
        return _resolve(_read(target), target.parent, options)


def _url_networks(urls: Sequence[str], fingerprint: str | None) -> dict[str, dict]:
    """The `[networks]` tables IRC URLs stand for, those of one network merged."""
    servers: dict[str, dict] = {}
    channels: dict[str, list[str]] = {}
    for url in urls:
        parsed = parse_irc_url(url)
        fp = normalize_fingerprint(fingerprint) if fingerprint else parsed.fingerprint
        server = {"host": parsed.host, "port": parsed.port, "tls": parsed.tls}
        if fp:
            server["fingerprint"] = fp
        if servers.setdefault(parsed.network, server) != server:
            raise ValueError(
                f"conflicting servers for derived network {parsed.network!r}; use camosur.toml"
            )
        known = channels.setdefault(parsed.network, [])
        known += [ch for ch in parsed.channels if ch not in known]
    return {
        name: {"servers": [server], "channels": channels[name]}
        for name, server in servers.items()
    }


def from_urls(
    urls: Sequence[str],
    options: Options = DEFAULTS,
    fingerprint: str | None = None,
) -> RunSpec:
    if not urls:
        raise ConfigError("at least one IRC URL is required")
    named = _persona_path(options.persona_path, None, Path.cwd())
    if not options.nick and named == EXAMPLE_PERSONA:
        raise ConfigError("name your bot: add --nick NICK")
    with _naming(None):
        raw = {"networks": _url_networks(urls, fingerprint)}
        return _resolve(raw, Path.cwd(), options)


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
            raise ConfigError(
                f"{names} already exist in {directory}; pass --force to overwrite"
            )

    config_path.write_text(EXAMPLE_CONFIG.read_text())
    persona_path.write_text(EXAMPLE_PERSONA.read_text())
    return config_path, persona_path
