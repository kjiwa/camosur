"""Zero-config LLM route detection from environment and local services."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import NamedTuple

from brain import guard

DEFAULT_ANTHROPIC_MODEL = "anthropic:claude-haiku-4-5"
DEFAULT_OPENAI_MODEL = "openai:gpt-4o-mini"
DEFAULT_BEDROCK_MODEL = "us.amazon.nova-pro-v1:0"
DEFAULT_BEDROCK_GUARD_MODEL = "us.amazon.nova-lite-v1:0"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
OLLAMA_CONTEXT_TOKENS = 8192


class Detected(NamedTuple):
    provider: str
    routes: dict[str, dict]
    bedrock_region: str = ""


def ollama_host(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    raw = source.get("OLLAMA_HOST", "").strip()
    if not raw:
        return DEFAULT_OLLAMA_HOST
    if "://" not in raw:
        raw = f"http://{raw}"
    return raw.rstrip("/")


def ollama_base_url(env: Mapping[str, str] | None = None) -> str:
    source = os.environ if env is None else env
    explicit = source.get("OLLAMA_BASE_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    return f"{ollama_host(source)}/v1"


def probe_ollama(host: str, timeout: float = 1.0) -> list[str] | None:
    """Returns installed Ollama model names, or None if Ollama is unreachable."""
    url = f"{host.rstrip('/')}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
    except (OSError, urllib.error.URLError, ValueError):
        return None
    models = payload.get("models", [])
    return [m["name"] for m in models if isinstance(m, dict) and m.get("name")]


def probe_aws(env: Mapping[str, str] | None = None) -> str | None:
    """Returns an AWS region if ambient credentials are available, else None."""
    source = os.environ if env is None else env
    try:
        import boto3
    except ImportError:
        return None
    session = boto3.Session()
    if session.get_credentials() is None:
        return None
    return (
        source.get("AWS_REGION")
        or source.get("AWS_DEFAULT_REGION")
        or session.region_name
        or "us-west-2"
    )


def routes_for_model(
    model_id: str,
    guard_model_id: str | None = None,
    max_context_tokens: int | None = None,
) -> dict[str, dict]:
    """Builds the four standard routes (`banter`, `guard`, `reflection`, `west_marches`)."""
    guard_id = guard_model_id or model_id

    def entry(mid: str, speaks: bool, max_tokens: int) -> dict:
        row: dict = {
            "model_id": mid,
            "speaks": speaks,
            "max_output_tokens": max_tokens,
        }
        if max_context_tokens is not None:
            row["max_context_tokens"] = max_context_tokens
        return row

    return {
        "banter": entry(model_id, True, 300),
        "guard": entry(guard_id, False, guard.MAX_OUTPUT_TOKENS),
        "reflection": entry(model_id, False, 4000),
        "west_marches": entry(model_id, True, 400),
    }


def detect_routes(
    env: Mapping[str, str] | None = None,
    ollama_probe: Callable[[str], list[str] | None] | None = None,
    aws_probe: Callable[[Mapping[str, str]], str | None] | None = None,
) -> Detected:
    """Detects a working LLM provider in order: Anthropic, OpenAI, Ollama, AWS Bedrock."""
    source = os.environ if env is None else env
    if source.get("ANTHROPIC_API_KEY", "").strip():
        return Detected("anthropic", routes_for_model(DEFAULT_ANTHROPIC_MODEL))
    if source.get("OPENAI_API_KEY", "").strip():
        return Detected("openai", routes_for_model(DEFAULT_OPENAI_MODEL))

    check_ollama = probe_ollama if ollama_probe is None else ollama_probe
    models = check_ollama(ollama_host(source))
    if models is not None:
        if not models:
            raise ValueError(
                "Ollama is running on port 11434 with no models installed; "
                "run: ollama pull llama3.2"
            )
        return Detected(
            "ollama",
            routes_for_model(
                f"ollama:{models[0]}", max_context_tokens=OLLAMA_CONTEXT_TOKENS
            ),
        )

    check_aws = probe_aws if aws_probe is None else aws_probe
    region = check_aws(source)
    if region:
        return Detected(
            "bedrock",
            routes_for_model(
                DEFAULT_BEDROCK_MODEL, guard_model_id=DEFAULT_BEDROCK_GUARD_MODEL
            ),
            bedrock_region=region,
        )

    raise ValueError(
        "no LLM provider found; set ANTHROPIC_API_KEY, set OPENAI_API_KEY, "
        "start Ollama on port 11434, configure AWS credentials, or pass --model PROVIDER:MODEL"
    )
