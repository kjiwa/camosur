"""Zero-config LLM route detection from environment and local services."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from importlib.util import find_spec
from typing import NamedTuple

from camosur.brain.llm import split_model
from camosur.shared.config import ConfigError

DEFAULT_ANTHROPIC_MODEL = "anthropic:claude-haiku-4-5"
DEFAULT_OPENAI_MODEL = "openai:gpt-4o-mini"
DEFAULT_BEDROCK_MODEL = "us.amazon.nova-pro-v1:0"
DEFAULT_BEDROCK_GUARD_MODEL = "us.amazon.nova-lite-v1:0"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
NO_PROVIDER = (
    "no LLM provider found; set ANTHROPIC_API_KEY, set OPENAI_API_KEY, "
    "start Ollama on port 11434, configure AWS credentials, or pass --model PROVIDER:MODEL"
)
NO_REGION = "AWS credentials found but no region; set AWS_REGION or [aws] region"
# The camosur extra each provider needs, and the client library it brings.
EXTRAS = {
    "anthropic": ("anthropic", "anthropic"),
    "openai": ("openai", "openai"),
    "openai-chat": ("openai", "openai"),
    "ollama": ("openai", "openai"),
    "bedrock": ("bedrock", "boto3"),
    "azure": ("openai", "openai"),
    "google": ("google", "google.genai"),
    "google-cloud": ("google", "google.genai"),
}


class Detected(NamedTuple):
    """A provider and its routes, in the shape of `[routes]`; with `problem`, a provider
    found that cannot be used, and no routes."""

    provider: str
    routes: dict[str, str]
    problem: str = ""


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


def aws_region(env: Mapping[str, str] | None = None) -> str:
    """`AWS_REGION`, `AWS_DEFAULT_REGION` or the AWS profile's region, empty without one."""
    source = os.environ if env is None else env
    named = source.get("AWS_REGION") or source.get("AWS_DEFAULT_REGION")
    if named:
        return named
    try:
        import boto3
        from botocore.exceptions import BotoCoreError
    except ImportError:
        return ""
    try:
        return boto3.Session().region_name or ""
    except BotoCoreError:
        return ""


def probe_aws(env: Mapping[str, str] | None = None) -> str | None:
    """With ambient AWS credentials, their region or empty; else None."""
    try:
        import boto3
        from botocore.exceptions import BotoCoreError
    except ImportError:
        return None
    try:
        if boto3.Session().get_credentials() is None:
            return None
    except BotoCoreError:
        return None
    return aws_region(env)


def require_region(model_id: str, region: str) -> None:
    """Raises `ConfigError` when `model_id` is a Bedrock model with no region to call."""
    if split_model(model_id)[0] == "bedrock" and not region:
        raise ConfigError(
            f"{model_id} is a Bedrock model and no region is set; "
            "set AWS_REGION or [aws] region"
        )


def _installed(library: str) -> bool:
    try:
        return find_spec(library) is not None
    except ModuleNotFoundError:  # a dotted name whose parent package is missing
        return False


def require_extra(model_id: str) -> None:
    """Raises `ConfigError` when `model_id`'s provider is not installed."""
    needed = EXTRAS.get(split_model(model_id)[0])
    if needed is None:
        return
    extra, library = needed
    if not (_installed("pydantic_ai") and _installed(library)):
        package = f"'camosur[{extra}]'"
        raise ConfigError(
            f"{model_id} needs the {extra} extra: uvx {package} ... "
            f"or pip install {package}"
        )


def detect_routes(
    env: Mapping[str, str] | None = None,
    ollama_probe: Callable[[str], list[str] | None] | None = None,
    aws_probe: Callable[[Mapping[str, str]], str | None] | None = None,
    region: str = "",
) -> Detected | None:
    """Detects a working LLM provider in order: Anthropic, OpenAI, Ollama, AWS Bedrock;
    None when there is none. `region` is the configured one."""
    source = os.environ if env is None else env
    if source.get("ANTHROPIC_API_KEY", "").strip():
        return Detected("anthropic", {"banter": DEFAULT_ANTHROPIC_MODEL})
    if source.get("OPENAI_API_KEY", "").strip():
        return Detected("openai", {"banter": DEFAULT_OPENAI_MODEL})

    check_ollama = probe_ollama if ollama_probe is None else ollama_probe
    models = check_ollama(ollama_host(source))
    if models is not None:
        if not models:
            raise ConfigError(
                "Ollama is running on port 11434 with no models installed; "
                "run: ollama pull llama3.2:3b"
            )
        return Detected("ollama", {"banter": f"ollama:{models[0]}"})

    check_aws = probe_aws if aws_probe is None else aws_probe
    found = check_aws(source)
    if found is None:
        return None
    if not (region or found):
        return Detected("bedrock", {}, NO_REGION)
    return Detected(
        "bedrock",
        {"banter": DEFAULT_BEDROCK_MODEL, "guard": DEFAULT_BEDROCK_GUARD_MODEL},
    )
