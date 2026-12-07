import re
import tomllib

import pytest

from brain.persona import Persona
from runner import config as runner_config
from shared.keys import SCHEDULE_KEY
from shared.sqlite import Db


def test_parse_irc_url_handles_tls_plain_ports_channels_and_fingerprint():
    fp = "ab" * 32
    parsed = runner_config.parse_irc_url(
        f"ircs://irc.libera.chat:6697/#test,#bots?fingerprint={fp}"
    )
    assert parsed.network == "libera"
    assert parsed.host == "irc.libera.chat"
    assert parsed.port == 6697
    assert parsed.tls is True
    assert parsed.channels == ("#test", "#bots")
    assert parsed.fingerprint == fp

    plain = runner_config.parse_irc_url("irc://127.0.0.1:6667/#dev")
    assert plain.network == "127"
    assert plain.port == 6667
    assert plain.tls is False
    assert plain.channels == ("#dev",)


def test_parse_irc_url_rejects_bad_scheme_or_missing_channel():
    with pytest.raises(ValueError, match="unsupported URL scheme"):
        runner_config.parse_irc_url("https://example.com/#test")
    with pytest.raises(ValueError, match="missing channel"):
        runner_config.parse_irc_url("ircs://irc.example.com")


def test_effective_realname_disclosure_on_and_auto():
    assert (
        runner_config.effective_realname("wren")
        == "wren (AI bot - https://camosur.com)"
    )
    assert runner_config.effective_realname("wren", "auto", "note", None) == "wren"
    with pytest.raises(ValueError, match="disclosure"):
        runner_config.effective_realname("wren", "off")


def test_from_urls_uses_detected_model_and_disclosure_on(tmp_path):
    spec = runner_config.from_urls(
        ["irc://127.0.0.1:6667/#test"],
        probes=runner_config.Probes(env={"ANTHROPIC_API_KEY": "sk-ant"}),
        db=str(tmp_path / "c.db"),
    )
    net = spec.relay.networks["127"]
    assert net.ports == {"127.0.0.1": 6667}
    assert net.tls == {"127.0.0.1": False}
    assert "AI bot - https://camosur.com" in net.realname
    assert spec.brain.routes["banter"].model_id == "anthropic:claude-haiku-4-5"
    assert spec.channels == {"127": ("#test",)}
    assert spec.seed_default_schedule is True


def test_from_urls_supports_multiple_networks_and_merges_same_network(tmp_path):
    spec = runner_config.from_urls(
        [
            "ircs://irc.efnet.org/#a",
            "ircs://irc.efnet.org/#b",
            "ircs://irc.tilde.chat/#bots",
        ],
        probes=runner_config.Probes(env={"ANTHROPIC_API_KEY": "sk-ant"}),
        db=str(tmp_path / "c.db"),
    )
    assert set(spec.relay.networks) == {"efnet", "tilde"}
    assert set(spec.brain.networks) == {"efnet", "tilde"}
    assert spec.channels == {"efnet": ("#a", "#b"), "tilde": ("#bots",)}

    with pytest.raises(ValueError, match="conflicting servers"):
        runner_config.from_urls(
            ["ircs://irc.efnet.org/#a", "irc://irc.efnet.org:6667/#b"],
            probes=runner_config.Probes(env={"ANTHROPIC_API_KEY": "sk-ant"}),
        )


def test_init_dir_and_load_toml(tmp_path):
    cfg_path, persona_path = runner_config.init_dir(tmp_path)
    assert cfg_path.exists()
    assert Persona.load(persona_path).name == "wren"

    with pytest.raises(ValueError, match="already exist"):
        runner_config.init_dir(tmp_path)

    spec = runner_config.load_toml(
        cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
    )
    assert list(spec.relay.networks) == ["irc"]
    assert spec.relay.networks["irc"].servers == ("irc.example.org",)
    assert spec.brain.routes["banter"].model_id == "openai:gpt-4o-mini"
    assert spec.channels == {"irc": ("#test",)}


def test_load_toml_wires_the_review_table_and_route(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n\n'
        "[review]\n"
        "checks_per_day = 2\n"
        "max_calls = 12\n\n"
        "[reflection]\nenabled = false\n\n"
        "[routes.banter]\n"
        'model_id = "m.a"\nspeaks = true\nmax_output_tokens = 300\n'
        "input_usd_per_mtok = 1.0\noutput_usd_per_mtok = 2.0\n\n"
        "[routes.guard]\n"
        'model_id = "m.a"\nspeaks = false\nmax_output_tokens = 30\n'
        "input_usd_per_mtok = 1.0\noutput_usd_per_mtok = 2.0\n\n"
        "[routes.review]\n"
        'model_id = "m.b"\nspeaks = false\nmax_output_tokens = 300\n'
        "input_usd_per_mtok = 3.0\noutput_usd_per_mtok = 15.0\n\n"
        "[networks.efnet]\n"
        'servers = ["irc.efnet.org"]\n'
        'channels = ["#a"]\n'
    )
    (tmp_path / "persona.toml").write_text(runner_config.EXAMPLE_PERSONA.read_text())

    spec = runner_config.load_toml(cfg_path)

    assert spec.brain.review.checks_per_day == 2
    assert spec.brain.review.max_calls == 12
    assert spec.brain.routes["review"].model_id == "m.b"


def test_load_toml_wires_reflection_and_default_chattiness(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n'
        'default_chattiness = "quiet"\n\n'
        "[reflection]\n"
        "enabled = true\n"
        'at = "05:15"\n'
        "lookback_hours = 12\n"
        "max_events = 400\n\n"
        "[networks.efnet]\n"
        'servers = ["irc.efnet.org"]\n'
        'channels = ["#a"]\n'
        'default_chattiness = "chatty"\n'
    )
    (tmp_path / "persona.toml").write_text(runner_config.EXAMPLE_PERSONA.read_text())
    spec = runner_config.load_toml(
        cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
    )
    assert spec.brain.default_chattiness == 2
    assert spec.brain.default_chattiness_for("efnet") == 4
    assert spec.brain.reflection.at == "05:15"
    assert spec.brain.reflection.lookback_hours == 12.0
    assert spec.brain.reflection.max_events == 400

    db = Db(str(tmp_path / "c.db"))
    runner_config.seed_startup(
        db, spec.channels, True, default_chattiness=spec.brain.default_chattiness_for
    )
    assert db.get("CHAN#efnet##a", "META")["chattiness"] == 4


def test_load_toml_supports_multiple_networks(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n'
        'owner_handle = "erin"\n\n'
        "[networks.efnet]\n"
        'servers = [{ host = "irc.efnet.org", port = 6697, tls = true }]\n'
        'nicks = ["wren"]\n'
        'channels = ["#a"]\n'
        'owner_masks = ["*!*k@efnet.example"]\n\n'
        "[networks.tilde]\n"
        'servers = [{ host = "irc.tilde.chat", port = 6697, tls = true }]\n'
        'nicks = ["wren_tilde"]\n'
        'channels = ["#bots"]\n'
        "botlist = true\n"
        'maintainer = "daVE|"\n'
        'description = "AI conversational IRC bot"\n'
        'botlist_commands = ["!dnd"]\n'
        'sasl_username = "wren_bot"\n'
        'sasl_password_env = "TILDE_SASL"\n'
        'owner_accounts = ["erin_acct"]\n'
        'owner_masks = ["*!*k@tilde.example"]\n'
    )
    (tmp_path / "persona.toml").write_text((runner_config.EXAMPLE_PERSONA).read_text())
    spec = runner_config.load_toml(
        cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
    )
    assert set(spec.relay.networks) == {"efnet", "tilde"}
    tilde = spec.relay.networks["tilde"]
    assert tilde.nicks == ("wren_tilde",)
    assert tilde.botlist is True
    assert tilde.maintainer == "daVE|"
    assert tilde.description == "AI conversational IRC bot"
    assert tilde.botlist_commands == ("!dnd",)
    assert tilde.sasl_username == "wren_bot"
    assert tilde.sasl_password_env == "TILDE_SASL"
    assert spec.brain.owner_for("efnet").masks == ("*!*k@efnet.example",)
    assert spec.brain.owner_for("tilde").masks == ("*!*k@tilde.example",)
    assert spec.brain.owner_for("tilde").accounts == ("erin_acct",)
    assert spec.channels == {"efnet": ("#a",), "tilde": ("#bots",)}


def test_load_toml_rejects_literal_sasl_password(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n'
        "[networks.libera]\n"
        'servers = [{ host = "irc.libera.chat", port = 6697, tls = true }]\n'
        'sasl_username = "wren"\n'
        'sasl_password = "oops"\n'
    )
    (tmp_path / "persona.toml").write_text((runner_config.EXAMPLE_PERSONA).read_text())
    with pytest.raises(ValueError, match="sasl_password"):
        runner_config.load_toml(
            cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
        )


def test_load_toml_rejects_unknown_keys(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'timezon = "UTC"\n\n'
        "[networks.efnet]\n"
        'servers = ["irc.efnet.org"]\n'
        'chanels = ["#a"]\n\n'
        "[budget]\n"
        "usd_per_dya = 2.0\n"
    )
    with pytest.raises(ValueError) as raised:
        runner_config.load_toml(
            cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
        )
    message = str(raised.value)
    assert "unknown key 'timezon'" in message
    assert "[networks.efnet]: unknown key 'chanels'" in message
    assert "[budget]: unknown key 'usd_per_dya'" in message


@pytest.mark.parametrize(
    ("extra", "named"),
    [
        ('timezon = "UTC"\n', "timezon"),
        ('[owner]\nhandel = "wren"\n', "handel"),
        ('[networks.tilde]\nservers = ["irc.tilde.chat"]\nchanels = []\n', "chanels"),
        ('[networks.tilde]\nservers = [{ host = "a", prot = 1 }]\n', "prot"),
        (
            '[routes.banter]\nmodel_id = "openai:m"\nspeaks = true\n'
            "max_output_tokens = 1\nmax_output_token = 1\n",
            "max_output_token",
        ),
        ("[budget]\nusd_per_dya = 2.0\n", "usd_per_dya"),
        ("[catchup]\nlines_halflife = 2.0\n", "lines_halflife"),
        ("[slap]\ntrout_chanse = 0.5\n", "trout_chanse"),
        ("[reflection]\nenable = false\n", "enable"),
        ('[map]\nurl = "https://example.org"\nstlye = "plain"\n', "stlye"),
    ],
)
def test_load_toml_rejects_an_unknown_key_in_every_table(tmp_path, extra, named):
    cfg_path = tmp_path / "camosur.toml"
    network = '[networks.efnet]\nservers = ["irc.efnet.org"]\n'
    # A bare key must precede the first table header.
    parts = (network, extra) if extra.startswith("[") else (extra, network)
    cfg_path.write_text("\n".join(parts))
    with pytest.raises(ValueError, match=rf"unknown keys?:? .*\b{named}\b"):
        runner_config.load_toml(
            cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
        )


@pytest.mark.parametrize(
    ("extra", "named"),
    [
        ("networks = 5\n", "networks"),
        ("[networks]\nother = 5\n", "networks.other"),
        ("owner = 5\n", "owner"),
        ("budget = 5\n", "budget"),
        ("catchup = 5\n", "catchup"),
        ("map = 0\n", "map"),
        ("routes = 5\n", "routes"),
        ("[routes]\nbanter = 5\n", "routes.banter"),
        ("slap = 5\n", "slap"),
        ("reflection = 5\n", "reflection"),
        ("[owner]\nmasks = 5\n", "masks"),
        ("[networks.other]\nservers = 5\n", "servers"),
        ('[networks.other]\nservers = "irc.example.org"\n', "servers"),
        ("[networks.other]\nservers = [5]\n", "server entry"),
        ('[networks.other]\nservers = ["a"]\nchannels = 5\n', "channels"),
        ('[networks.other]\nservers = ["a"]\nchannels = "#a"\n', "channels"),
        ('[networks.other]\nservers = ["a"]\nnicks = 5\n', "nicks"),
        ('[networks.other]\nservers = ["a"]\nowner_masks = 5\n', "owner_masks"),
        ('[networks.other]\nservers = ["a"]\nowner_accounts = 5\n', "owner_accounts"),
        (
            '[networks.other]\nservers = ["a"]\nbotlist_commands = 5\n',
            "botlist_commands",
        ),
    ],
)
def test_load_toml_rejects_a_wrongly_shaped_value(tmp_path, extra, named):
    cfg_path = tmp_path / "camosur.toml"
    network = '[networks.efnet]\nservers = ["irc.efnet.org"]\n'
    if extra.startswith("[networks"):
        text = f"{network}\n{extra}"
    elif extra.startswith("["):
        text = f"{extra}\n{network}"
    elif extra.startswith("networks"):
        text = extra
    else:
        text = f"{extra}\n{network}"
    cfg_path.write_text(text)
    with pytest.raises(ValueError, match=re.escape(named)):
        runner_config.load_toml(
            cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
        )


def test_example_config_holds_the_defaults():
    raw = tomllib.loads(runner_config.EXAMPLE_CONFIG.read_text())
    assert raw["budget"] == runner_config.DEFAULT_BUDGET
    assert raw["disclosure_note"] == runner_config.DEFAULT_DISCLOSURE_NOTE


def test_seed_startup_does_not_overwrite_existing_schedule():
    db = Db()
    runner_config.seed_startup(db, {"irc": ("#test",), "tilde": ("#bots",)}, True)
    assert db.get("CHAN#irc##test", "META")["joined"] is True
    assert db.get("CHAN#tilde##bots", "META")["joined"] is True
    assert db.get(*SCHEDULE_KEY)["week"]["mon"] == ["00:00-23:59"]

    db.put(*SCHEDULE_KEY, {"week": {"mon": ["09:00-10:00"]}})
    runner_config.seed_startup(db, {"irc": ("#test",)}, True)
    assert db.get(*SCHEDULE_KEY)["week"]["mon"] == ["09:00-10:00"]


def test_load_toml_reads_ignore_prefixes_and_per_network_override(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n'
        'ignore_prefixes = ["!", ".", "?"]\n\n'
        "[networks.efnet]\n"
        'servers = [{ host = "irc.efnet.org", port = 6697, tls = true }]\n\n'
        "[networks.tilde]\n"
        'servers = [{ host = "irc.tilde.chat", port = 6697, tls = true }]\n'
        "ignore_prefixes = []\n"
    )
    (tmp_path / "persona.toml").write_text((runner_config.EXAMPLE_PERSONA).read_text())
    spec = runner_config.load_toml(
        cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
    )
    assert spec.brain.ignore_prefixes == ("!", ".", "?")
    assert spec.brain.ignore_prefixes_for("efnet") == ("!", ".", "?")
    assert spec.brain.ignore_prefixes_for("tilde") == ()
    assert spec.relay.networks["tilde"].botlist_commands is None


def test_load_toml_reads_slap_config(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n\n'
        "[slap]\n"
        "trout_chance = 0.25\n"
        "cooldown_seconds = 30\n\n"
        "[networks.efnet]\n"
        'servers = [{ host = "irc.efnet.org", port = 6697, tls = true }]\n'
    )
    (tmp_path / "persona.toml").write_text((runner_config.EXAMPLE_PERSONA).read_text())
    spec = runner_config.load_toml(
        cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
    )
    assert spec.brain.slap.trout_chance == 0.25
    assert spec.brain.slap.cooldown_seconds == 30


def test_load_toml_reads_link_titles_global_and_per_network(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n'
        "link_titles = false\n\n"
        "[networks.efnet]\n"
        'servers = [{ host = "irc.efnet.org", port = 6697, tls = true }]\n'
        "link_titles = true\n\n"
        "[networks.tilde]\n"
        'servers = [{ host = "irc.tilde.chat", port = 6697, tls = true }]\n'
    )
    (tmp_path / "persona.toml").write_text((runner_config.EXAMPLE_PERSONA).read_text())
    spec = runner_config.load_toml(
        cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
    )
    assert spec.brain.link_titles is False
    assert spec.brain.link_titles_for("efnet") is True
    assert spec.brain.link_titles_for("tilde") is False


def test_load_toml_reads_calendars_global_and_per_network(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n'
        'calendars = ["us", "intl"]\n\n'
        "[networks.efnet]\n"
        'servers = [{ host = "irc.efnet.org", port = 6697, tls = true }]\n'
        'calendars = ["ca"]\n\n'
        "[networks.tilde]\n"
        'servers = [{ host = "irc.tilde.chat", port = 6697, tls = true }]\n'
    )
    (tmp_path / "persona.toml").write_text((runner_config.EXAMPLE_PERSONA).read_text())
    spec = runner_config.load_toml(
        cfg_path, probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
    )
    assert spec.brain.calendars == ("US", "INTL")
    assert spec.brain.calendars_for("efnet") == ("CA",)
    assert spec.brain.calendars_for("tilde") == ("US", "INTL")
