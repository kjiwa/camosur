import dataclasses
import json

import pytest

from brain.config import Config
from brain.persona import Persona

RAW = {
    "timezone": "America/Los_Angeles",
    "bedrock_region": "us-west-2",
    "owner_handle": "erin",
    "networks": {
        "efnet": {
            "nicks": ["camosur", "camosur_"],
            "owner_masks": ["*!*erin@2001:db8:754:3c??:*"],
            "owner_accounts": ["erin"],
        }
    },
    "routes": {
        name: {
            "model_id": "m1",
            "speaks": name == "banter",
            "max_output_tokens": 300,
            "input_usd_per_mtok": 0.5,
            "output_usd_per_mtok": 2.0,
        }
        for name in ("banter", "guard", "reflection")
    },
    "budget": {
        "usd_per_day": 1.0,
        "usd_per_month": 20.0,
        "soft_ratio": 0.8,
        "lines_per_hour": 30,
    },
}


def test_config_load(tmp_path):
    path = tmp_path / "brain.json"
    path.write_text(json.dumps(RAW))
    config = Config.load(path)
    assert config.default_network == "efnet"
    assert config.nicks_for("efnet") == ("camosur", "camosur_")
    assert config.owner_for("efnet").masks == ("*!*erin@2001:db8:754:3c??:*",)
    assert config.owner_for("efnet").accounts == ("erin",)
    assert config.routes["banter"].max_output_tokens == 300
    assert config.budget.soft_ratio == 0.8


def test_config_load_rejects_a_network_name_that_breaks_keys(tmp_path):
    path = tmp_path / "brain.json"
    path.write_text(json.dumps({**RAW, "networks": {"EF#net": {"nicks": ["x"]}}}))
    with pytest.raises(ValueError, match="network"):
        Config.load(path)


@pytest.mark.parametrize("route", ["banter", "guard", "reflection"])
def test_config_load_fails_when_a_required_route_is_missing(tmp_path, route):
    raw = {**RAW, "routes": {k: v for k, v in RAW["routes"].items() if k != route}}
    path = tmp_path / "brain.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match=route):
        Config.load(path)


def test_config_is_frozen(tmp_path):
    path = tmp_path / "brain.json"
    path.write_text(json.dumps(RAW))
    config = Config.load(path)
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.owner_handle = "x"
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.budget.usd_per_day = 5


def test_persona_signoffs_are_sentence_case_without_exclamations(persona):
    assert persona.signoff
    for line in persona.signoff:
        assert line[0].isupper()
        assert "!" not in line


def test_persona_camp_lines_are_sentence_case_without_exclamations(persona):
    assert persona.camp
    for line in persona.camp:
        assert line[0].isupper()
        assert "!" not in line


def test_persona_schema_and_example(persona):
    assert persona.name == "wren"
    assert persona.samples
    assert persona.west_marches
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


def test_persona_invalid_toml_reports_path(tmp_path):
    p = tmp_path / "persona.toml"
    p.write_text("name = [unclosed\n")
    with pytest.raises(ValueError, match="invalid TOML"):
        Persona.load(p)


def test_persona_is_ascii(persona):
    text = repr(persona)
    assert text.isascii()


def test_config_status_is_none_when_absent(tmp_path):
    path = tmp_path / "brain.json"
    path.write_text(json.dumps(RAW))
    assert Config.load(path).status is None


def test_config_load_reads_the_status_page(tmp_path):
    raw = {**RAW, "status": {"url": "https://example.test", "parameter": "/k"}}
    path = tmp_path / "brain.json"
    path.write_text(json.dumps(raw))
    status = Config.load(path).status
    assert (status.url, status.parameter) == ("https://example.test", "/k")


def test_bedrock_function_is_optional(tmp_path):
    path = tmp_path / "brain.json"
    path.write_text(json.dumps(RAW))
    assert Config.load(path).bedrock_function == ""
    assert Config.load(path).weather_function == ""
    path.write_text(
        json.dumps(
            {
                **RAW,
                "bedrock_function": "camosur-converse",
                "weather_function": "camosur-weather",
            }
        )
    )
    loaded = Config.load(path)
    assert loaded.bedrock_function == "camosur-converse"
    assert loaded.weather_function == "camosur-weather"


def test_log_group_and_status_bucket_are_optional(tmp_path):
    path = tmp_path / "brain.json"
    path.write_text(json.dumps(RAW))
    config = Config.load(path)
    assert config.log_group == ""
    assert config.status is None
    status = {"url": "https://s.test", "parameter": "/k", "bucket": "b"}
    path.write_text(
        json.dumps({**RAW, "log_group": "/camosur/relay", "status": status})
    )
    config = Config.load(path)
    assert config.log_group == "/camosur/relay"
    assert config.status.bucket == "b"
    status = {"url": "https://s.test", "parameter": "/k"}
    path.write_text(json.dumps({**RAW, "status": status}))
    assert Config.load(path).status.bucket == ""


def test_catchup_half_lives_default_and_load(tmp_path):
    path = tmp_path / "brain.json"
    path.write_text(json.dumps(RAW))
    default = Config.load(path).catchup
    assert (default.age_half_life_hours, default.lines_half_life) == (12.0, 14.0)
    path.write_text(
        json.dumps(
            {**RAW, "catchup": {"age_half_life_hours": 6, "lines_half_life": 20}}
        )
    )
    loaded = Config.load(path).catchup
    assert (loaded.age_half_life_hours, loaded.lines_half_life) == (6, 20)


def test_route_max_context_tokens_and_price_resolution(tmp_path):
    routes = {
        **RAW["routes"],
        "banter": {
            "model_id": "us.amazon.nova-lite-v1:0",
            "speaks": True,
            "max_output_tokens": 300,
            "max_context_tokens": 4096,
        },
        "local": {
            "model_id": "ollama:llama3.2:3b",
            "speaks": False,
            "max_output_tokens": 100,
        },
    }
    path = tmp_path / "brain.json"
    path.write_text(json.dumps({**RAW, "routes": routes}))
    config = Config.load(path)
    assert config.routes["banter"].max_context_tokens == 4096
    assert (
        config.routes["banter"].input_usd_per_mtok,
        config.routes["banter"].output_usd_per_mtok,
    ) == pytest.approx((0.06, 0.24))
    assert (
        config.routes["local"].input_usd_per_mtok,
        config.routes["local"].output_usd_per_mtok,
    ) == (0.0, 0.0)


@pytest.mark.parametrize("bad", [0, -10, True, "4096"])
def test_route_rejects_invalid_max_context_tokens(tmp_path, bad):
    routes = {
        **RAW["routes"],
        "banter": {**RAW["routes"]["banter"], "max_context_tokens": bad},
    }
    path = tmp_path / "brain.json"
    path.write_text(json.dumps({**RAW, "routes": routes}))
    with pytest.raises(ValueError, match="max_context_tokens"):
        Config.load(path)


def test_route_requires_prices_when_unknown_to_genai_prices(tmp_path):
    routes = {
        **RAW["routes"],
        "banter": {
            "model_id": "unknown.model-v1:0",
            "speaks": True,
            "max_output_tokens": 100,
        },
    }
    path = tmp_path / "brain.json"
    path.write_text(json.dumps({**RAW, "routes": routes}))
    with pytest.raises(ValueError, match="missing prices"):
        Config.load(path)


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
        Config.from_dict({**RAW, "ignore_prefixes": "!"})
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
        {"trout_chance": True},
        {"cooldown_seconds": -1},
        {"cooldown_seconds": True},
        {"unknown": 1},
    ):
        with pytest.raises(ValueError, match="slap"):
            Config.from_dict({**RAW, "slap": bad})


def test_reflection_config_defaults_disabled_and_validation():
    cfg = Config.from_dict(RAW)
    assert cfg.reflection.enabled is True
    assert cfg.reflection.at == "04:30"
    assert cfg.reflection.lookback_hours == 26.0
    assert cfg.reflection.max_events == 1500

    no_reflect_routes = {k: v for k, v in RAW["routes"].items() if k != "reflection"}
    disabled = Config.from_dict(
        {
            **RAW,
            "routes": no_reflect_routes,
            "reflection": {
                "enabled": False,
                "at": "05:45",
                "lookback_hours": 12,
                "max_events": 500,
            },
        }
    )
    assert disabled.reflection.enabled is False
    assert disabled.reflection.at == "05:45"
    assert disabled.reflection.lookback_hours == 12.0
    assert disabled.reflection.max_events == 500

    for bad in (
        {"enabled": "yes"},
        {"at": "25:00"},
        {"at": "4:30"},
        {"lookback_hours": 0},
        {"max_events": 0},
        {"max_events": True},
        {"unknown": 1},
    ):
        with pytest.raises(ValueError, match="reflection"):
            Config.from_dict({**RAW, "reflection": bad})


def test_review_config_defaults_and_validation():
    cfg = Config.from_dict(RAW)
    assert (cfg.review.checks_per_day, cfg.review.trust) == (3, 0.9)
    assert (cfg.review.max_calls, cfg.review.requests_per_minute) == (30, 10)
    assert "review" not in cfg.routes
    assert cfg.review.bucket == ""
    assert (cfg.review.chattiness_floor, cfg.review.chattiness_ceiling) == (2, 5)

    custom = Config.from_dict(
        {
            **RAW,
            "routes": {**RAW["routes"], "review": RAW["routes"]["guard"]},
            "review": {
                "checks_per_day": 5,
                "trust": 1,
                "max_calls": 8,
                "requests_per_minute": 4,
                "bucket": "data-bucket",
                "chattiness_floor": "shy",
                "chattiness_ceiling": 4,
            },
        }
    )
    assert (custom.review.chattiness_floor, custom.review.chattiness_ceiling) == (1, 4)
    assert custom.review.bucket == "data-bucket"
    assert custom.review.trust == 1.0
    assert (custom.review.checks_per_day, custom.review.max_calls) == (5, 8)
    assert "review" in custom.routes

    for bad in (
        {"checks_per_day": -1},
        {"checks_per_day": True},
        {"trust": 1.5},
        {"trust": 0},
        {"max_calls": 0},
        {"requests_per_minute": 0},
        {"bucket": 3},
        {"chattiness_floor": "loud"},
        {"chattiness_ceiling": 9},
        {"chattiness_floor": "lively", "chattiness_ceiling": "quiet"},
        {"unknown": 1},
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


def test_link_titles_default_override_and_validation():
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

    with pytest.raises(ValueError, match="link_titles"):
        Config.from_dict({**RAW, "link_titles": "yes"})
    with pytest.raises(ValueError, match="link_titles"):
        Config.from_dict(
            {
                **RAW,
                "networks": {"efnet": {**RAW["networks"]["efnet"], "link_titles": 1}},
            }
        )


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

    with pytest.raises(ValueError, match="calendars"):
        Config.from_dict({**RAW, "calendars": "US"})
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
