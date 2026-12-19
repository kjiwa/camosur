"""The brain's settings. `camosur.runner.schema` has checked keys and types; values are checked here."""

import re
from dataclasses import dataclass, field, replace
from datetime import time
from ipaddress import ip_address
from typing import NamedTuple
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from camosur.brain import pricing
from camosur.brain.calendar import parse_calendars
from camosur.brain.llm import OFFLINE, split_model
from camosur.shared.config import s3_target
from camosur.shared.keys import check_network
from camosur.shared.version import package_version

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


class RouteShape(NamedTuple):
    """What a route is for; `fallback` routes use `banter`'s model when unset."""

    speaks: bool
    max_output_tokens: int
    fallback: bool = False


ROUTE_SHAPES = {
    "banter": RouteShape(True, 300),
    # Guard eval cases peak near 18 output tokens on us.amazon.nova-lite-v1:0.
    "guard": RouteShape(False, 30, fallback=True),
    "reflection": RouteShape(False, 4000, fallback=True),
    "review": RouteShape(False, 600),
}
DEFAULT_IGNORE_PREFIXES: tuple[str, ...] = ("!", ".")
DEFAULT_LINK_TITLES = True
# The context Ollama is started with (README), which a prompt must fit.
OLLAMA_CONTEXT_TOKENS = 8192
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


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


def _load_route(name: str, shapes: dict[str, RouteShape], raw: str | dict) -> Route:
    shape = shapes.get(name)
    if shape is None:
        raise ValueError(f"routes: unknown route {name!r}")
    entry = {"model": raw} if isinstance(raw, str) else raw
    model_id = entry.get("model")
    if not model_id:
        raise ValueError(f"route {name} needs a model")
    provider, _ = split_model(model_id)
    max_context = entry.get("max_context_tokens")
    if max_context is None and provider == "ollama":
        max_context = OLLAMA_CONTEXT_TOKENS
    if max_context is not None and max_context <= 0:
        raise ValueError(f"route {name} max_context_tokens must be a positive integer")
    prices = (entry.get("input_usd_per_mtok"), entry.get("output_usd_per_mtok"))
    if model_id == OFFLINE:
        prices = (0.0, 0.0)
    if None in prices:
        resolved = pricing.prices_for(model_id)
        if resolved is None:
            raise ValueError(
                f"route {name} missing prices and {model_id} is not in genai-prices"
            )
        prices = tuple(
            known if given is None else given
            for given, known in zip(prices, resolved, strict=True)
        )
    return Route(model_id, shape.speaks, shape.max_output_tokens, *prices, max_context)


def _load_routes(raw: dict) -> dict[str, Route]:
    if "banter" not in raw:
        raise ValueError("routes.banter is required")
    from camosur.brain.activities import route_shapes

    shapes = route_shapes()
    fallbacks = {
        name: raw["banter"] for name, shape in shapes.items() if shape.fallback
    }
    return {
        name: _load_route(name, shapes, entry)
        for name, entry in (fallbacks | raw).items()
    }


@dataclass(frozen=True)
class Budget:
    usd_per_day: float = 1.0
    usd_per_month: float = 10.0
    soft_ratio: float = 0.8
    lines_per_hour: int = 30


def _load_budget(raw: dict) -> Budget:
    budget = Budget(**raw.get("budget", {}))
    for key, value in vars(budget).items():
        if value < 0:
            raise ValueError(f"budget.{key} must not be negative")
    return budget


@dataclass(frozen=True)
class CatchUp:
    age_half_life_hours: float = 12.0
    lines_half_life: float = 14.0


def _load_catchup(raw: dict) -> CatchUp:
    catchup = CatchUp(**raw.get("catchup", {}))
    for key, value in vars(catchup).items():
        if value <= 0:
            raise ValueError(f"catchup.{key} must be positive")
    return catchup


@dataclass(frozen=True)
class Slap:
    trout_chance: float = 0.15
    cooldown_seconds: int = 15


def _load_slap(raw: dict) -> Slap:
    slap = Slap(**raw.get("slap", {}))
    if not 0.0 <= slap.trout_chance <= 1.0:
        raise ValueError("slap.trout_chance must be a number between 0.0 and 1.0")
    if slap.cooldown_seconds < 0:
        raise ValueError("slap.cooldown_seconds must be a non-negative integer")
    return slap


@dataclass(frozen=True)
class Reflection:
    at: str = "04:30"
    lookback_hours: float = 26.0
    max_events: int = 1500

    @property
    def at_time(self) -> time:
        hour, _, minute = self.at.partition(":")
        return time(int(hour), int(minute))


def _load_reflection(raw: dict) -> Reflection:
    reflection = Reflection(**raw.get("reflection", {}))
    if not TIME_RE.fullmatch(reflection.at):
        raise ValueError("reflection.at must be HH:MM in 24-hour time")
    if reflection.lookback_hours <= 0:
        raise ValueError("reflection.lookback_hours must be positive")
    if reflection.max_events <= 0:
        raise ValueError("reflection.max_events must be a positive integer")
    return reflection


@dataclass(frozen=True)
class Review:
    """Operator knobs of the review job."""

    # Owner answers asked for per day.
    checks_per_day: int = 3
    # Agreement with the owner at which a property's yes verdicts save themselves.
    trust: float = 0.9
    # Judge calls per run, a cost cap.
    max_calls: int = 30
    # Judge calls per minute, under the model provider's quota.
    requests_per_minute: int = 10
    # The lowest level the review may tune a channel to.
    chattiness_floor: int = _CHATTINESS_BY_NAME["quiet"]
    # The highest level the review may tune a channel to.
    chattiness_ceiling: int = _CHATTINESS_BY_NAME["lively"]


def _load_review(raw: dict) -> Review:
    section = dict(raw.get("review", {}))
    for key in ("chattiness_floor", "chattiness_ceiling"):
        section[key] = _review_level(section, key, getattr(Review, key))
    review = Review(**section)
    if review.checks_per_day < 0:
        raise ValueError("review.checks_per_day must be a non-negative integer")
    if not 0.0 < review.trust <= 1.0:
        raise ValueError("review.trust must be a number above 0.0 and at most 1.0")
    for key in ("max_calls", "requests_per_minute"):
        if getattr(review, key) <= 0:
            raise ValueError(f"review.{key} must be a positive integer")
    if review.chattiness_floor > review.chattiness_ceiling:
        raise ValueError("review.chattiness_floor must not exceed chattiness_ceiling")
    return review


def _review_level(section: dict, key: str, default: int) -> int:
    try:
        return parse_chattiness(section.get(key, default))
    except ValueError:
        names = ", ".join(CHATTINESS_NAMES)
        raise ValueError(f"review.{key} must be one of {names}") from None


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
class Pages:
    """Where the owner's pages are linked from, served on and signed with."""

    url: str = ""
    listen: str = "127.0.0.1:8000"
    key: str = ""

    @property
    def parameter(self) -> str:
        """The SSM parameter holding the signing key, empty without one."""
        return self.key.removeprefix("ssm:")


def _check_pages(pages: Pages) -> None:
    host, _, port = pages.listen.rpartition(":")
    if not (host and port.isdigit() and 0 < int(port) < 65536):
        raise ValueError("pages.listen must be HOST:PORT")
    if pages.key and not (pages.key.startswith("ssm:") and pages.parameter):
        raise ValueError("pages.key must be ssm:<parameter name>")
    if pages.url and urlsplit(pages.url).scheme not in ("http", "https"):
        raise ValueError("pages.url must be an http:// or https:// URL")


def _is_wildcard(host: str) -> bool:
    """True for an address that means every interface, which no link can name."""
    try:
        return ip_address(host.strip("[]")).is_unspecified
    except ValueError:
        return False


def _load_pages(raw: dict, out: str) -> Pages:
    """`[pages]`, its url derived from `listen` when `out` is a directory."""
    pages = Pages(**raw.get("pages", {}))
    _check_pages(pages)
    if pages.url:
        return replace(pages, url=pages.url.rstrip("/"))
    if s3_target(out):
        raise ValueError("pages.url is required when out is s3://")
    if out and _is_wildcard(pages.listen.rpartition(":")[0]):
        raise ValueError(
            f"pages.url is required when pages.listen is {pages.listen}: "
            "set it to the address people open"
        )
    return replace(pages, url=f"http://{pages.listen}" if out else "")


def _load_out(raw: dict) -> str:
    out = raw.get("out", "")
    if "://" in out and not s3_target(out):
        raise ValueError("out must be a directory or s3://bucket/prefix")
    return out


@dataclass(frozen=True)
class Aws:
    region: str = ""
    converse_function: str = ""
    weather_function: str = ""
    log_group: str = ""


def _load_aws(raw: dict) -> Aws:
    aws = Aws(**raw.get("aws", {}))
    if (aws.converse_function or aws.weather_function) and not aws.region:
        raise ValueError("aws.region is required with a Lambda function")
    return aws


def _load_timezone(raw: dict) -> str:
    name = raw.get("timezone", "UTC")
    try:
        ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        raise ValueError(f"unknown timezone {name!r}") from None
    return name


def _load_ignore_prefixes(raw: dict, label: str) -> tuple[str, ...] | None:
    if "ignore_prefixes" not in raw or raw["ignore_prefixes"] is None:
        return None
    out: list[str] = []
    for i, item in enumerate(raw["ignore_prefixes"]):
        if not item or item.isspace() or not item.isascii():
            raise ValueError(
                f"{label} ignore_prefixes[{i}] must be a non-empty ASCII string"
            )
        out.append(item)
    return tuple(dict.fromkeys(out))


def _load_calendars(raw: dict, label: str) -> tuple[str, ...] | None:
    if "calendars" not in raw or raw["calendars"] is None:
        return None
    try:
        return parse_calendars(raw["calendars"])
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
            link_titles=raw.get("link_titles"),
            calendars=_load_calendars(raw, f"network {name!r}"),
        )


@dataclass(frozen=True)
class Config:
    timezone: str
    owner_handle: str
    networks: dict[str, NetworkConfig]
    routes: dict[str, Route]
    budget: Budget
    aws: Aws = field(default_factory=Aws)
    # A directory or `s3://bucket/prefix`; empty publishes nothing.
    out: str = ""
    pages: Pages = field(default_factory=Pages)
    version: str = field(default_factory=package_version)
    catchup: CatchUp = field(default_factory=CatchUp)
    ignore_prefixes: tuple[str, ...] = DEFAULT_IGNORE_PREFIXES
    slap: Slap = field(default_factory=Slap)
    reflection: Reflection = field(default_factory=Reflection)
    review: Review = field(default_factory=Review)
    default_chattiness: int = DEFAULT_CHATTINESS
    link_titles: bool = DEFAULT_LINK_TITLES
    calendars: tuple[str, ...] = ()
    # Why no model was detected, when there is more to say than that none is configured.
    no_model: str = ""
    # Why the run could not bind `[pages] listen`, empty otherwise: no link may point there.
    pages_down: str = ""

    @property
    def offline(self) -> bool:
        """True without a language model."""
        banter = self.routes.get("banter")
        return banter is not None and banter.model_id == OFFLINE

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
        ignore_prefixes = _load_ignore_prefixes(raw, "top level")
        default_chattiness = _load_chattiness(raw, "top level")
        calendars = _load_calendars(raw, "top level")
        out = _load_out(raw)
        return cls(
            timezone=_load_timezone(raw),
            owner_handle=(raw.get("owner", {}).get("handle") or "owner").lower(),
            networks={
                check_network(name): NetworkConfig.from_dict(name, net)
                for name, net in raw.get("networks", {}).items()
            },
            routes=_load_routes(raw.get("routes", {})),
            budget=_load_budget(raw),
            aws=_load_aws(raw),
            out=out,
            pages=_load_pages(raw, out),
            catchup=_load_catchup(raw),
            ignore_prefixes=(
                DEFAULT_IGNORE_PREFIXES if ignore_prefixes is None else ignore_prefixes
            ),
            slap=_load_slap(raw),
            reflection=_load_reflection(raw),
            review=_load_review(raw),
            default_chattiness=(
                DEFAULT_CHATTINESS if default_chattiness is None else default_chattiness
            ),
            link_titles=raw.get("link_titles", DEFAULT_LINK_TITLES),
            calendars=() if calendars is None else calendars,
        )
