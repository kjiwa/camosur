import json

from camosur.brain.evals import models


def summary(model_id, name, provider, types, status="ACTIVE"):
    return {
        "modelId": model_id,
        "modelName": name,
        "providerName": provider,
        "inferenceTypesSupported": types,
        "modelLifecycle": {"status": status},
    }


SUMMARIES = [
    summary("amazon.nova-micro-v1:0", "Nova Micro", "Amazon", ["INFERENCE_PROFILE"]),
    summary("openai.gpt-oss-20b-1:0", "gpt-oss-20b", "OpenAI", ["ON_DEMAND"]),
    summary("old.model-v1:0", "Old", "Old", ["ON_DEMAND"], status="LEGACY"),
    summary(
        "anthropic.claude-haiku-5-5",
        "Claude Haiku 5.5",
        "Anthropic",
        ["INFERENCE_PROFILE"],
    ),
]
PROFILES = [
    "us.amazon.nova-micro-v1:0",
    "us.anthropic.claude-haiku-5-5",
    "global.anthropic.claude-haiku-5-5",
    "us.stability.stable-image-v1:0",
]


class FakeBedrock:
    def __init__(self, pages=None):
        self.pages = pages or [[{"inferenceProfileId": p} for p in PROFILES]]
        self.profile_calls = []

    def list_foundation_models(self, **kwargs):
        assert kwargs == {"byOutputModality": "TEXT"}
        return {"modelSummaries": SUMMARIES}

    def list_inference_profiles(self, **kwargs):
        self.profile_calls.append(kwargs)
        index = len(self.profile_calls) - 1
        page = {"inferenceProfileSummaries": self.pages[index]}
        if index + 1 < len(self.pages):
            page["nextToken"] = str(index + 1)
        return page


def product(usagetype, unit, usd, model=None, feature="On-demand Inference"):
    attrs = {"usagetype": usagetype, "feature": feature}
    if model:
        attrs["model"] = model
    return json.dumps(
        {
            "product": {"attributes": attrs},
            "terms": {
                "OnDemand": {
                    "t": {
                        "priceDimensions": {
                            "d": {"unit": unit, "pricePerUnit": {"USD": usd}}
                        }
                    }
                }
            },
        }
    )


PRICE_LIST = {
    "AmazonBedrock": [
        product(
            "USW2-NovaMicro-input-tokens", "1K tokens", "0.0000350000", "Nova Micro"
        ),
        product(
            "USW2-NovaMicro-output-tokens", "1K tokens", "0.0001400000", "Nova Micro"
        ),
        product(
            "USW2-NovaMicro-input-tokens-batch",
            "1K tokens",
            "0.0000175000",
            "Nova Micro",
            "Batch Inference",
        ),
        product(
            "USW2-openai.gpt-oss-20b-mantle-input-tokens-standard",
            "1K tokens",
            "0.0000700000",
            "gpt-oss-20b",
            None,
        ),
        product(
            "USW2-openai.gpt-oss-20b-mantle-output-tokens-priority",
            "1K tokens",
            "0.0009000000",
            "gpt-oss-20b",
            None,
        ),
        product(
            "USW2-openai.gpt-oss-20b-mantle-output-tokens-standard",
            "1K tokens",
            "0.0003000000",
            "gpt-oss-20b",
            None,
        ),
        product("USW2-Unnamed-input-tokens", "1K tokens", "0.0010000000"),
        product("USW2_input_tokens_global_standard-Units", "1M tokens", "1.0"),
    ],
    "AmazonBedrockFoundationModels": [
        product(
            "USW2-MP:USW2_input_tokens_standard-Units",
            "1M tokens",
            "0.1100000000",
            "Claude Haiku 5.5",
        ),
        product(
            "USW2-MP:USW2_output_tokens_standard-Units",
            "1M tokens",
            "0.5500000000",
            "Claude Haiku 5.5",
        ),
        product(
            "USW2-MP:USW2_input_tokens_global_standard-Units",
            "1M tokens",
            "0.1000000000",
            "Claude Haiku 5.5",
        ),
        product(
            "USW2-MP:USW2_output_tokens_global_standard-Units",
            "1M tokens",
            "0.5000000000",
            "Claude Haiku 5.5",
        ),
        product(
            "USW2-MP:USW2_output_tokens_long_ctx_standard-Units",
            "1M tokens",
            "2.7500000000",
            "Claude Haiku 5.5",
        ),
        product(
            "USW2-MP:USW2_cache_read_tokens_global_standard-Units",
            "1M tokens",
            "0.0100000000",
            "Claude Haiku 5.5",
        ),
    ],
}


class FakePricing:
    def __init__(self, lists=PRICE_LIST):
        self.lists = lists
        self.calls = []

    def get_paginator(self, name):
        assert name == "get_products"
        return self

    def paginate(self, ServiceCode, Filters):
        self.calls.append((ServiceCode, Filters))
        half = len(self.lists[ServiceCode]) // 2
        return [
            {"PriceList": self.lists[ServiceCode][:half]},
            {"PriceList": self.lists[ServiceCode][half:]},
        ]


def test_catalogue_keeps_active_invocable_models_and_text_profiles():
    ids = [m.id for m in models.catalogue(FakeBedrock())]

    assert ids == [
        "global.anthropic.claude-haiku-5-5",
        "openai.gpt-oss-20b-1:0",
        "us.amazon.nova-micro-v1:0",
        "us.anthropic.claude-haiku-5-5",
    ]


def test_catalogue_follows_profile_pages():
    pages = [
        [{"inferenceProfileId": "us.amazon.nova-micro-v1:0"}],
        [{"inferenceProfileId": "us.anthropic.claude-haiku-5-5"}],
    ]
    bedrock = FakeBedrock(pages)

    ids = [m.id for m in models.catalogue(bedrock)]

    assert "us.anthropic.claude-haiku-5-5" in ids
    assert bedrock.profile_calls == [
        {"typeEquals": "SYSTEM_DEFINED"},
        {"typeEquals": "SYSTEM_DEFINED", "nextToken": "1"},
    ]


def test_prices_normalize_units_and_skip_other_rows():
    table = models.prices(FakePricing())

    assert table[("novamicro", "regional")] == {"input": 0.035, "output": 0.14}
    assert table[("openaigptoss20b", "regional")] == {"input": 0.07, "output": 0.3}
    haiku = table[("claudehaiku55", "regional")]
    assert haiku == {"input": 0.11, "output": 0.55}
    assert table[("claudehaiku55", "global")] == {"input": 0.1, "output": 0.5}


def test_prices_request_us_west_2_for_both_services():
    pricing = FakePricing()

    models.prices(pricing)

    assert [c[0] for c in pricing.calls] == list(models.PRICING_SERVICES)
    assert all(c[1][0]["Value"] == "us-west-2" for c in pricing.calls)


def test_price_of_matches_scope_by_id_prefix():
    table = models.prices(FakePricing())
    by_id = {m.id: m for m in models.catalogue(FakeBedrock())}

    assert models.price_of(table, by_id["us.anthropic.claude-haiku-5-5"]) == (
        0.11,
        0.55,
    )
    assert models.price_of(table, by_id["global.anthropic.claude-haiku-5-5"]) == (
        0.1,
        0.5,
    )
    assert models.price_of(table, by_id["us.amazon.nova-micro-v1:0"]) == (0.035, 0.14)


def test_price_of_matches_by_version_stripped_id():
    table = models.prices(FakePricing())
    model = models.Model(
        "openai.gpt-oss-20b-1:0", "OpenAI", "Unmatched Name", "openai.gpt-oss-20b-1:0"
    )

    assert models.price_of(table, model) == (0.07, 0.3)


def test_missing_price_renders_a_dash_never_a_guess():
    table = models.prices(FakePricing())
    unknown = models.Model("x.unknown", "X", "Unknown", "x.unknown")

    text = models.render([unknown], table)

    assert text.splitlines()[1].split() == ["x.unknown", "X", "-", "-"]


def test_render_is_ascii_and_aligned():
    table = models.prices(FakePricing())
    text = models.render(models.catalogue(FakeBedrock()), table)

    assert text.isascii()
    assert text.splitlines()[0].split() == ["id", "provider", "in", "out"]
    rows = [line.split() for line in text.splitlines()]
    assert ["us.amazon.nova-micro-v1:0", "Amazon", "0.035", "0.14"] in rows
