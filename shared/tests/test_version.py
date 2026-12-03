"""Tests for package version resolution across configs."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from unittest.mock import patch

from brain.config import Config as BrainConfig
from relay.config import Config as RelayConfig
from shared.version import package_version


def test_package_version_returns_installed_metadata():
    with patch("shared.version.version", return_value="0.1.0a1"):
        assert package_version() == "0.1.0a1"


def test_package_version_falls_back_to_dev_when_not_installed():
    with patch("shared.version.version", side_effect=PackageNotFoundError("camosur")):
        assert package_version() == "dev"


def test_configs_default_to_package_version_when_omitted():
    relay_raw = {
        "networks": {
            "efnet": {
                "servers": [{"host": "irc.example.org"}],
                "nicks": ["camosur"],
                "realname": "camosur",
                "family": "any",
                "ident": False,
            }
        }
    }
    brain_raw = {
        "timezone": "UTC",
        "bedrock_region": "us-west-2",
        "networks": {
            "efnet": {
                "nicks": ["camosur"],
                "owner_masks": ["alice!*@example.com"],
            }
        },
        "routes": {
            "banter": {
                "model_id": "us.amazon.nova-pro-v1:0",
                "speaks": True,
                "max_output_tokens": 300,
            },
            "guard": {
                "model_id": "us.amazon.nova-lite-v1:0",
                "speaks": False,
                "max_output_tokens": 30,
            },
            "reflection": {
                "model_id": "us.amazon.nova-pro-v1:0",
                "speaks": False,
                "max_output_tokens": 4000,
            },
        },
        "budget": {
            "usd_per_day": 1.0,
            "usd_per_month": 10.0,
            "soft_ratio": 0.8,
            "lines_per_hour": 30,
        },
    }
    with patch("shared.version.version", return_value="0.1.0a1"):
        assert RelayConfig.from_dict(relay_raw).version == "0.1.0a1"
        assert BrainConfig.from_dict(brain_raw).version == "0.1.0a1"
