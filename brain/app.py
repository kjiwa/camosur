"""Wiring: the config, persona, store, randomness, Bedrock client and outbound callbacks."""

import random
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from brain import llm
from brain.config import Config
from brain.persona import Persona
from brain.store import Store

EXAMPLE_PERSONA = Path(__file__).parent / "persona.example.toml"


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


def build(
    config: Config,
    store: Store,
    chat_model,
    spend_today: Callable[[float], None] = ignore,
    publish_status: Callable[[dict], None] = ignore,
    persona_path: str | Path | None = None,
    publish_map: Callable[[str, dict[str, tuple[bytes, str]]], None] = ignore,
    weather_proxy: Callable[[dict], dict] | None = None,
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
    )
