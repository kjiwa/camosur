"""Per-campaign generated map tile cache and Bedrock InvokeModel integration."""

import base64
import hashlib
import json
from collections.abc import Callable
from datetime import datetime

from brain import LOG, budget, llm
from brain.app import App
from brain.west_marches.store import campaign_store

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


def ensure_tiles(
    app: App,
    campaign: str,
    town: str,
    client_factory: Callable[..., object] | None = None,
) -> tuple[dict[str, str], dict[str, tuple[bytes, str]], dict[str, str]]:
    """Return `(hrefs, files, hashes)` for cached or newly generated campaign tiles."""
    cfg = app.config.map
    if cfg is None or cfg.style != "generated" or not cfg.image_model:
        return {}, {}, {}

    gs = campaign_store(app.store)
    hrefs: dict[str, str] = {}
    files: dict[str, tuple[bytes, str]] = {}
    hashes: dict[str, str] = {}
    client = None
    can_generate = True
    now = datetime.fromtimestamp(app.store.clock(), tz=app.config.zone)

    for key, prompt in TILE_PROMPTS.items():
        cached = gs.tile(campaign, key)
        if cached is not None:
            raw = base64.b64decode(cached["data"])
            ctype = cached.get("content_type", "image/webp")
        elif not can_generate:
            continue
        else:
            if client is None:
                try:
                    client = _invoke_client(app, client_factory)
                except ImportError:
                    LOG.warning("map tile generation needs boto3; using plain tiles")
                    can_generate = False
                    continue
            full_prompt = f"{prompt}, frontier of {town}" if key == "town" else prompt
            try:
                generated = budget.call_fixed(
                    app.store,
                    now,
                    app.config.budget,
                    cfg.usd_per_image,
                    lambda c=client, p=full_prompt: _generate_tile(
                        c, cfg.image_model, p
                    ),
                    app.spend_today,
                )
            except Exception:  # noqa: BLE001 - fall back to plain tile on transient error
                LOG.warning(
                    "tile generation failed for %s/%s", campaign, key, exc_info=True
                )
                continue
            if generated is None:
                LOG.info("tile generation skipped by budget for %s/%s", campaign, key)
                continue
            raw, ctype = generated
            gs.put_tile(campaign, key, base64.b64encode(raw).decode("ascii"), ctype)

        relpath = f"tiles/{key}.webp"
        hrefs[key] = relpath
        files[relpath] = (raw, ctype)
        hashes[key] = hashlib.sha256(raw).hexdigest()

    return hrefs, files, hashes
