"""Wiring: the config, persona, store, randomness, Bedrock client and outbound callbacks."""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from camosur.brain import llm
from camosur.brain.config import Config
from camosur.brain.persona import Persona
from camosur.brain.store import Store

if TYPE_CHECKING:
    from camosur.brain.weather.client import Conditions, Location

EXAMPLE_PERSONA = Path(__file__).parent / "persona.example.toml"


def no_reviews(after: str) -> list[dict]:
    """The source of a deployment without an `out`."""
    return []


def no_history() -> list[dict]:
    """The history of a deployment without an `out`."""
    return []


def no_answers() -> list[tuple[str, object]]:
    """The answers of a deployment without an `out`."""
    return []


def ignore(*args) -> None:
    """The callback of a deployment that has nowhere to send the metric or the page."""


@dataclass
class App:
    config: Config
    persona: Persona
    store: Store
    rng: random.Random
    spend_today: Callable[[float], None] = ignore
    publish_status: Callable[[dict], None] = ignore
    publish_map: Callable[[str, dict[str, tuple[bytes, str]]], None] = ignore
    weather_proxy: Callable[[dict], dict] | None = None
    fetch_reviews: Callable[[str], list[dict]] = no_reviews
    fetch_history: Callable[[], list[dict]] = no_history
    publish_review: Callable[[str, str, tuple[str, ...]], None] = ignore
    fetch_answers: Callable[[], list[tuple[str, object]]] = no_answers
    drop_answer: Callable[[str], None] = ignore
    claim_failures: dict[tuple[str, str], float] = field(default_factory=dict)
    # (network, handle) of everyone told, this run, that there is no model.
    told_offline: set[tuple[str, str]] = field(default_factory=set)
    # Core does not import `camosur.brain.chat`; the value is its `LinkTitle | None`.
    title_cache: dict[str, tuple[float, object]] = field(default_factory=dict)
    geocode_cache: "dict[str, tuple[float, Location | None]]" = field(
        default_factory=dict
    )
    forecast_cache: "dict[tuple[float, float], tuple[float, Conditions]]" = field(
        default_factory=dict
    )


def build(
    config: Config,
    store: Store,
    chat_model,
    spend_today: Callable[[float], None] = ignore,
    publish_status: Callable[[dict], None] = ignore,
    persona_path: str | Path | None = None,
    publish_map: Callable[[str, dict[str, tuple[bytes, str]]], None] = ignore,
    weather_proxy: Callable[[dict], dict] | None = None,
    fetch_reviews: Callable[[str], list[dict]] = no_reviews,
    fetch_history: Callable[[], list[dict]] = no_history,
    publish_review: Callable[[str, str, tuple[str, ...]], None] = ignore,
    fetch_answers: Callable[[], list[tuple[str, object]]] = no_answers,
    drop_answer: Callable[[str], None] = ignore,
) -> App:
    llm.use(chat_model)
    target = Path(persona_path) if persona_path is not None else EXAMPLE_PERSONA
    persona = Persona.load(target)
    return App(
        config,
        persona,
        store,
        random.Random(),
        spend_today,
        publish_status,
        publish_map,
        weather_proxy,
        fetch_reviews,
        fetch_history,
        publish_review,
        fetch_answers,
        drop_answer,
    )
