import sys

import pytest

from camosur.brain import pricing


def test_prices_for_resolves_bedrock_and_direct_providers():
    assert pricing.prices_for("us.amazon.nova-pro-v1:0") == pytest.approx((0.8, 3.2))
    assert pricing.prices_for("bedrock:us.amazon.nova-lite-v1:0") == pytest.approx(
        (0.06, 0.24)
    )
    assert pricing.prices_for("anthropic:claude-haiku-4-5") == pytest.approx((1.0, 5.0))
    assert pricing.prices_for("openai:gpt-4o-mini") == pytest.approx((0.15, 0.6))
    assert pricing.prices_for("ollama:llama3.2:3b") == (0.0, 0.0)


def test_prices_for_returns_none_when_unknown_or_missing(monkeypatch):
    assert pricing.prices_for("bedrock:unknown.nonexistent-model-v1:0") is None
    monkeypatch.setitem(sys.modules, "genai_prices", None)
    assert pricing.prices_for("anthropic:claude-haiku-4-5") is None


def test_chained_price_source_prefers_explicit_then_fallback():
    overrides = pricing.ExplicitPrices({"us.amazon.nova-pro-v1:0": (9.0, 18.0)})
    chain = pricing.ChainedPriceSource((overrides, pricing.GenaiPrices()))

    assert chain.price_for("us.amazon.nova-pro-v1:0") == (9.0, 18.0)
    assert chain.price_for("us.amazon.nova-lite-v1:0") == pytest.approx((0.06, 0.24))
    assert pricing.prices_for(
        "us.amazon.nova-pro-v1:0", sources=(overrides, pricing.GenaiPrices())
    ) == (9.0, 18.0)
    assert chain.price_for("bedrock:unknown.nonexistent-model-v1:0") is None
