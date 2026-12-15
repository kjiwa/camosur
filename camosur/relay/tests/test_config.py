import socket

import pytest

from camosur.relay.config import Config, NetworkConfig


def _net(**overrides):
    return {
        "servers": [{"host": "a.test"}],
        "nicks": ["x"],
        "realname": "x",
        "family": "inet6",
        "ident": False,
        **overrides,
    }


def test_config():
    raw = {
        "networks": {
            "efnet": _net(
                servers=[{"host": "a.test"}, {"host": "b.test"}],
                nicks=["x", "y"],
                realname="x bot",
            )
        },
        "log_group": "/x/relay",
    }
    config = Config.from_dict(raw)
    assert config.log_group == "/x/relay"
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
def test_config_maps_family(value, family):
    raw = {"networks": {"efnet": _net(family=value)}}
    assert Config.from_dict(raw).networks["efnet"].family == family


@pytest.mark.parametrize("overrides", [{"family": "inet4"}, {}])
def test_config_requires_a_known_family(overrides):
    net = _net()
    del net["family"]
    net.update(overrides)
    raw = {"networks": {"efnet": net}}
    with pytest.raises((ValueError, KeyError)):
        Config.from_dict(raw)


def test_config_reads_fingerprints():
    raw = {
        "networks": {
            "efnet": _net(
                servers=[
                    {"host": "a.test", "fingerprint": "ab" * 32},
                    {"host": "b.test"},
                ]
            )
        }
    }
    assert Config.from_dict(raw).networks["efnet"].fingerprints == {"a.test": "ab" * 32}


def test_config_normalizes_fingerprints():
    colons = ":".join(["AB"] * 32)
    raw = {
        "networks": {"efnet": _net(servers=[{"host": "a.test", "fingerprint": colons}])}
    }
    assert Config.from_dict(raw).networks["efnet"].fingerprints == {"a.test": "ab" * 32}


def test_config_rejects_invalid_fingerprint():
    raw = {
        "networks": {"efnet": _net(servers=[{"host": "a.test", "fingerprint": "xyz"}])}
    }
    with pytest.raises(ValueError):
        Config.from_dict(raw)


def test_config_defaults_version_and_log_group():
    raw = {"networks": {"efnet": _net()}}
    config = Config.from_dict(raw)
    assert (config.version, config.log_group) == ("dev", "")


def test_config_rejects_a_network_name_that_breaks_keys():
    raw = {"networks": {"EF#net": _net()}}
    with pytest.raises(ValueError, match="network"):
        Config.from_dict(raw)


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
                    botlist_commands=["!seen"],
                )
            }
        }
    )
    net = config.networks["tilde"]
    assert net.botlist is True
    assert net.maintainer == "daVE|"
    assert net.description == "AI conversational IRC bot"
    assert net.botlist_commands == ("!seen",)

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


def test_config_reads_supervised_and_requires_owner_accounts():
    raw = {
        "servers": [{"host": "irc.test"}],
        "nicks": ["camosur"],
        "realname": "camosur",
        "family": "any",
        "ident": False,
    }
    assert NetworkConfig.from_dict("efnet", raw).supervised is False
    net = NetworkConfig.from_dict(
        "efnet", {**raw, "supervised": True, "owner_accounts": ["Ada"]}
    )
    assert (net.supervised, net.owner_accounts) == (True, ("Ada",))
    with pytest.raises(ValueError, match="supervised requires owner_accounts"):
        NetworkConfig.from_dict("efnet", {**raw, "supervised": True})
