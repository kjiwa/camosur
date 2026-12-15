"""Relay configuration and timing."""

import os
import re
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field

from camosur import irc
from camosur.shared.config import ConfigError
from camosur.shared.keys import check_network
from camosur.shared.version import package_version

FINGERPRINT = re.compile(r"[0-9a-f]{64}")
ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
FAMILIES = {
    "inet": socket.AF_INET,
    "inet6": socket.AF_INET6,
    "any": socket.AF_UNSPEC,
}


def default_sasl_password_env(network: str) -> str:
    return f"CAMOSUR_SASL_PASSWORD_{network.upper().replace('-', '_')}"


def default_port(tls: bool) -> int:
    return irc.PORT if tls else irc.PLAIN_PORT


def normalize_fingerprint(value: str) -> str:
    normalized = value.replace(":", "").lower()
    if not FINGERPRINT.fullmatch(normalized):
        raise ValueError("fingerprint must be 64 hex characters")
    return normalized


def address_family(value: str) -> socket.AddressFamily:
    if value not in FAMILIES:
        raise ValueError("family must be inet, inet6, or any")
    return FAMILIES[value]


def _ascii(value: str, label: str) -> str:
    if not value.isascii():
        raise ValueError(f"{label} must be ASCII")
    return value


def _sasl(name: str, raw: dict, servers: list[dict]) -> tuple[str, str]:
    """The validated SASL username and password variable name, both empty without SASL."""
    username = _ascii(str(raw.get("sasl_username") or "").strip(), "sasl_username")
    if username and any(not server.get("tls", True) for server in servers):
        raise ValueError(f"network {name!r}: sasl_username requires TLS on all servers")
    raw_env = str(raw.get("sasl_password_env") or "").strip()
    if raw_env and not username:
        raise ValueError(f"network {name!r}: sasl_password_env requires sasl_username")
    password_env = raw_env or (default_sasl_password_env(name) if username else "")
    if password_env and not ENV_NAME.fullmatch(password_env):
        raise ValueError(
            f"network {name!r}: invalid sasl_password_env {password_env!r}"
        )
    return username, password_env


@dataclass(frozen=True)
class NetworkConfig:
    name: str
    servers: tuple[str, ...]
    nicks: tuple[str, ...]
    realname: str
    family: socket.AddressFamily
    ident: bool
    fingerprints: dict[str, str] = field(default_factory=dict)
    ports: dict[str, int] = field(default_factory=dict)
    tls: dict[str, bool] = field(default_factory=dict)
    botlist: bool = False
    maintainer: str = ""
    description: str = ""
    botlist_commands: tuple[str, ...] | None = None
    sasl_username: str = ""
    sasl_password_env: str = ""
    supervised: bool = False
    owner_accounts: tuple[str, ...] = ()

    def uses_tls(self, host: str) -> bool:
        return self.tls.get(host, True)

    def port(self, host: str) -> int:
        return self.ports.get(host, default_port(self.uses_tls(host)))

    def sasl_credentials(
        self, env: Mapping[str, str] | None = None
    ) -> irc.SaslPlain | None:
        if not self.sasl_username:
            return None
        source = os.environ if env is None else env
        password = source.get(self.sasl_password_env, "")
        if not password:
            raise ConfigError(
                f"network {self.name!r} SASL password missing in env {self.sasl_password_env}"
            )
        return irc.SaslPlain(self.sasl_username, password)

    @classmethod
    def from_dict(cls, name: str, raw: dict) -> "NetworkConfig":
        if "sasl_password" in raw:
            raise ValueError(
                f"network {name!r}: sasl_password must not be in config; use sasl_password_env"
            )
        servers = raw["servers"]
        if not servers:
            raise ValueError(f"network {name!r} servers must not be empty")
        nicks = tuple(raw["nicks"])
        if not nicks:
            raise ValueError(f"network {name!r} nicks must not be empty")
        botlist = bool(raw.get("botlist", False))
        maintainer = _ascii(str(raw.get("maintainer") or "").strip(), "maintainer")
        description = _ascii(str(raw.get("description") or "").strip(), "description")
        raw_cmds = raw.get("botlist_commands")
        commands = (
            tuple(_ascii(str(cmd).strip(), "botlist_commands") for cmd in raw_cmds)
            if raw_cmds is not None
            else None
        )
        if botlist and not maintainer:
            raise ValueError(f"network {name!r} botlist requires maintainer")
        sasl_username, sasl_password_env = _sasl(name, raw, servers)
        supervised = bool(raw.get("supervised", False))
        owner_accounts = tuple(raw.get("owner_accounts", ()))
        if supervised and not owner_accounts:
            raise ValueError(f"network {name!r}: supervised requires owner_accounts")
        return cls(
            name=check_network(name),
            servers=tuple(server["host"] for server in servers),
            nicks=nicks,
            realname=raw["realname"],
            family=address_family(raw["family"]),
            ident=bool(raw["ident"]),
            fingerprints={
                server["host"]: normalize_fingerprint(server["fingerprint"])
                for server in servers
                if server.get("fingerprint")
            },
            ports={
                server["host"]: int(server["port"])
                for server in servers
                if server.get("port") is not None
            },
            tls={
                server["host"]: bool(server["tls"])
                for server in servers
                if "tls" in server
            },
            botlist=botlist,
            maintainer=maintainer,
            description=description,
            botlist_commands=commands,
            sasl_username=sasl_username,
            sasl_password_env=sasl_password_env,
            supervised=supervised,
            owner_accounts=owner_accounts,
        )


@dataclass(frozen=True)
class Config:
    networks: dict[str, NetworkConfig]
    version: str = field(default_factory=package_version)
    log_group: str = ""

    @property
    def ident(self) -> bool:
        return any(net.ident for net in self.networks.values())

    @classmethod
    def from_dict(cls, raw: dict) -> "Config":
        return cls(
            networks={
                check_network(name): NetworkConfig.from_dict(name, net)
                for name, net in raw.get("networks", {}).items()
            },
            log_group=raw.get("log_group", ""),
        )


def ident_username(net: NetworkConfig) -> str:
    alnum = "".join(ch for ch in net.nicks[0] if ch.isalnum())
    return alnum or "relay"


@dataclass(frozen=True)
class Timing:
    outbox: float = 2.0
    reconcile: float = 60.0
    metric: float = 60.0
    metric_offset: float = 5.0
    connect_timeout: float = 20.0
    backoff_min: float = 5.0
    backoff_max: float = 300.0
    stable: float = 300.0
    ctcp_store_interval: float = 3.0
    ctcp_store_burst: int = 20
    botlist_interval: float = 5.0
    ident_read: float = 10.0
