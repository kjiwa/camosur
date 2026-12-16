import dataclasses

import pytest

from camosur.brain import activities
from camosur.brain.activities import route_shapes
from camosur.brain.config import Config, RouteShape
from camosur.brain.persona import Persona

PERSONA_MINIMAL = (
    'name = "wren"\nvoice = "v"\nbackground = "b"\ninterests = ["a"]\n'
    'typing = "t"\nsamples = ["s"]\nnever = ["n"]\n'
)
PRICED = {"model": "m1", "input_usd_per_mtok": 0.5, "output_usd_per_mtok": 2.0}
RAW = {
    "timezone": "America/Los_Angeles",
    "owner": {"handle": "erin"},
    "aws": {"region": "us-west-2"},
    "networks": {
        "efnet": {
            "nicks": ["camosur", "camosur_"],
            "owner_masks": ["*!*erin@2001:db8:754:3c??:*"],
            "owner_accounts": ["erin"],
        }
    },
    "routes": {"banter": PRICED},
    "budget": {
        "usd_per_day": 1.0,
        "usd_per_month": 20.0,
        "soft_ratio": 0.8,
        "lines_per_hour": 30,
    },
}


def test_config_from_dict():
    config = Config.from_dict(RAW)
    assert config.default_network == "efnet"
    assert config.nicks_for("efnet") == ("camosur", "camosur_")
    assert config.owner_for("efnet").masks == ("*!*erin@2001:db8:754:3c??:*",)
    assert config.owner_for("efnet").accounts == ("erin",)
    assert config.owner_handle == "erin"
    assert config.budget.soft_ratio == 0.8


def test_the_owner_handle_is_stored_as_commands_fold_it():
    config = Config.from_dict({**RAW, "owner": {"handle": "Erin"}})

    assert config.owner_handle == "erin"


def test_config_rejects_a_network_name_that_breaks_keys():
    with pytest.raises(ValueError, match="network"):
        Config.from_dict({**RAW, "networks": {"EF#net": {"nicks": ["x"]}}})


def test_routes_take_their_shape_from_their_name_and_fall_back_to_banter():
    routes = Config.from_dict(RAW).routes
    fallbacks = {n for n, shape in route_shapes().items() if shape.fallback}
    assert set(routes) == {"banter", *fallbacks}
    assert {r.model_id for r in routes.values()} == {"m1"}
    shapes = {n: (r.speaks, r.max_output_tokens) for n, r in routes.items()}
    assert shapes == {
        "banter": (True, 300),
        "guard": (False, 30),
        "reflection": (False, 4000),
        "west_marches": (True, 400),
    }


class Declaring:
    routes = {"quiz": RouteShape(True, 250, fallback=True)}


def test_a_route_an_activity_declares_loads_and_falls_back_to_banter(monkeypatch):
    monkeypatch.setattr(activities, "activities", lambda: (Declaring(),))
    routes = Config.from_dict(RAW).routes
    assert routes["quiz"].model_id == routes["banter"].model_id
    assert (routes["quiz"].speaks, routes["quiz"].max_output_tokens) == (True, 250)


def test_a_route_no_activity_declares_is_unknown(monkeypatch):
    monkeypatch.setattr(activities, "activities", lambda: ())
    with pytest.raises(ValueError, match="unknown route 'quiz'"):
        Config.from_dict({**RAW, "routes": {"banter": PRICED, "quiz": PRICED}})


def test_two_activities_cannot_declare_one_route(monkeypatch):
    monkeypatch.setattr(activities, "activities", lambda: (Declaring(), Declaring()))
    with pytest.raises(ValueError, match="'quiz' is declared twice"):
        route_shapes()


def test_a_set_route_keeps_its_own_model_and_banter_is_required():
    guard = {**PRICED, "model": "m2"}
    routes = Config.from_dict(
        {**RAW, "routes": {"banter": PRICED, "guard": guard, "review": guard}}
    ).routes
    assert (routes["guard"].model_id, routes["reflection"].model_id) == ("m2", "m1")
    assert (routes["review"].speaks, routes["review"].max_output_tokens) == (False, 600)
    with pytest.raises(ValueError, match="banter"):
        Config.from_dict({**RAW, "routes": {"guard": guard}})
    with pytest.raises(ValueError, match="unknown route"):
        Config.from_dict({**RAW, "routes": {"banter": PRICED, "local": PRICED}})


def test_config_is_frozen():
    config = Config.from_dict(RAW)
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.owner_handle = "x"
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.budget.usd_per_day = 5


def test_persona_signoffs_are_sentence_case_without_exclamations(persona):
    assert persona.signoff
    for line in persona.signoff:
        assert line[0].isupper()
        assert "!" not in line


def test_persona_paused_lines_are_sentence_case_without_exclamations(persona):
    assert persona.activity_lines("west_marches", "paused")
    for line in persona.activity_lines("west_marches", "paused"):
        assert line[0].isupper()
        assert "!" not in line


def test_persona_schema_and_example(persona):
    assert persona.name == "wren"
    assert persona.samples
    assert persona.activity_prompt("west_marches")
    assert persona.background
    assert persona.signoff
    assert repr(persona).isascii()


@pytest.mark.parametrize(
    ("table", "key"),
    [
        ('[sheet]\nvoice = "hi"\n', "sheet"),
        ('[sheet.people]\nbob = "nice"\n', "sheet"),
        ('[people]\nbob = "nice"\n', "people"),
    ],
)
def test_persona_validation_errors_are_actionable(tmp_path, table, key):
    p = tmp_path / "persona.toml"
    p.write_text(f'{table}[lines]\nsignoff = ["bye"]\n')
    with pytest.raises(ValueError) as exc:
        Persona.load(p)
    msg = str(exc.value)
    assert f"unknown key {key!r}" in msg
    assert "name:" in msg


def test_persona_rejects_bad_nick_non_ascii_and_unknown_keys(tmp_path):
    p = tmp_path / "persona.toml"
    p.write_text(
        'name = "bad nick"\n'
        'voice = "caf\u00e9"\n'
        'background = "bg"\n'
        'interests = ["a"]\n'
        'typing = "short"\n'
        'samples = ["hi"]\n'
        'never = ["no"]\n'
        "extra = 1\n"
        '[lines]\nsignoff = ["bye"]\n'
    )
    with pytest.raises(ValueError) as exc:
        Persona.load(p)
    msg = str(exc.value)
    assert "IRC nick" in msg
    assert "voice: must be ASCII" in msg
    assert "unknown key 'extra'" in msg


def test_persona_camp_moved_to_its_activity(tmp_path):
    p = tmp_path / "persona.toml"
    p.write_text(PERSONA_MINIMAL + '[lines]\nsignoff = ["bye"]\ncamp = ["x"]\n')
    with pytest.raises(ValueError, match="unknown key 'camp'"):
        Persona.load(p)


def test_an_activity_key_is_a_string_or_a_list_of_ascii_strings(tmp_path):
    p = tmp_path / "persona.toml"
    p.write_text(
        PERSONA_MINIMAL
        + '[lines]\nsignoff = ["bye"]\n'
        + '[activities.g]\nprompt = "p"\ncamp = ["a", "b"]\nbad = 3\nworse = []\n'
    )
    with pytest.raises(ValueError) as exc:
        Persona.load(p)
    msg = str(exc.value)
    assert "activities.g.bad: must be a string or a list of strings" in msg
    assert "activities.g.worse: must be a non-empty list of strings" in msg
    assert "camp" not in msg
    p.write_text(
        PERSONA_MINIMAL + '[lines]\nsignoff = ["bye"]\n[activities.g]\nprompt = ["p"]\n'
    )
    with pytest.raises(ValueError, match="activities.g.prompt: must be a string$"):
        Persona.load(p)
    p.write_text(
        PERSONA_MINIMAL
        + '[lines]\nsignoff = ["bye"]\n[activities.g]\nprompt = "p"\ncamp = ["a", "b"]\none = "c"\n'
    )
    loaded = Persona.load(p)
    assert loaded.activity_lines("g", "camp") == ("a", "b")
    assert loaded.activity_lines("g", "one") == ("c",)
    assert loaded.activity_lines("g", "none") == ()
    assert loaded.activity_prompt("g") == "p"


def test_persona_invalid_toml_reports_path(tmp_path):
    p = tmp_path / "persona.toml"
    p.write_text("name = [unclosed\n")
    with pytest.raises(ValueError, match="invalid TOML"):
        Persona.load(p)


def test_persona_is_ascii(persona):
    text = repr(persona)
    assert text.isascii()


def test_pages_url_derives_from_listen_for_a_directory_out():
    assert Config.from_dict(RAW).pages.url == ""
    local = Config.from_dict({**RAW, "out": "state/camosur"})
    assert local.pages.url == "http://127.0.0.1:8000"
    assert local.pages.parameter == ""
    listening = Config.from_dict({**RAW, "out": "d", "pages": {"listen": "[::1]:9"}})
    assert listening.pages.url == "http://[::1]:9"
    named = {"url": "https://example.test/", "key": "ssm:/k"}
    hosted = Config.from_dict({**RAW, "out": "s3://bucket/p", "pages": named})
    assert (hosted.pages.url, hosted.pages.parameter) == ("https://example.test", "/k")
    with pytest.raises(ValueError, match="pages.url is required"):
        Config.from_dict({**RAW, "out": "s3://bucket"})


@pytest.mark.parametrize("host", ["0.0.0.0", "[::]", "::", "0:0:0:0:0:0:0:0"])
def test_a_wildcard_listen_address_never_becomes_a_link(host):
    raw = {**RAW, "out": "d", "pages": {"listen": f"{host}:8000"}}
    with pytest.raises(ValueError, match="pages.url is required"):
        Config.from_dict(raw)
    named = {**raw["pages"], "url": "http://bot.example.test:8000"}
    assert Config.from_dict({**raw, "pages": named}).pages.url == named["url"]


def test_aws_settings_default_to_empty():
    assert Config.from_dict({**RAW, "aws": {}}).aws.log_group == ""
    aws = {
        "region": "r",
        "converse_function": "camosur-converse",
        "weather_function": "camosur-weather",
        "log_group": "/camosur/relay",
    }
    assert vars(Config.from_dict({**RAW, "aws": aws}).aws) == aws


def test_catchup_half_lives_default_and_load():
    default = Config.from_dict(RAW).catchup
    assert (default.age_half_life_hours, default.lines_half_life) == (12.0, 14.0)
    loaded = Config.from_dict(
        {**RAW, "catchup": {"age_half_life_hours": 6, "lines_half_life": 20}}
    ).catchup
    assert (loaded.age_half_life_hours, loaded.lines_half_life) == (6, 20)


def test_route_max_context_tokens_and_price_resolution():
    routes = {
        "banter": {"model": "us.amazon.nova-lite-v1:0", "max_context_tokens": 4096},
        "guard": "ollama:llama3.2:3b",
    }
    config = Config.from_dict({**RAW, "routes": routes})
    assert config.routes["banter"].max_context_tokens == 4096
    assert config.routes["reflection"].max_context_tokens == 4096
    assert (
        config.routes["banter"].input_usd_per_mtok,
        config.routes["banter"].output_usd_per_mtok,
    ) == pytest.approx((0.06, 0.24))
    assert (
        config.routes["guard"].input_usd_per_mtok,
        config.routes["guard"].output_usd_per_mtok,
    ) == (0.0, 0.0)


@pytest.mark.parametrize("bad", [0, -10])
def test_route_rejects_invalid_max_context_tokens(bad):
    routes = {"banter": {**PRICED, "max_context_tokens": bad}}
    with pytest.raises(ValueError, match="max_context_tokens"):
        Config.from_dict({**RAW, "routes": routes})


def test_route_requires_prices_when_unknown_to_genai_prices():
    with pytest.raises(ValueError, match="missing prices"):
        Config.from_dict({**RAW, "routes": {"banter": "unknown.model-v1:0"}})


def test_ignore_prefixes_default_override_and_validation(tmp_path):
    cfg = Config.from_dict(RAW)
    assert cfg.ignore_prefixes == ("!", ".")
    assert cfg.ignore_prefixes_for("efnet") == ("!", ".")

    overridden = Config.from_dict(
        {
            **RAW,
            "ignore_prefixes": ["!", ".", "?"],
            "networks": {"efnet": {**RAW["networks"]["efnet"], "ignore_prefixes": []}},
        }
    )
    assert overridden.ignore_prefixes == ("!", ".", "?")
    assert overridden.ignore_prefixes_for("efnet") == ()

    with pytest.raises(ValueError, match="ignore_prefixes"):
        Config.from_dict({**RAW, "ignore_prefixes": [""]})


def test_slap_config_defaults_and_validation():
    cfg = Config.from_dict(RAW)
    assert cfg.slap.trout_chance == 0.15
    assert cfg.slap.cooldown_seconds == 15

    custom = Config.from_dict(
        {**RAW, "slap": {"trout_chance": 0.5, "cooldown_seconds": 0}}
    )
    assert custom.slap.trout_chance == 0.5
    assert custom.slap.cooldown_seconds == 0

    for bad in (
        {"trout_chance": -0.1},
        {"trout_chance": 1.1},
        {"cooldown_seconds": -1},
    ):
        with pytest.raises(ValueError, match="slap"):
            Config.from_dict({**RAW, "slap": bad})


def test_reflection_config_defaults_and_validation():
    cfg = Config.from_dict(RAW)
    assert cfg.reflection.at == "04:30"
    assert cfg.reflection.lookback_hours == 26.0
    assert cfg.reflection.max_events == 1500

    custom = Config.from_dict(
        {
            **RAW,
            "reflection": {"at": "05:45", "lookback_hours": 12, "max_events": 500},
        }
    )
    assert custom.reflection.at == "05:45"
    assert custom.reflection.lookback_hours == 12.0
    assert custom.reflection.max_events == 500

    for bad in (
        {"at": "25:00"},
        {"at": "4:30"},
        {"lookback_hours": 0},
        {"max_events": 0},
    ):
        with pytest.raises(ValueError, match="reflection"):
            Config.from_dict({**RAW, "reflection": bad})


def test_review_config_defaults_and_validation():
    cfg = Config.from_dict(RAW)
    assert (cfg.review.checks_per_day, cfg.review.trust) == (3, 0.9)
    assert (cfg.review.max_calls, cfg.review.requests_per_minute) == (30, 10)
    assert "review" not in cfg.routes
    assert (cfg.review.chattiness_floor, cfg.review.chattiness_ceiling) == (2, 5)

    custom = Config.from_dict(
        {
            **RAW,
            "routes": {**RAW["routes"], "review": PRICED},
            "review": {
                "checks_per_day": 5,
                "trust": 1,
                "max_calls": 8,
                "requests_per_minute": 4,
                "chattiness_floor": "shy",
                "chattiness_ceiling": 4,
            },
        }
    )
    assert (custom.review.chattiness_floor, custom.review.chattiness_ceiling) == (1, 4)
    assert custom.review.trust == 1.0
    assert (custom.review.checks_per_day, custom.review.max_calls) == (5, 8)
    assert "review" in custom.routes

    for bad in (
        {"checks_per_day": -1},
        {"trust": 1.5},
        {"trust": 0},
        {"max_calls": 0},
        {"requests_per_minute": 0},
        {"chattiness_floor": "loud"},
        {"chattiness_ceiling": 9},
        {"chattiness_floor": "lively", "chattiness_ceiling": "quiet"},
    ):
        with pytest.raises(ValueError, match="review"):
            Config.from_dict({**RAW, "review": bad})


def test_default_chattiness_global_override_and_validation():
    cfg = Config.from_dict(RAW)
    assert cfg.default_chattiness == 3
    assert cfg.default_chattiness_for("efnet") == 3

    custom = Config.from_dict(
        {
            **RAW,
            "default_chattiness": "quiet",
            "networks": {
                "efnet": {**RAW["networks"]["efnet"], "default_chattiness": "chatty"}
            },
        }
    )
    assert custom.default_chattiness == 2
    assert custom.default_chattiness_for("efnet") == 4

    with pytest.raises(ValueError, match="default_chattiness"):
        Config.from_dict({**RAW, "default_chattiness": "loud"})


def test_link_titles_default_and_override():
    cfg = Config.from_dict(RAW)
    assert cfg.link_titles is True
    assert cfg.link_titles_for("efnet") is True
    assert cfg.link_titles_for("other") is True

    overridden = Config.from_dict(
        {
            **RAW,
            "link_titles": False,
            "networks": {"efnet": {**RAW["networks"]["efnet"], "link_titles": True}},
        }
    )
    assert overridden.link_titles is False
    assert overridden.link_titles_for("efnet") is True
    assert overridden.link_titles_for("other") is False


def test_calendars_default_override_and_validation():
    cfg = Config.from_dict(RAW)
    assert cfg.calendars == ()
    assert cfg.calendars_for("efnet") == ()
    assert cfg.calendars_for("other") == ()

    overridden = Config.from_dict(
        {
            **RAW,
            "calendars": ["us", "intl"],
            "networks": {"efnet": {**RAW["networks"]["efnet"], "calendars": ["ca"]}},
        }
    )
    assert overridden.calendars == ("US", "INTL")
    assert overridden.calendars_for("efnet") == ("CA",)
    assert overridden.calendars_for("other") == ("US", "INTL")

    with pytest.raises(ValueError, match="unknown calendar"):
        Config.from_dict({**RAW, "calendars": ["JP"]})
    with pytest.raises(ValueError, match="unknown calendar"):
        Config.from_dict(
            {
                **RAW,
                "networks": {
                    "efnet": {**RAW["networks"]["efnet"], "calendars": ["XX"]}
                },
            }
        )
