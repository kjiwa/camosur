from types import SimpleNamespace

import pytest

from camosur.brain import detect
from camosur.shared.config import ConfigError


def test_detect_prefers_anthropic_then_openai_then_ollama_then_aws():
    env = {"ANTHROPIC_API_KEY": "sk-ant", "OPENAI_API_KEY": "sk-open"}
    got = detect.detect_routes(
        env=env, ollama_probe=lambda h: ["llama3.2"], aws_probe=lambda e: "us-west-2"
    )
    assert got.provider == "anthropic"
    assert got.routes == {"banter": detect.DEFAULT_ANTHROPIC_MODEL}

    got = detect.detect_routes(
        env={"OPENAI_API_KEY": "sk-open"},
        ollama_probe=lambda h: ["llama3.2"],
        aws_probe=lambda e: "us-west-2",
    )
    assert got.provider == "openai"
    assert got.routes == {"banter": detect.DEFAULT_OPENAI_MODEL}

    got = detect.detect_routes(
        env={},
        ollama_probe=lambda h: ["qwen2.5:7b", "llama3.2"],
        aws_probe=lambda e: "us-west-2",
    )
    assert got.provider == "ollama"
    assert got.routes == {"banter": "ollama:qwen2.5:7b"}

    got = detect.detect_routes(
        env={}, ollama_probe=lambda h: None, aws_probe=lambda e: "us-east-1"
    )
    assert got.provider == "bedrock"
    assert got.routes == {
        "banter": detect.DEFAULT_BEDROCK_MODEL,
        "guard": detect.DEFAULT_BEDROCK_GUARD_MODEL,
    }


def test_detect_ollama_with_no_models_gives_fix_it_error():
    with pytest.raises(ValueError, match="ollama pull llama3.2:3b"):
        detect.detect_routes(
            env={}, ollama_probe=lambda h: [], aws_probe=lambda e: None
        )


def test_detect_nothing_available_finds_none():
    got = detect.detect_routes(
        env={}, ollama_probe=lambda h: None, aws_probe=lambda e: None
    )
    assert got is None


@pytest.mark.parametrize(
    ("model", "extra"),
    [
        ("anthropic:claude-haiku-4-5", "anthropic"),
        ("openai:gpt-4o-mini", "openai"),
        ("ollama:llama3.2", "openai"),
        ("us.amazon.nova-pro-v1:0", "bedrock"),
        ("google:gemini-2.5-flash", "google"),
        ("google-cloud:gemini-2.5-flash", "google"),
        ("azure:my-deployment", "openai"),
    ],
)
def test_a_provider_without_its_extra_names_the_install(model, extra, monkeypatch):
    monkeypatch.setattr(detect, "find_spec", lambda name: None)
    with pytest.raises(ConfigError) as raised:
        detect.require_extra(model)
    assert f"uvx 'camosur[{extra}]'" in str(raised.value)
    assert f"pip install 'camosur[{extra}]'" in str(raised.value)


def test_ollama_host_and_base_url():
    assert detect.ollama_host({}) == "http://127.0.0.1:11434"
    assert (
        detect.ollama_host({"OLLAMA_HOST": "localhost:11435"})
        == "http://localhost:11435"
    )
    assert detect.ollama_base_url({}) == "http://127.0.0.1:11434/v1"
    assert (
        detect.ollama_base_url({"OLLAMA_BASE_URL": "http://box:11434/v1/"})
        == "http://box:11434/v1"
    )


@pytest.mark.parametrize(
    ("env", "region"),
    [
        ({"AWS_REGION": "a-1", "AWS_DEFAULT_REGION": "b-1"}, "a-1"),
        ({"AWS_DEFAULT_REGION": "b-1"}, "b-1"),
        ({}, ""),
    ],
)
def test_aws_region_comes_from_the_environment_then_the_profile(
    env, region, monkeypatch
):
    monkeypatch.setattr("boto3.Session", lambda: SimpleNamespace(region_name=None))
    assert detect.aws_region(env) == region


@pytest.mark.parametrize(("creds", "found"), [(object(), ""), (None, None)])
def test_probe_aws_tells_missing_credentials_from_a_missing_region(
    creds, found, monkeypatch
):
    session = SimpleNamespace(region_name=None, get_credentials=lambda: creds)
    monkeypatch.setattr("boto3.Session", lambda: session)
    assert detect.probe_aws({}) == found
