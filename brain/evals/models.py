"""Bedrock text model catalogue and on-demand prices in us-west-2."""

import json
import re
from typing import NamedTuple

REGION = "us-west-2"
PRICING_REGION = "us-east-1"
PRICING_SERVICES = ("AmazonBedrock", "AmazonBedrockFoundationModels")
PROFILE_PREFIXES = ("us.", "global.")
VERSION_SUFFIX = re.compile(r"-v?\d+:\d+$")
LEGACY = re.compile(r"^USW2-[^:]+-(?P<way>input|output)-tokens$")
MANTLE = re.compile(r"^USW2-(?P<id>.+)-mantle-(?P<way>input|output)-tokens-standard$")
ANTHROPIC = re.compile(
    r"^USW2-MP:USW2_(?P<way>input|output)_tokens(?P<scope>_global)?_standard-Units$"
)
PER_MTOK = {"1K tokens": 1000.0, "1M tokens": 1.0}


class Model(NamedTuple):
    id: str
    provider: str
    name: str
    base: str


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def scope_of(model_id: str) -> str:
    return "global" if model_id.startswith("global.") else "regional"


def base_id(profile_id: str) -> str:
    for prefix in PROFILE_PREFIXES:
        if profile_id.startswith(prefix):
            return profile_id.removeprefix(prefix)
    return profile_id


def catalogue(bedrock) -> list[Model]:
    """Active text models invocable on demand, directly or through a system profile."""
    summaries = bedrock.list_foundation_models(byOutputModality="TEXT")[
        "modelSummaries"
    ]
    active = {s["modelId"]: s for s in summaries if _active(s)}
    rows = [_model(s["modelId"], s) for s in active.values() if _on_demand(s)]
    for profile in _profiles(bedrock):
        summary = active.get(base_id(profile["inferenceProfileId"]))
        if summary:
            rows.append(_model(profile["inferenceProfileId"], summary))
    return sorted(rows, key=lambda m: m.id)


def _active(summary: dict) -> bool:
    return summary["modelLifecycle"]["status"] == "ACTIVE"


def _on_demand(summary: dict) -> bool:
    return "ON_DEMAND" in summary["inferenceTypesSupported"]


def _model(model_id: str, summary: dict) -> Model:
    return Model(
        model_id, summary["providerName"], summary["modelName"], summary["modelId"]
    )


def _profiles(bedrock) -> list[dict]:
    profiles: list[dict] = []
    token = None
    while True:
        args = {
            "typeEquals": "SYSTEM_DEFINED",
            **({"nextToken": token} if token else {}),
        }
        page = bedrock.list_inference_profiles(**args)
        profiles += page["inferenceProfileSummaries"]
        token = page.get("nextToken")
        if not token:
            return profiles


def _classify(attrs: dict) -> tuple[str, str, str] | None:
    """(normalized key, scope, input or output) of an on-demand standard token row."""
    usage = attrs["usagetype"]
    name = normalize(attrs.get("model", ""))
    if match := MANTLE.match(usage):
        return normalize(match["id"]), "regional", match["way"]
    if not name:
        return None
    if match := ANTHROPIC.match(usage):
        scope = "global" if match["scope"] else "regional"
        return name, scope, match["way"]
    if attrs.get("feature") == "On-demand Inference" and (match := LEGACY.match(usage)):
        return name, "regional", match["way"]
    return None


def prices(pricing) -> dict[tuple[str, str], dict[str, float]]:
    """USD per million tokens, keyed by (normalized name, scope), then input/output."""
    table: dict[tuple[str, str], dict[str, float]] = {}
    for service in PRICING_SERVICES:
        pages = pricing.get_paginator("get_products").paginate(
            ServiceCode=service,
            Filters=[{"Type": "TERM_MATCH", "Field": "regionCode", "Value": REGION}],
        )
        for page in pages:
            for raw in page["PriceList"]:
                _add(table, json.loads(raw))
    return table


def _add(table: dict, product: dict) -> None:
    key = _classify(product["product"]["attributes"])
    if key is None:
        return
    name, scope, way = key
    for term in product["terms"].get("OnDemand", {}).values():
        for dimension in term["priceDimensions"].values():
            factor = PER_MTOK.get(dimension["unit"])
            if factor is not None:
                usd = float(dimension["pricePerUnit"]["USD"]) * factor
                table.setdefault((name, scope), {})[way] = round(usd, 6)


def price_of(table: dict, model: Model) -> tuple[float, float] | None:
    scope = scope_of(model.id)
    names = (normalize(model.name), normalize(VERSION_SUFFIX.sub("", model.base)))
    for name in names:
        found = table.get((name, scope), {})
        if "input" in found and "output" in found:
            return found["input"], found["output"]
    return None


def render(models: list[Model], table: dict) -> str:
    rows = [("id", "provider", "in", "out")]
    for model in models:
        found = price_of(table, model)
        cells = (f"{found[0]:g}", f"{found[1]:g}") if found else ("-", "-")
        rows.append((model.id, model.provider, *cells))
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    return "\n".join(
        "  ".join(
            cell.ljust(width) for cell, width in zip(row, widths, strict=True)
        ).rstrip()
        for row in rows
    )
