import json
import re
import socket
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from camosur.brain import context
from camosur.brain.activities import route_shapes
from camosur.brain.config import (
    DEFAULT_IGNORE_PREFIXES,
    OLLAMA_CONTEXT_TOKENS,
    Budget,
    CatchUp,
    Pages,
    Reflection,
    Review,
    Route,
    Slap,
    parse_chattiness,
)
from camosur.brain.persona import Persona
from camosur.runner import config as runner_config
from camosur.runner import report, schema
from camosur.shared.config import ConfigError
from camosur.shared.keys import SCHEDULE_KEY
from camosur.shared.sqlite import Db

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


@pytest.mark.parametrize(
    "model_id",
    [
        "ollama:llama3.2:3b",
        "openai-chat:meta-llama/Llama-3.3-70B",
        "openai-chat:anthropic/claude-haiku-4-5",
        "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    ],
)
def test_auto_discloses_by_model_family_wherever_it_is_hosted(model_id):
    routes = {"banter": Route(model_id, True, 50, 0.0, 0.0)}

    realname = runner_config.effective_realname("wren", "auto", "note", routes)

    assert realname == "wren (note)"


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
    assert set(raw["routes"]) == set(route_shapes())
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
    assert not (Path(__file__).parents[3] / spec.brain.out / "__init__.py").exists()


@pytest.mark.parametrize(
    ("host", "name"),
    [("127.0.0.1", "127-0-0-1"), ("::1", "1"), ("irc.example.org", "example")],
)
def test_network_name_of_an_address_keeps_the_whole_address(host, name):
    assert runner_config.derive_network(host) == name


@pytest.fixture
def no_aws_region(monkeypatch):
    monkeypatch.setattr("boto3.Session", lambda: SimpleNamespace(region_name=None))


def probes(env=None, ollama=None, aws=None):
    return runner_config.Probes(env or {}, lambda host: ollama, lambda env: aws)


NOVA = "us.amazon.nova-pro-v1:0"
BEDROCK_NAMED = {
    "flag": ("", NOVA),
    "file": (f'[routes]\nbanter = "{NOVA}"\n', None),
    "table": (f'[routes]\nbanter = {{ model = "{NOVA}" }}\n', None),
    "one route": (
        f'[routes]\nbanter = "anthropic:claude-haiku-4-5"\nguard = "{NOVA}"\n',
        None,
    ),
}


@pytest.mark.parametrize("named", BEDROCK_NAMED)
def test_a_bedrock_route_without_a_region_stops_the_start(
    tmp_path, no_aws_region, named
):
    text, model = BEDROCK_NAMED[named]
    path = tmp_path / "camosur.toml"
    path.write_text(text)

    with pytest.raises(ConfigError, match=r"set AWS_REGION or \[aws\] region"):
        runner_config.load(path, runner_config.Options(model=model, probes=probes()))

    path.write_text('[aws]\nregion = "file-1"\n' + text)
    runner_config.load(path, runner_config.Options(model=model, probes=probes()))


def test_aws_credentials_without_a_region_are_reported_as_that(tmp_path, no_aws_region):
    options = runner_config.Options(probes=probes(aws=""))
    path = tmp_path / "camosur.toml"
    path.write_text('[networks.efnet]\nservers = ["irc.example.org"]\n')

    spec = runner_config.load(path, options)

    assert spec.brain.offline
    for text in (
        report.render(spec, "none", 200),
        report.banner(spec.relay, spec.brain, {}, None, 200),
    ):
        assert "AWS credentials found but no region" in text
        assert "API_KEY" not in text

    path.write_text(f'[routes]\nguard = "{NOVA}"\n')
    with pytest.raises(ConfigError, match="no region") as raised:
        runner_config.load(path, options)
    assert "API_KEY" not in str(raised.value)


def test_detection_uses_the_configured_region(tmp_path, no_aws_region):
    path = tmp_path / "camosur.toml"
    path.write_text('[aws]\nregion = "file-1"\n')

    spec = runner_config.load(path, runner_config.Options(probes=probes(aws="")))

    assert spec.brain.routes["banter"].model_id == NOVA


OLLAMA = "ollama:llama3.2:3b"
OLLAMA_NAMED = {
    "flag": ("", OLLAMA, None),
    "flag over another": (
        '[routes]\nbanter = "anthropic:claude-haiku-4-5"\n',
        OLLAMA,
        None,
    ),
    "file": (f'[routes]\nbanter = "{OLLAMA}"\n', None, None),
    "table": (f'[routes]\nbanter = {{ model = "{OLLAMA}" }}\n', None, None),
    "detected": ("", None, ["llama3.2:3b"]),
}


@pytest.mark.parametrize("named", OLLAMA_NAMED)
def test_an_ollama_route_without_a_context_size_gets_the_default(tmp_path, named):
    text, model, listed = OLLAMA_NAMED[named]
    path = tmp_path / "camosur.toml"
    path.write_text(text)
    options = runner_config.Options(model=model, probes=probes(ollama=listed))

    routes = runner_config.load(path, options).brain.routes

    assert {r.max_context_tokens for r in routes.values()} == {OLLAMA_CONTEXT_TOKENS}


def test_naming_the_configured_model_by_flag_keeps_its_settings(tmp_path):
    path = tmp_path / "camosur.toml"
    path.write_text(
        f'[routes]\nbanter = {{ model = "{OLLAMA}", max_context_tokens = 4096, '
        "input_usd_per_mtok = 1.5, output_usd_per_mtok = 2.5 }\n"
    )
    options = runner_config.Options(model=OLLAMA, probes=probes())

    banter = runner_config.load(path, options).brain.routes["banter"]

    assert banter.max_context_tokens == 4096
    assert (banter.input_usd_per_mtok, banter.output_usd_per_mtok) == (1.5, 2.5)


def test_local_timezone_accepts_the_posix_leading_colon(monkeypatch):
    monkeypatch.setenv("TZ", ":Europe/Oslo")
    assert runner_config.local_timezone() == "Europe/Oslo"


SUPERVISED = (
    'persona = "persona.toml"\n'
    "[networks.libera]\n"
    'servers = [{ host = "irc.libera.chat", port = 6697, tls = true }]\n'
    'channels = ["##Ada|", "den", "#lobby"]\n'
    "supervised = true\n"
)


def load_supervised(tmp_path, extra):
    cfg_path = tmp_path / "camosur.toml"
    cfg_path.write_text(SUPERVISED + extra)
    (tmp_path / "persona.toml").write_text((runner_config.EXAMPLE_PERSONA).read_text())
    return runner_config.load(cfg_path, OFFLINE)


def test_a_channel_name_keeps_its_own_leading_hash(tmp_path):
    spec = load_supervised(tmp_path, 'owner_accounts = ["Ada"]\n')
    assert spec.channels == {"libera": ("##Ada|", "#den", "#lobby")}
    parsed = runner_config.parse_irc_url("ircs://irc.libera.chat/##Ada|,den,#lobby")
    assert parsed.channels == ("##Ada|", "#den", "#lobby")
    path = runner_config.parse_irc_url("ircs://irc.libera.chat/den,%23%23Ada|")
    assert path.channels == ("#den", "##Ada|")


def test_supervised_reaches_the_relay_with_the_owner_accounts(tmp_path):
    spec = load_supervised(tmp_path, 'owner_accounts = ["Ada"]\n')
    net = spec.relay.networks["libera"]
    assert (net.supervised, net.owner_accounts) == (True, ("Ada",))
    assert "supervised = yes" in report.render(spec, "none", 200)


def test_supervised_takes_the_owner_section_accounts_on_one_network(tmp_path):
    spec = load_supervised(tmp_path, '[owner]\naccounts = ["Ada"]\n')
    assert spec.relay.networks["libera"].owner_accounts == ("Ada",)


def test_supervised_without_owner_accounts_is_rejected(tmp_path):
    with pytest.raises(ConfigError, match="supervised requires owner_accounts"):
        load_supervised(tmp_path, "")
