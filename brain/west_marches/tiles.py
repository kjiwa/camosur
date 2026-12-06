"""Per-campaign generated map tile cache and Bedrock InvokeModel integration."""

import base64
import hashlib
import json
from collections.abc import Callable
from datetime import datetime

from brain import LOG, budget, llm
from brain.app import App
from brain.west_marches.store import CampaignStore, campaign_store

# Stable Image Core allows one request a minute and the quota cannot be raised
# (Service Quotas L-5D30A162).
TILE_INTERVAL_SECONDS = 60

TILE_PROMPTS = {
    "P": "Top-down tabletop RPG hex map tile of rolling green plains and meadows, painterly cartography, no text, no border",
    "F": "Top-down tabletop RPG hex map tile of dense ancient woodland forest canopy, painterly cartography, no text, no border",
    "H": "Top-down tabletop RPG hex map tile of rocky highland hills and ridges, painterly cartography, no text, no border",
    "M": "Top-down tabletop RPG hex map tile of craggy snow-dusted mountain peaks, painterly cartography, no text, no border",
    "S": "Top-down tabletop RPG hex map tile of misty marshland and dark swamp pools, painterly cartography, no text, no border",
    "W": "Top-down tabletop RPG hex map tile of arid cracked badlands and ash wastes, painterly cartography, no text, no border",
    "town": "Top-down tabletop RPG hex map tile of a walled medieval frontier town with stone keep, painterly cartography, no text, no border",
}


def _invoke_client(app: App, client_factory: Callable[..., object] | None = None):
    if client_factory is not None:
        return client_factory(app)
    import boto3

    cfg = app.config
    if cfg.bedrock_function:
        from brain.bedrock_proxy import ProxyClient

        return ProxyClient(
            boto3.client("lambda", region_name=cfg.bedrock_region),
            cfg.bedrock_function,
        )
    return boto3.client("bedrock-runtime", region_name=cfg.bedrock_region)


def _generate_tile(client, model_id: str, prompt: str) -> tuple[bytes, str]:
    from botocore.exceptions import ClientError

    payload = json.dumps(
        {"prompt": prompt, "aspect_ratio": "1:1", "output_format": "webp"}
    )
    try:
        resp = client.invoke_model(
            modelId=model_id,
            body=payload,
            contentType="application/json",
            accept="application/json",
        )
    except ClientError as error:
        if error.response["Error"].get("Code") == "AccessDeniedException":
            raise llm.Denied(str(error)) from error
        raise
    raw_body = resp["body"]
    if hasattr(raw_body, "read"):
        raw_body = raw_body.read()
    parsed = json.loads(raw_body)
    images = parsed.get("images") or []
    if not images:
        raise ValueError("image response contained no images")
    return base64.b64decode(images[0]), "image/webp"


def _claim_attempt(app: App, gs: CampaignStore, campaign: str) -> bool:
    """True, and the attempt is stamped, when a tile may be requested now."""
    now = app.store.clock()
    if now - gs.tile_tried(campaign) < TILE_INTERVAL_SECONDS:
        return False
    gs.put_tile_tried(campaign, now)
    return True


def _generate(
    app: App,
    gs: CampaignStore,
    campaign: str,
    key: str,
    prompt: str,
    client_factory: Callable[..., object] | None,
) -> dict | None:
    """Requests one tile and caches it; None when it could not be had."""
    cfg = app.config.map
    try:
        client = _invoke_client(app, client_factory)
    except ImportError:
        LOG.warning("map tile generation needs boto3; using plain tiles")
        return None
    now = datetime.fromtimestamp(app.store.clock(), tz=app.config.zone)
    try:
        generated = budget.call_fixed(
            app.store,
            now,
            app.config.budget,
            cfg.usd_per_image,
            lambda: _generate_tile(client, cfg.image_model, prompt),
            app.spend_today,
        )
    except Exception:  # noqa: BLE001 - fall back to plain tile on transient error
        LOG.warning("tile generation failed for %s/%s", campaign, key, exc_info=True)
        return None
    if generated is None:
        LOG.info("tile generation skipped by budget for %s/%s", campaign, key)
        return None
    raw, ctype = generated
    data = base64.b64encode(raw).decode("ascii")
    gs.put_tile(campaign, key, data, ctype)
    return {"data": data, "content_type": ctype}


def ensure_tiles(
    app: App,
    campaign: str,
    town: str,
    client_factory: Callable[..., object] | None = None,
) -> tuple[dict[str, str], dict[str, tuple[bytes, str]], dict[str, str]]:
    """Return `(hrefs, files, hashes)` for the campaign's cached tiles, first requesting
    one missing tile when `TILE_INTERVAL_SECONDS` have passed since the last attempt."""
    cfg = app.config.map
    if cfg is None or cfg.style != "generated" or not cfg.image_model:
        return {}, {}, {}

    gs = campaign_store(app.store)
    cached = {key: tile for key in TILE_PROMPTS if (tile := gs.tile(campaign, key))}
    missing = [key for key in TILE_PROMPTS if key not in cached]
    if missing and _claim_attempt(app, gs, campaign):
        key = missing[0]
        prompt = TILE_PROMPTS[key]
        full_prompt = f"{prompt}, frontier of {town}" if key == "town" else prompt
        fresh = _generate(app, gs, campaign, key, full_prompt, client_factory)
        if fresh is not None:
            cached[key] = fresh

    hrefs: dict[str, str] = {}
    files: dict[str, tuple[bytes, str]] = {}
    hashes: dict[str, str] = {}
    for key, tile in cached.items():
        raw = base64.b64decode(tile["data"])
        relpath = f"tiles/{key}.webp"
        hrefs[key] = relpath
        files[relpath] = (raw, tile.get("content_type", "image/webp"))
        hashes[key] = hashlib.sha256(raw).hexdigest()
    return hrefs, files, hashes
