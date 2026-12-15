import time as walltime
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from botocore.exceptions import ClientError

from camosur.brain import links
from camosur.brain.commands import run
from camosur.brain.config import Pages
from camosur.brain.links import PAGE_UNAVAILABLE
from camosur.brain.tests.commands_support import (
    CONFIG,
    ask,
)
from camosur.irc.message import split


def at(hour, minute=0, day=20):
    return datetime(2026, 11, day, hour, minute, tzinfo=ZoneInfo("America/Los_Angeles"))


def test_status_here_names_the_end_of_the_session_and_the_window(store):
    store.update_presence(
        "efnet",
        {
            "here": True,
            "until": "2026-11-20T20:45:00",
            "window_end": "2026-11-20T23:00:00",
        },
    )
    assert ask(store, "status", at(20)) == ["here until 20:45; window ends 23:00"]


def test_status_away_resting_names_the_end_of_the_rest(store):
    store.update_presence(
        "efnet", {"here": False, "rested_until": "2026-11-20T20:33:00"}
    )
    assert ask(store, "status", at(20)) == ["away, resting until 20:33"]


def test_status_away_names_the_next_window(store):
    assert ask(store, "status", at(23, 30, 20)) == ["away; next window Sat 10:00"]
    assert ask(store, "status", at(14, 0, 20)) == ["away; next window 19:00"]
    store.update_presence(
        "efnet", {"here": False, "rested_until": "2026-11-20T08:00:00"}
    )
    assert ask(store, "status", at(8, 30, 20)) == ["away; next window 09:00"]


def test_status_with_no_windows_says_so(store):
    result = run(store, CONFIG, at(20), "status")
    assert result.lines == ["away; no window scheduled"]


def test_status_inside_an_open_window_says_it_answers_when_addressed(store):
    assert ask(store, "status", at(20, 0, 20)) == [
        "away; window open until 23:00, answers when addressed"
    ]


PAGE_CONFIG = replace(CONFIG, pages=Pages("https://example.test", key="ssm:/k"))


class FakeSsm:
    def __init__(self, parameters):
        self.parameters = parameters

    def get_parameter(self, Name, WithDecryption):
        if Name not in self.parameters:
            raise ClientError({"Error": {"Code": "ParameterNotFound"}}, "GetParameter")
        return {"Parameter": {"Value": self.parameters[Name]}}


def use_ssm(monkeypatch, parameters):
    """The configs the SSM clients were built with."""
    configs = []

    def build_client(name, config=None, region_name=None):
        configs.append(config)
        return FakeSsm(parameters)

    monkeypatch.setattr("boto3.client", build_client)
    return configs


def test_status_appends_a_sign_in_link_when_the_page_is_configured(store, monkeypatch):
    configs = use_ssm(monkeypatch, {"/k": "secret\n"})
    first, page = ask(store, "status", config=PAGE_CONFIG)
    assert first.startswith("away")
    prefix = "page: https://example.test/signin#token="
    assert page.startswith(prefix)
    token = page.removeprefix(prefix)
    expiry = int(token.partition(".")[0])
    assert token == links.issue(b"secret", expiry - links.TOKEN_TTL_SECONDS, 7 * 86400)
    assert walltime.time() + 6 * 86400 < expiry < walltime.time() + 8 * 86400
    assert [(c.connect_timeout, c.read_timeout) for c in configs] == [(5, 10)]


def test_the_token_matches_the_vector_the_status_page_accepts():
    assert links.issue(b"test-signing-key", 1_800_000_000, 60) == (
        "1800000060.2fb32fb0678c9c0753cfae1a2e875fe0684806e33455eb707607d0a547c96722"
    )


def test_the_scoped_token_matches_the_vector_the_review_page_accepts():
    assert links.issue(
        b"test-signing-key", 1_800_000_000, 60, scope="review/2026-01-01T0000Z"
    ) == ("1800000060.461b68b76eeefef90a04a609093a6905e7ac8288a01e25661b9a4819721ef8cb")


def test_status_link_is_one_irc_chunk(store, monkeypatch):
    use_ssm(monkeypatch, {"/k": "secret\n"})
    for line in ask(store, "status", config=PAGE_CONFIG):
        assert len(split(line)) == 1


def test_status_says_the_page_is_unavailable_when_the_key_cannot_be_read(
    store, monkeypatch
):
    use_ssm(monkeypatch, {})
    assert ask(store, "status", config=PAGE_CONFIG)[1:] == [PAGE_UNAVAILABLE]


def test_status_has_no_page_line_without_a_page(store):
    assert len(ask(store, "status")) == 1


def test_status_multi_network_matches_presence(store):
    from camosur.brain.config import NetworkConfig

    multi = replace(
        CONFIG,
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ()),
            "tilde": NetworkConfig("tilde", ("camosur",), ()),
        },
    )
    assert ask(store, "status", at(20), config=multi) == ask(
        store, "presence", at(20), config=multi
    )
