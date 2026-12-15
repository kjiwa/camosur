"""Tests for package version resolution across configs."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from unittest.mock import patch

from camosur.brain.config import Config as BrainConfig
from camosur.relay.config import Config as RelayConfig
from camosur.shared.version import package_version


def test_package_version_returns_installed_metadata():
    with patch("camosur.shared.version.version", return_value="0.1.0a1"):
        assert package_version() == "0.1.0a1"


def test_package_version_falls_back_to_dev_when_not_installed():
    with patch(
        "camosur.shared.version.version", side_effect=PackageNotFoundError("camosur")
    ):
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
    brain_raw = {"routes": {"banter": "us.amazon.nova-pro-v1:0"}}
    with patch("camosur.shared.version.version", return_value="0.1.0a1"):
        assert RelayConfig.from_dict(relay_raw).version == "0.1.0a1"
        assert BrainConfig.from_dict(brain_raw).version == "0.1.0a1"
