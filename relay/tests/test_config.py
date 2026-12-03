import json
import socket

import pytest

from relay.config import Config


def _net(**overrides):
    return {
        "servers": [{"host": "a.test"}],
        "nicks": ["x"],
        "realname": "x",
        "family": "inet6",
        "ident": False,
        **overrides,
    }


def test_config_load(tmp_path):
    path = tmp_path / "relay.json"
    path.write_text(
        json.dumps(
            {
                "networks": {
                    "efnet": _net(
                        servers=[{"host": "a.test"}, {"host": "b.test"}],
                        nicks=["x", "y"],
                        realname="x bot",
                    )
                },
                "version": "abc12345",
                "log_group": "/x/relay",
            }
        )
    )
    config = Config.load(str(path))
    assert (config.version, config.log_group) == ("abc12345", "/x/relay")
    net = config.networks["efnet"]
    assert net.servers == ("a.test", "b.test")
    assert net.nicks == ("x", "y")
    assert net.realname == "x bot"
    assert net.family == socket.AF_INET6
    assert net.ident is False
    assert net.name == "efnet"


@pytest.mark.parametrize(
    ("value", "family"),
    [
        ("inet", socket.AF_INET),
        ("inet6", socket.AF_INET6),
        ("any", socket.AF_UNSPEC),
    ],
)
def test_config_load_maps_family(tmp_path, value, family):
    path = tmp_path / "relay.json"
    path.write_text(json.dumps({"networks": {"efnet": _net(family=value)}}))
    assert Config.load(str(path)).networks["efnet"].family == family


@pytest.mark.parametrize("raw", [{"family": "inet4"}, {}])
def test_config_load_requires_a_known_family(tmp_path, raw):
    net = _net()
    del net["family"]
    net.update(raw)
    path = tmp_path / "relay.json"
    path.write_text(json.dumps({"networks": {"efnet": net}}))
    with pytest.raises((ValueError, KeyError)):
        Config.load(str(path))


def test_config_load_reads_fingerprints(tmp_path):
    path = tmp_path / "relay.json"
    path.write_text(
        json.dumps(
            {
                "networks": {
                    "efnet": _net(
                        servers=[
                            {"host": "a.test", "fingerprint": "ab" * 32},
                            {"host": "b.test"},
                        ]
                    )
                }
            }
        )
    )
    assert Config.load(str(path)).networks["efnet"].fingerprints == {
        "a.test": "ab" * 32
    }


def test_config_load_normalizes_fingerprints(tmp_path):
    path = tmp_path / "relay.json"
    colons = ":".join(["AB"] * 32)
    path.write_text(
        json.dumps(
            {
                "networks": {
                    "efnet": _net(servers=[{"host": "a.test", "fingerprint": colons}])
                }
            }
        )
    )
    assert Config.load(str(path)).networks["efnet"].fingerprints == {
        "a.test": "ab" * 32
    }


def test_config_load_rejects_invalid_fingerprint(tmp_path):
    path = tmp_path / "relay.json"
    path.write_text(
        json.dumps(
            {
                "networks": {
                    "efnet": _net(servers=[{"host": "a.test", "fingerprint": "xyz"}])
                }
            }
        )
    )
    with pytest.raises(ValueError):
        Config.load(str(path))


def test_config_load_defaults_version_and_log_group(tmp_path):
    path = tmp_path / "relay.json"
    path.write_text(json.dumps({"networks": {"efnet": _net()}}))
    config = Config.load(str(path))
    assert (config.version, config.log_group) == ("dev", "")


def test_config_load_rejects_a_network_name_that_breaks_keys(tmp_path):
    path = tmp_path / "relay.json"
    path.write_text(json.dumps({"networks": {"EF#net": _net()}}))
    with pytest.raises(ValueError, match="network"):
        Config.load(str(path))


def test_config_from_dict_reads_ports_and_tls():
    config = Config.from_dict(
        {
            "networks": {
                "local": _net(
                    servers=[
                        {"host": "127.0.0.1", "port": 6667, "tls": False},
                        {"host": "irc.example.org", "port": 6697, "tls": True},
                    ],
                    nicks=["wren"],
                    realname="wren",
                    family="any",
                )
            }
        }
    )
    net = config.networks["local"]
    assert net.family == socket.AF_UNSPEC
    assert net.ports == {"127.0.0.1": 6667, "irc.example.org": 6697}
    assert net.tls == {"127.0.0.1": False, "irc.example.org": True}


def test_config_from_dict_reads_botlist_and_requires_maintainer():
    config = Config.from_dict(
        {
            "networks": {
                "tilde": _net(
                    botlist=True,
                    maintainer="daVE|",
                    description="AI conversational IRC bot",
                    botlist_commands=["!dnd"],
                )
            }
        }
    )
    net = config.networks["tilde"]
    assert net.botlist is True
    assert net.maintainer == "daVE|"
    assert net.description == "AI conversational IRC bot"
    assert net.botlist_commands == ("!dnd",)

    with pytest.raises(ValueError, match="maintainer"):
        Config.from_dict({"networks": {"tilde": _net(botlist=True)}})

    unconfigured = Config.from_dict(
        {"networks": {"tilde": _net(botlist=True, maintainer="daVE|")}}
    )
    assert unconfigured.networks["tilde"].botlist_commands is None


def test_config_sasl_credentials_read_only_from_env():
    cfg = Config.from_dict(
        {
            "networks": {
                "libera-irc": _net(sasl_username="camosur_bot"),
            }
        }
    )
    net = cfg.networks["libera-irc"]
    assert net.sasl_username == "camosur_bot"
    assert net.sasl_password_env == "CAMOSUR_SASL_PASSWORD_LIBERA_IRC"
    with pytest.raises(ValueError, match="CAMOSUR_SASL_PASSWORD_LIBERA_IRC"):
        net.sasl_credentials({})
    creds = net.sasl_credentials({"CAMOSUR_SASL_PASSWORD_LIBERA_IRC": "secret"})
    assert creds.username == "camosur_bot"
    assert creds.password == "secret"

    with pytest.raises(ValueError, match="sasl_password must not be in config"):
        Config.from_dict(
            {"networks": {"libera": _net(sasl_username="u", sasl_password="pw")}}
        )
    with pytest.raises(ValueError, match="requires sasl_username"):
        Config.from_dict({"networks": {"libera": _net(sasl_password_env="MY_PASS")}})


def test_config_rejects_sasl_username_with_plaintext_server():
    with pytest.raises(ValueError, match="TLS"):
        Config.from_dict(
            {
                "networks": {
                    "libera": _net(
                        servers=[{"host": "a.test", "tls": False}],
                        sasl_username="camosur_bot",
                    )
                }
            }
        )
