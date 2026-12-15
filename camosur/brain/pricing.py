"""Model token price lookup via pluggable `PriceSource` providers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from camosur.brain.llm import split_model

PROVIDER_ALIASES = {
    "openai-chat": "openai",
    "google-cloud": "google",
}


class PriceSource(Protocol):
    def price_for(self, model_id: str) -> tuple[float, float] | None: ...


class ExplicitPrices:
    """Operator-supplied `(input_usd_per_mtok, output_usd_per_mtok)` overrides."""

    def __init__(self, prices: Mapping[str, tuple[float, float]]) -> None:
        self._prices = dict(prices)

    def price_for(self, model_id: str) -> tuple[float, float] | None:
        return self._prices.get(model_id)


class GenaiPrices:
    """Offline token price lookup backed by `genai-prices` (with `ollama` at zero cost)."""

    def price_for(self, model_id: str) -> tuple[float, float] | None:
        provider, name = split_model(model_id)
        if provider == "ollama":
            return (0.0, 0.0)
        try:
            from genai_prices import Usage, calc_price
        except ImportError:
            return None
        provider_id = PROVIDER_ALIASES.get(provider, provider)
        try:
            calc = calc_price(
                Usage(input_tokens=1_000_000, output_tokens=1_000_000),
                model_ref=name,
                provider_id=provider_id,
            )
        except LookupError:
            return None
        return (float(calc.input_price), float(calc.output_price))


class ChainedPriceSource:
    """Queries `sources` in order and returns the first non-None price."""

    def __init__(self, sources: Sequence[PriceSource]) -> None:
        self._sources = tuple(sources)

    def price_for(self, model_id: str) -> tuple[float, float] | None:
        for source in self._sources:
            found = source.price_for(model_id)
            if found is not None:
                return found
        return None


DEFAULT_SOURCE = GenaiPrices()


def prices_for(
    model_id: str, sources: Sequence[PriceSource] | None = None
) -> tuple[float, float] | None:
    """`(input_usd_per_mtok, output_usd_per_mtok)` from `sources` (or `DEFAULT_SOURCE`), or None."""
    source: PriceSource = (
        ChainedPriceSource(sources) if sources is not None else DEFAULT_SOURCE
    )
    return source.price_for(model_id)
