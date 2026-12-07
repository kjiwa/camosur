import json
import re
import socket
import tomllib
from pathlib import Path

import pytest

from brain import context
from brain.config import (
    DEFAULT_IGNORE_PREFIXES,
    ROUTE_SHAPES,
    Budget,
    CatchUp,
    Pages,
    Reflection,
    Review,
    Slap,
    parse_chattiness,
)
from brain.persona import Persona
from runner import config as runner_config
from runner import schema
from shared.keys import SCHEDULE_KEY
from shared.sqlite import Db

ANTHROPIC = runner_config.Probes(env={"ANTHROPIC_API_KEY": "sk-ant"})
OFFLINE = runner_config.Options(
    probes=runner_config.Probes(env={"OPENAI_API_KEY": "sk-open"})
)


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
    assert plain.network == "127-0-0-1"
    assert plain.port == 6667
    assert plain.tls is False
    assert plain.channels == ("#dev",)


def test_parse_irc_url_rejects_a_bad_scheme():
    with pytest.raises(ValueError, match="unsupported URL scheme"):
        runner_config.parse_irc_url("https://example.com/#test")


@pytest.mark.parametrize(
    ("given", "port", "channels"),
    [
        ("irc.example.com", 6697, ()),
        ("irc.example.com:7000", 7000, ()),
        ("irc.example.com/#a,b", 6697, ("#a", "#b")),
        ("irc.example.com#a", 6697, ("#a",)),
        ("ircs://irc.example.com", 6697, ()),
    ],
)
def test_a_bare_host_is_ircs_and_needs_no_channel(given, port, channels):
    parsed = runner_config.parse_irc_url(given)
    assert (parsed.host, parsed.port, parsed.tls) == ("irc.example.com", port, True)
    assert parsed.channels == channels


def test_a_network_run_without_a_persona_needs_a_nick(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    options = runner_config.Options(probes=ANTHROPIC)
    with pytest.raises(ValueError, match="--nick"):
        runner_config.from_urls(["irc.example.com"], options)

    runner_config.init_dir(tmp_path)
    spec = runner_config.from_urls(["irc.example.com"], options)
    assert spec.brain.nicks_for("example")[0] == "wren"


NOTHING = runner_config.Probes(
    env={}, ollama_probe=lambda host: None, aws_probe=lambda env: None
)


def test_a_run_with_no_routes_and_no_provider_is_offline(tmp_path):
    options = runner_config.Options(nick="demo", probes=NOTHING)
    spec = runner_config.from_urls(["irc.example.com"], options)
    assert spec.brain.offline
    assert spec.brain.routes["west_marches"].input_usd_per_mtok == 0


def test_a_route_set_without_banter_and_no_provider_is_an_error(tmp_path):
    path = tmp_path / "camosur.toml"
    path.write_text('[routes]\nguard = "anthropic:claude-haiku-4-5"\n')
    with pytest.raises(ValueError, match="no LLM provider found"):
        runner_config.load(path, runner_config.Options(probes=NOTHING))


def test_the_relay_alone_detects_nothing_and_discloses(tmp_path):
    def probed(*args):
        raise AssertionError("the relay probed for a model")

    path = tmp_path / "camosur.toml"
    path.write_text(
        'disclosure = "auto"\n[networks.efnet]\nservers = ["irc.example.org"]\n'
    )
    probes = runner_config.Probes(env={}, ollama_probe=probed, aws_probe=probed)
    spec = runner_config.load(
        path, runner_config.Options(probes=probes, relay_only=True)
    )
    assert "AI bot" in spec.relay.networks["efnet"].realname


@pytest.mark.parametrize(("own", "character"), [(False, "demo"), (True, "quill")])
def test_nick_renames_the_packaged_character_only(
    tmp_path, monkeypatch, own, character
):
    monkeypatch.chdir(tmp_path)
    if own:
        packaged = runner_config.EXAMPLE_PERSONA.read_text()
        (tmp_path / "persona.toml").write_text(packaged.replace("wren", "quill"))
    options = runner_config.Options(nick="demo", probes=ANTHROPIC)

    spec = runner_config.from_urls(["irc.example.org"], options)

    net = spec.relay.networks["example"]
    assert net.nicks == ("demo", "demo_", "demo^")
    assert net.realname.startswith(f"{character} (")
    prompt = context.identity(Persona.load(spec.persona_path), net.nicks[0])
    assert "You are demo," in prompt and "wren" not in prompt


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
        runner_config.Options(db=str(tmp_path / "c.db"), nick="demo", probes=ANTHROPIC),
    )
    net = spec.relay.networks["127-0-0-1"]
    assert net.ports == {"127.0.0.1": 6667}
    assert net.tls == {"127.0.0.1": False}
    assert "AI bot - https://camosur.com" in net.realname
    assert spec.brain.routes["banter"].model_id == "anthropic:claude-haiku-4-5"
    assert spec.channels == {"127-0-0-1": ("#test",)}
    assert spec.seed_default_schedule is True


def test_from_urls_supports_multiple_networks_and_merges_same_network(tmp_path):
    spec = runner_config.from_urls(
        [
            "ircs://irc.efnet.org/#a",
            "ircs://irc.efnet.org/#b",
            "ircs://irc.tilde.chat/#bots",
        ],
        runner_config.Options(db=str(tmp_path / "c.db"), nick="demo", probes=ANTHROPIC),
    )
    assert set(spec.relay.networks) == {"efnet", "tilde"}
    assert set(spec.brain.networks) == {"efnet", "tilde"}
    assert spec.channels == {"efnet": ("#a", "#b"), "tilde": ("#bots",)}

    with pytest.raises(ValueError, match="conflicting servers"):
        runner_config.from_urls(
            ["ircs://irc.efnet.org/#a", "irc://irc.efnet.org:6667/#b"],
            runner_config.Options(nick="demo", probes=ANTHROPIC),
        )


def test_init_dir_and_load(tmp_path):
    cfg_path, persona_path = runner_config.init_dir(tmp_path)
    assert cfg_path.exists()
    assert Persona.load(persona_path).name == "wren"

    with pytest.raises(ValueError, match="already exist"):
        runner_config.init_dir(tmp_path)

    spec = runner_config.load(cfg_path, OFFLINE)
    assert list(spec.relay.networks) == ["irc"]
    assert spec.relay.networks["irc"].servers == ("irc.example.org",)
    assert spec.brain.routes["banter"].model_id == "openai:gpt-4o-mini"
    assert spec.channels == {"irc": ("#test",)}


def test_load_wires_the_review_table_and_route(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        "[review]\n"
        "checks_per_day = 2\n"
        "max_calls = 12\n\n"
        "[routes.banter]\n"
        'model = "m.a"\ninput_usd_per_mtok = 1.0\noutput_usd_per_mtok = 2.0\n\n'
        "[routes.review]\n"
        'model = "m.b"\ninput_usd_per_mtok = 3.0\noutput_usd_per_mtok = 15.0\n'
    )

    spec = runner_config.load(cfg_path)

    assert spec.brain.review.checks_per_day == 2
    assert spec.brain.review.max_calls == 12
    assert spec.brain.routes["review"].model_id == "m.b"
    assert spec.brain.routes["guard"].model_id == "m.a"
    assert spec.relay.networks == {}


def test_load_wires_reflection_and_default_chattiness(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n'
        'default_chattiness = "quiet"\n\n'
        "[reflection]\n"
        'at = "05:15"\n'
        "lookback_hours = 12\n"
        "max_events = 400\n\n"
        "[networks.efnet]\n"
        'servers = ["irc.efnet.org"]\n'
        'channels = ["#a"]\n'
        'default_chattiness = "chatty"\n'
    )
    (tmp_path / "persona.toml").write_text(runner_config.EXAMPLE_PERSONA.read_text())
    spec = runner_config.load(cfg_path, OFFLINE)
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


def test_load_supports_multiple_networks(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'persona = "persona.toml"\n'
        '[owner]\nhandle = "erin"\n\n'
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
    spec = runner_config.load(cfg_path, OFFLINE)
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


def test_load_rejects_literal_sasl_password(tmp_path):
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
        runner_config.load(cfg_path, OFFLINE)


def test_load_rejects_unknown_keys(tmp_path):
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
        runner_config.load(cfg_path, OFFLINE)
    message = str(raised.value)
    assert "unknown key 'timezon'" in message
    assert "[networks.efnet]: unknown key 'chanels'" in message
    assert "[budget]: unknown key 'usd_per_dya'" in message


@pytest.mark.parametrize(
    ("extra", "named"),
    [
        ('timezon = "UTC"\n', "timezon"),
        ('[owner]\nhandel = "wren"\n', "handel"),
        ('[pages]\nurls = "x"\n', "urls"),
        ('[aws]\nregon = "x"\n', "regon"),
        ('[networks.tilde]\nservers = ["irc.tilde.chat"]\nchanels = []\n', "chanels"),
        ('[networks.tilde]\nservers = [{ host = "a", prot = 1 }]\n', "prot"),
        ('[routes.banter]\nmodel = "openai:m"\nspeaks = true\n', "speaks"),
        ("[budget]\nusd_per_dya = 2.0\n", "usd_per_dya"),
        ("[catchup]\nlines_halflife = 2.0\n", "lines_halflife"),
        ("[slap]\ntrout_chanse = 0.5\n", "trout_chanse"),
        ("[reflection]\nenabled = false\n", "enabled"),
        ('[review]\nbucket = "b"\n', "bucket"),
    ],
)
def test_load_rejects_an_unknown_key_in_every_table(tmp_path, extra, named):
    cfg_path = tmp_path / "camosur.toml"
    network = '[networks.efnet]\nservers = ["irc.efnet.org"]\n'
    # A bare key must precede the first table header.
    parts = (network, extra) if extra.startswith("[") else (extra, network)
    cfg_path.write_text("\n".join(parts))
    with pytest.raises(ValueError, match=rf"unknown key '{named}'"):
        runner_config.load(cfg_path, OFFLINE)


def _uncommented_example() -> dict:
    text = runner_config.EXAMPLE_CONFIG.read_text()
    return tomllib.loads(re.sub(r"(?m)^#(?=[\w\[])", "", text))


def test_every_schema_key_appears_in_the_example_config():
    raw = _uncommented_example()
    sections = {name: set(raw[name]) for name in schema.SECTIONS}
    assert sections == {name: set(keys) for name, keys in schema.SECTIONS.items()}
    assert set(schema.TOP) <= set(raw)
    network = raw["networks"]["irc"]
    assert set(network) == set(schema.NETWORK)
    assert set(network["servers"][0]) == set(schema.SERVER)
    assert set(raw["routes"]) == set(ROUTE_SHAPES)
    assert set(raw["routes"]["review"]) == set(schema.ROUTE)


def test_the_example_config_loads_as_written_and_with_every_line_set(tmp_path):
    (tmp_path / "persona.toml").write_text(runner_config.EXAMPLE_PERSONA.read_text())
    written = tmp_path / "camosur.toml"
    written.write_text(runner_config.EXAMPLE_CONFIG.read_text())
    runner_config.load(written, OFFLINE)
    every = tmp_path / "every.json"
    every.write_text(json.dumps(_uncommented_example()))
    runner_config.load(every, OFFLINE)


def test_the_example_config_shows_the_defaults():
    raw = _uncommented_example()
    for name, cls in (
        ("budget", Budget),
        ("catchup", CatchUp),
        ("slap", Slap),
        ("reflection", Reflection),
    ):
        assert cls(**raw[name]) == cls()
    review = {
        key: parse_chattiness(value) if key.startswith("chattiness") else value
        for key, value in raw["review"].items()
    }
    assert Review(**review) == Review()
    assert raw["pages"]["listen"] == Pages.listen
    assert raw["out"] == runner_config.default_out(runner_config.DEFAULT_DB)
    assert raw["db"] == runner_config.DEFAULT_DB
    assert raw["disclosure_note"] == runner_config.DEFAULT_DISCLOSURE_NOTE
    assert tuple(raw["ignore_prefixes"]) == DEFAULT_IGNORE_PREFIXES


def test_seed_startup_does_not_overwrite_existing_schedule():
    db = Db()
    runner_config.seed_startup(db, {"irc": ("#test",), "tilde": ("#bots",)}, True)
    assert db.get("CHAN#irc##test", "META")["joined"] is True
    assert db.get("CHAN#tilde##bots", "META")["joined"] is True
    assert db.get(*SCHEDULE_KEY)["week"]["mon"] == ["00:00-23:59"]

    db.put(*SCHEDULE_KEY, {"week": {"mon": ["09:00-10:00"]}})
    runner_config.seed_startup(db, {"irc": ("#test",)}, True)
    assert db.get(*SCHEDULE_KEY)["week"]["mon"] == ["09:00-10:00"]


def test_load_reads_ignore_prefixes_and_per_network_override(tmp_path):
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
    spec = runner_config.load(cfg_path, OFFLINE)
    assert spec.brain.ignore_prefixes == ("!", ".", "?")
    assert spec.brain.ignore_prefixes_for("efnet") == ("!", ".", "?")
    assert spec.brain.ignore_prefixes_for("tilde") == ()
    assert spec.relay.networks["tilde"].botlist_commands is None


def test_load_reads_slap_config(tmp_path):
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
    spec = runner_config.load(cfg_path, OFFLINE)
    assert spec.brain.slap.trout_chance == 0.25
    assert spec.brain.slap.cooldown_seconds == 30


def test_load_reads_link_titles_global_and_per_network(tmp_path):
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
    spec = runner_config.load(cfg_path, OFFLINE)
    assert spec.brain.link_titles is False
    assert spec.brain.link_titles_for("efnet") is True
    assert spec.brain.link_titles_for("tilde") is False


def test_load_reads_calendars_global_and_per_network(tmp_path):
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
    spec = runner_config.load(cfg_path, OFFLINE)
    assert spec.brain.calendars == ("US", "INTL")
    assert spec.brain.calendars_for("efnet") == ("CA",)
    assert spec.brain.calendars_for("tilde") == ("US", "INTL")


def test_out_defaults_beside_the_database_and_pages_follow(tmp_path):
    spec = runner_config.load(
        None,
        OFFLINE._replace(db=str(tmp_path / "state" / "c.db")),
    )
    assert spec.brain.out == str(tmp_path / "state" / "c-out")
    assert spec.brain.pages.url == "http://127.0.0.1:8000"


def test_model_replaces_banter_only(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        '[routes]\nbanter = "openai:gpt-4o-mini"\nguard = "openai:gpt-4o"\n'
    )
    spec = runner_config.load(
        cfg_path, runner_config.Options(model="anthropic:claude-haiku-4-5")
    )
    assert spec.brain.routes["banter"].model_id == "anthropic:claude-haiku-4-5"
    assert spec.brain.routes["reflection"].model_id == "anthropic:claude-haiku-4-5"
    assert spec.brain.routes["guard"].model_id == "openai:gpt-4o"


def test_a_route_without_banter_adds_to_the_detected_ones(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text('[routes]\nreview = "openai:gpt-4o"\n')
    routes = runner_config.load(cfg_path, OFFLINE).brain.routes
    assert routes["banter"].model_id == "openai:gpt-4o-mini"
    assert routes["review"].model_id == "openai:gpt-4o"


def test_the_region_is_the_file_then_the_environment(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    probes = runner_config.Probes(env={"OPENAI_API_KEY": "sk", "AWS_REGION": "env-1"})
    options = runner_config.Options(probes=probes)
    cfg_path.write_text("")
    assert runner_config.load(cfg_path, options).brain.aws.region == "env-1"
    cfg_path.write_text('[aws]\nregion = "file-1"\n')
    assert runner_config.load(cfg_path, options).brain.aws.region == "file-1"


def test_owner_and_top_level_family_reach_a_single_network(tmp_path):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(
        'family = "inet6"\n\n'
        '[owner]\nhandle = "ada"\nmasks = ["*!*@ada.example"]\n'
        'accounts = ["ada"]\n\n'
        '[networks.efnet]\nservers = ["irc.example.org"]\n'
    )
    spec = runner_config.load(cfg_path, OFFLINE)
    owner = spec.brain.owner_for("efnet")
    assert (owner.handle, owner.masks, owner.accounts) == (
        "ada",
        ("*!*@ada.example",),
        ("ada",),
    )
    assert spec.relay.networks["efnet"].family == socket.AF_INET6


@pytest.mark.parametrize(
    ("db", "out"),
    [("camosur.db", "camosur-out"), ("state/wren.sqlite3", "state/wren-out")],
)
def test_the_default_out_is_never_a_package_of_a_clone(db, out):
    spec = runner_config.load(None, OFFLINE._replace(db=db))
    assert spec.brain.out == out
    assert not (Path(__file__).parents[2] / spec.brain.out / "__init__.py").exists()


@pytest.mark.parametrize(
    ("host", "name"),
    [("127.0.0.1", "127-0-0-1"), ("::1", "1"), ("irc.example.org", "example")],
)
def test_network_name_of_an_address_keeps_the_whole_address(host, name):
    assert runner_config.derive_network(host) == name
