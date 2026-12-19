"""Every malformed configuration ends in one `error:` line naming the file, never a traceback."""

import json
import sys

import pytest

from camosur.runner import main as runner

NETWORK = '[networks.efnet]\nservers = ["irc.example.org"]\n'


def top(line: str) -> str:
    return f"{line}\n{NETWORK}"


def table(body: str) -> str:
    return f"{NETWORK}\n{body}\n"


def network(line: str) -> str:
    return f'[networks.efnet]\nservers = ["irc.example.org"]\n{line}\n'


def server(entry: str) -> str:
    return f"[networks.efnet]\nservers = [{entry}]\n"


MALFORMED_TOML = {
    "syntax": "[networks\n",
    "timezone unknown": top('timezone = "Nowhere/City"'),
    "timezone a number": top("timezone = 5"),
    "timezone empty path": top('timezone = "../up"'),
    "persona missing": top('persona = "absent.toml"'),
    "persona a number": top("persona = 5"),
    "persona a directory": top('persona = "."'),
    "db a number": top("db = 5"),
    "db in a missing directory": top('db = "/nonexistent/dir/c.db"'),
    "out a number": top("out = 5"),
    "out without a bucket": top('out = "s3://"'),
    "out s3 without a pages url": top('out = "s3://bucket"'),
    "out unknown scheme": top('out = "ftp://host/path"'),
    "pages a number": top("pages = 5"),
    "pages listen": table('[pages]\nlisten = "nope"'),
    "pages listen port": table('[pages]\nlisten = "127.0.0.1:99999"'),
    "pages key": table('[pages]\nkey = "plaintext"'),
    "pages url": table('[pages]\nurl = "example.org"'),
    "owner a number": top("owner = 5"),
    "owner handle": table("[owner]\nhandle = 5"),
    "owner masks": table('[owner]\nmasks = "a"'),
    "owner accounts": table("[owner]\naccounts = 5"),
    "networks a number": "networks = 5\n",
    "networks none": 'timezone = "UTC"\n',
    "network a number": "[networks]\nefnet = 5\n",
    "network name": '[networks."Bad Name"]\nservers = ["a"]\n',
    "servers missing": '[networks.efnet]\nchannels = ["#a"]\n',
    "servers a number": "[networks.efnet]\nservers = 5\n",
    "server a number": server("5"),
    "server without host": server("{ port = 1 }"),
    "server host": server("{ host = 5 }"),
    "server port text": server('{ host = "a", port = "x" }'),
    "server port range": server('{ host = "a", port = 70000 }'),
    "server tls": server('{ host = "a", tls = "yes" }'),
    "server fingerprint": server('{ host = "a", fingerprint = "zz" }'),
    "channels": network("channels = [5]"),
    "nicks": network("nicks = 5"),
    "realname": network("realname = 5"),
    "family unknown": network('family = "ipx"'),
    "family a number": top("family = 5"),
    "disclosure": top('disclosure = "off"'),
    "ident": network('ident = "yes"'),
    "botlist": network('botlist = "yes"'),
    "botlist without maintainer": network("botlist = true"),
    "sasl password": network('sasl_password = "x"'),
    "sasl over plain": server('{ host = "a", tls = false }')
    + 'sasl_username = "ada"\n',
    "routes a number": top("routes = 5"),
    "route a number": table("[routes]\nbanter = 5"),
    "route provider": table('[routes]\nbanter = "groq:llama-3.3-70b"'),
    "route without a model": table("[routes.banter]\nmax_context_tokens = 5"),
    "route model": table("[routes.banter]\nmodel = 5"),
    "route unknown name": table('[routes]\nchatter = "openai:gpt-4o-mini"'),
    "route price": table(
        '[routes.banter]\nmodel = "openai:m"\ninput_usd_per_mtok = "a"'
    ),
    "route context": table(
        '[routes.banter]\nmodel = "openai:gpt-4o-mini"\nmax_context_tokens = 0'
    ),
    "route without prices": table('[routes]\nbanter = "openai:no-such-model"'),
    "budget a number": top("budget = 5"),
    "budget text": table('[budget]\nusd_per_day = "1"'),
    "budget fraction": table("[budget]\nlines_per_hour = 1.5"),
    "budget negative": table("[budget]\nusd_per_day = -1"),
    "catchup a number": top("catchup = 5"),
    "catchup text": table('[catchup]\nlines_half_life = "a"'),
    "catchup zero": table("[catchup]\nage_half_life_hours = 0"),
    "slap a number": top("slap = 5"),
    "slap chance text": table('[slap]\ntrout_chance = "x"'),
    "slap chance range": table("[slap]\ntrout_chance = 2.0"),
    "slap cooldown": table("[slap]\ncooldown_seconds = -1"),
    "reflection a number": top("reflection = 5"),
    "reflection at type": table("[reflection]\nat = 5"),
    "reflection at range": table('[reflection]\nat = "25:00"'),
    "reflection lookback": table("[reflection]\nlookback_hours = 0"),
    "reflection events": table("[reflection]\nmax_events = 0"),
    "reflection enabled is gone": table("[reflection]\nenabled = false"),
    "review a number": top("review = 5"),
    "review checks": table("[review]\nchecks_per_day = -1"),
    "review trust": table("[review]\ntrust = 2"),
    "review calls": table("[review]\nmax_calls = 0"),
    "review level": table('[review]\nchattiness_floor = "loud"'),
    "review levels crossed": table(
        '[review]\nchattiness_floor = "lively"\nchattiness_ceiling = "shy"'
    ),
    "review bucket is gone": table('[review]\nbucket = "b"'),
    "aws a number": top("aws = 5"),
    "aws region": table("[aws]\nregion = 5"),
    "aws function without a region": table('[aws]\nconverse_function = "fn"'),
    "chattiness word": top('default_chattiness = "loud"'),
    "chattiness array": top("default_chattiness = [1]"),
    "link titles": top('link_titles = "yes"'),
    "calendars text": top('calendars = "US"'),
    "calendars unknown": top('calendars = ["JP"]'),
    "calendars numbers": top("calendars = [5]"),
    "ignore prefixes text": top('ignore_prefixes = "!"'),
    "ignore prefixes empty": top('ignore_prefixes = [""]'),
    "owner_handle is gone": top('owner_handle = "ada"'),
    "bedrock_region is gone": top('bedrock_region = "x"'),
    "map is gone": table('[map]\nurl = "https://example.org"'),
}

MALFORMED_JSON = {
    "json syntax": "{",
    "json array": "[]",
    "json null": json.dumps({"timezone": None}),
    "json status is gone": json.dumps({"status": {"url": "u", "parameter": "p"}}),
}

CASES = [
    *((name, "camosur.toml", text.encode()) for name, text in MALFORMED_TOML.items()),
    *((name, "camosur.json", text.encode()) for name, text in MALFORMED_JSON.items()),
    ("not utf-8", "camosur.toml", b"\xff\xfe"),
    ("unknown extension", "camosur.yaml", b"networks: {}"),
    ("missing file", "absent.toml", None),
]


@pytest.fixture
def offline(monkeypatch):
    """A fixed provider, no ambient AWS region and no connection."""

    async def run(db, stop, relay, app, wake):
        return 0

    monkeypatch.setattr(runner, "run", run)
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")


@pytest.mark.parametrize(
    ("filename", "content"),
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_a_malformed_config_is_an_error_line_naming_the_file(
    filename, content, tmp_path, monkeypatch, capsys, offline
):
    monkeypatch.chdir(tmp_path)
    if content is not None:
        (tmp_path / filename).write_bytes(content)
    monkeypatch.setattr(sys, "argv", ["camosur", "run", "--config", filename])

    with pytest.raises(SystemExit) as exit_:
        runner.cli()

    assert exit_.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith(f"error: {filename}: "), err
    assert "Traceback" not in err


@pytest.mark.parametrize("command", ["check", "run"])
def test_a_bad_persona_without_a_config_is_an_error_line(
    command, tmp_path, monkeypatch, capsys, offline
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "persona.toml").write_text("name = [unclosed\n")
    monkeypatch.setattr(sys, "argv", ["camosur", command])

    with pytest.raises(SystemExit) as exit_:
        runner.cli()

    assert exit_.value.code == 1
    assert capsys.readouterr().err.startswith("error: ")
