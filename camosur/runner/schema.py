"""The keys of a config file and the type of each."""

import math
from collections.abc import Callable, Iterator, Mapping
from dataclasses import fields
from typing import NamedTuple

from camosur.brain.config import Aws, Budget, CatchUp, Pages, Reflection, Review, Slap
from camosur.shared.config import ConfigError


class Kind(NamedTuple):
    noun: str
    accepts: Callable[[object], bool]


def _integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: object) -> bool:
    return _integer(value) or (isinstance(value, float) and math.isfinite(value))


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


STRING = Kind("a string", lambda value: isinstance(value, str))
BOOLEAN = Kind("a boolean", lambda value: isinstance(value, bool))
INTEGER = Kind("an integer", _integer)
NUMBER = Kind("a number", _number)
STRINGS = Kind("an array of strings", _strings)
LEVEL = Kind("a number or a level name", lambda v: _integer(v) or isinstance(v, str))
ARRAY = Kind("an array", lambda value: isinstance(value, list))
TABLE = Kind("a table", lambda value: isinstance(value, dict))

_BY_TYPE = {str: STRING, int: INTEGER, float: NUMBER}


def _fields(cls: type, **overrides: Kind) -> dict[str, Kind]:
    return {field.name: _BY_TYPE[field.type] for field in fields(cls)} | overrides


# Set at the top level, and per network to override it.
SHARED = {
    "disclosure": STRING,
    "disclosure_note": STRING,
    "family": STRING,
    "ignore_prefixes": STRINGS,
    "default_chattiness": LEVEL,
    "link_titles": BOOLEAN,
    "calendars": STRINGS,
}
TOP = {"persona": STRING, "db": STRING, "out": STRING, "timezone": STRING, **SHARED}
SECTIONS = {
    "pages": _fields(Pages),
    "owner": {"handle": STRING, "masks": STRINGS, "accounts": STRINGS},
    "budget": _fields(Budget),
    "catchup": _fields(CatchUp),
    "slap": _fields(Slap),
    "reflection": _fields(Reflection),
    "review": _fields(Review, chattiness_floor=LEVEL, chattiness_ceiling=LEVEL),
    "aws": _fields(Aws),
}
NETWORK = {
    "servers": ARRAY,
    "channels": STRINGS,
    "nicks": STRINGS,
    "realname": STRING,
    "owner_masks": STRINGS,
    "owner_accounts": STRINGS,
    "ident": BOOLEAN,
    "botlist": BOOLEAN,
    "maintainer": STRING,
    "description": STRING,
    "botlist_commands": STRINGS,
    "sasl_username": STRING,
    "sasl_password_env": STRING,
    "supervised": BOOLEAN,
    **SHARED,
}
SERVER = {"host": STRING, "port": INTEGER, "tls": BOOLEAN, "fingerprint": STRING}
ROUTE = {
    "model": STRING,
    "input_usd_per_mtok": NUMBER,
    "output_usd_per_mtok": NUMBER,
    "max_context_tokens": INTEGER,
}


def _table(label: str, table: Mapping, known: Mapping[str, Kind]) -> Iterator[str]:
    for key, value in table.items():
        if key not in known:
            yield f"{label}{': ' if label else ''}unknown key {key!r}"
        elif not known[key].accepts(value):
            yield f"{label}{' ' if label else ''}{key} must be {known[key].noun}"


def _server(network: str, entry: object) -> Iterator[str]:
    if isinstance(entry, dict):
        yield from _table(f"[{network}] server", entry, SERVER)
        if "host" not in entry:
            yield f"[{network}] server entry missing 'host'"
    elif not isinstance(entry, str):
        yield f"[{network}] server entry must be a string or a table"


def _network(name: str, table: object) -> Iterator[str]:
    label = f"networks.{name}"
    if not isinstance(table, dict):
        yield f"[{label}] must be a table"
        return
    if "sasl_password" in table:
        yield f"[{label}] must not contain sasl_password; set sasl_password_env"
    rest = {key: value for key, value in table.items() if key != "sasl_password"}
    yield from _table(f"[{label}]", rest, NETWORK)
    servers = table.get("servers")
    for entry in servers if isinstance(servers, list) else ():
        yield from _server(label, entry)


def _route(name: str, entry: object) -> Iterator[str]:
    if isinstance(entry, dict):
        yield from _table(f"[routes.{name}]", entry, ROUTE)
    elif not isinstance(entry, str):
        yield f"[routes.{name}] must be a model string or a table"


def _problems(raw: Mapping) -> Iterator[str]:
    tables = dict.fromkeys((*SECTIONS, "networks", "routes"), TABLE)
    yield from _table("", raw, TOP | tables)
    for name, known in SECTIONS.items():
        if isinstance(raw.get(name), dict):
            yield from _table(f"[{name}]", raw[name], known)
    for key, check in (("networks", _network), ("routes", _route)):
        entries = raw.get(key)
        for name, entry in entries.items() if isinstance(entries, dict) else ():
            yield from check(name, entry)


def validate(raw: object) -> None:
    """Rejects an unknown key or a wrongly typed value, listing every one."""
    if not isinstance(raw, dict):
        raise ConfigError("config must be a table")
    if problems := list(_problems(raw)):
        joined = "\n  - ".join(problems)
        raise ConfigError(f"invalid config:\n  - {joined}")
