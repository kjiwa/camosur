import asyncio
import json
import re
import socket
import time
from types import SimpleNamespace

import pytest

from camosur import irc
from camosur.brain import activities, feed, llm, outbox, rhythm
from camosur.brain.app import EXAMPLE_PERSONA
from camosur.brain.rhythm import PRIOR
from camosur.brain.store import Store
from camosur.brain.tests.test_config import RAW
from camosur.relay.config import Config, NetworkConfig, Timing
from camosur.relay.store import Store as RelayStore
from camosur.relay.supervisor import Relay, Seams
from camosur.runner import main as runner
from camosur.runner import web
from camosur.shared.config import ConfigError
from camosur.shared.keys import chan_pk
from camosur.shared.sqlite import Db

CONFIG = {
    "networks": {"efnet": {"servers": ["a.test"]}},
    "routes": RAW["routes"],
}


@pytest.fixture(autouse=True)
def no_pages_port(monkeypatch):
    """A run here binds no port."""
    monkeypatch.setattr(runner.web, "start", lambda config, store: None)


def write_config(tmp_path, **overrides):
    path = tmp_path / "camosur.json"
    path.write_text(json.dumps({**CONFIG, **overrides}))
    return str(path)


@pytest.mark.parametrize("argv", [["--help"], ["run", "--help"]])
def test_help_exits_zero(argv, capsys):
    with pytest.raises(SystemExit) as exit_:
        runner.main(argv)
    assert exit_.value.code == 0
    assert "usage" in capsys.readouterr().out


def test_only_takes_relay_or_brain(capsys):
    with pytest.raises(SystemExit) as exit_:
        runner.main(["run", "--only", "both"])
    assert exit_.value.code == 2
    err = capsys.readouterr().err
    assert "invalid choice: 'both'" in err
    assert "relay" in err and "brain" in err


def test_the_database_and_config_default_to_the_file():
    options = runner.parse(["run"])
    assert (options.only, options.db, options.config) == (None, None, None)


@pytest.mark.parametrize("flag", ["--relay", "--brain"])
def test_the_json_flags_are_gone(flag, capsys):
    with pytest.raises(SystemExit) as exit_:
        runner.main(["run", flag, "x.json"])
    assert exit_.value.code == 2


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (
            ["irc.example.org", "--config", "x.toml"],
            "pass a network or --config, not both",
        ),
        (
            ["--fingerprint", "ab" * 32],
            "--fingerprint needs a network argument; in a file set it per server",
        ),
    ],
)
def test_an_argument_that_would_be_ignored_is_an_error(
    argv, message, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    stub_run(monkeypatch)
    with pytest.raises(ConfigError, match=re.escape(message)):
        runner.main(["run", "--nick", "demo", *argv])
    assert not list(tmp_path.iterdir())


def stub_run(monkeypatch):
    seen = {}

    async def run(db, stop, relay, app, wake):
        seen.update(relay=relay, app=app)
        return 7 if relay else 0

    monkeypatch.setattr(runner, "run", run)
    return seen


def test_a_builtin_activity_that_fails_to_load_stops_the_run(tmp_path, monkeypatch):
    def broken(spec):
        raise ImportError("broken activity")

    stub_run(monkeypatch)
    monkeypatch.setattr(activities, "entry_points", lambda group: [])
    monkeypatch.setattr(activities, "_import_target", broken)
    argv = ["run", "--only", "relay", "--db", str(tmp_path / "c.db")]
    argv += ["--config", write_config(tmp_path)]
    activities.activities.cache_clear()
    try:
        with pytest.raises(ImportError, match="broken activity"):
            runner.main(argv)
    finally:
        activities.activities.cache_clear()


def test_only_relay_starts_no_brain(tmp_path, monkeypatch):
    seen = stub_run(monkeypatch)
    monkeypatch.setattr(runner, "load_app", None)
    argv = ["run", "--only", "relay", "--db", str(tmp_path / "c.db")]
    argv += ["--config", write_config(tmp_path)]
    assert runner.main(argv) == 7
    assert seen["relay"] is not None
    assert seen["app"] is None


def test_only_brain_starts_no_relay(tmp_path, monkeypatch):
    seen = stub_run(monkeypatch)
    app = object()
    monkeypatch.setattr(
        runner, "load_app", lambda config, db, persona_path: (app, None)
    )
    monkeypatch.setattr(runner, "ensure_claim_code", lambda store, config: None)
    argv = ["run", "--only", "brain", "--db", str(tmp_path / "c.db")]
    argv += ["--config", write_config(tmp_path)]
    assert runner.main(argv) == 0
    assert seen["relay"] is None
    assert seen["app"] is app


def test_an_emitted_event_wakes_the_brain_and_reaches_serve_batch(monkeypatch):
    from camosur.brain import worker
    from camosur.brain.feed import Feed

    served = []
    monkeypatch.setattr(worker, "POLL_SECONDS", 30)
    monkeypatch.setattr(worker, "tick", lambda app: None)
    monkeypatch.setattr(worker, "reflect", lambda app: None)
    monkeypatch.setattr(
        worker, "Feed", lambda app, db: Feed(app, db, lambda *call: served.append(call))
    )

    async def refuse(network, host):
        raise OSError("down")

    db = Db()
    config = Config(
        networks={
            "efnet": NetworkConfig(
                name="efnet",
                servers=("a.test",),
                nicks=("x",),
                realname="x",
                family=socket.AF_INET6,
                ident=False,
            )
        }
    )
    wake = asyncio.Event()
    relay = Relay(
        config,
        RelayStore(db),
        lambda value: None,
        written=wake.set,
        seams=Seams(refuse, Timing(backoff_min=60, connect_timeout=1, metric=60)),
    )
    app = SimpleNamespace(
        store=Store(db, time.time),
        config=SimpleNamespace(zone=None),
    )
    app.store.update_runtime({"reflected_night": "9999-12-31"})
    app.store.update_pk_state(
        chan_pk("efnet", "#x"), {"rhythm": PRIOR._replace(settle=0)._asdict()}
    )

    async def scenario():
        running = asyncio.create_task(runner.run(db, relay.stop, relay, app, wake))
        await asyncio.sleep(0.3)
        relay.emit(chan_pk("efnet", "#x"), "say", "n!u@h", text="hi")
        for _ in range(100):
            if served:
                break
            await asyncio.sleep(0.05)
        relay.stop.set()
        return await asyncio.wait_for(running, 10)

    assert asyncio.run(scenario()) == 0
    assert [(call[1], len(call[2])) for call in served] == [(chan_pk("efnet", "#x"), 1)]


def aws_config(**settings):
    aws = {
        "region": "us-west-2",
        "converse_function": "",
        "weather_function": "",
        "log_group": "",
        **settings,
    }
    return SimpleNamespace(aws=SimpleNamespace(**aws), out="", offline=False)


def test_chat_model_uses_pydantic_ai_without_a_function():
    from camosur.brain import llm

    model = runner.chat_model(aws_config())
    assert isinstance(model, llm.PydanticAIChatModel)
    assert model.bedrock_region == "us-west-2"


def test_chat_model_proxies_over_a_patient_unretried_lambda_client(monkeypatch):
    from camosur.brain import llm
    from camosur.brain.bedrock_proxy import ProxyClient

    made = []
    monkeypatch.setattr(
        "boto3.client", lambda name, **kwargs: made.append((name, kwargs)) or name
    )
    model = runner.chat_model(aws_config(converse_function="camosur-converse"))
    assert isinstance(model, llm.ConverseChatModel)
    assert isinstance(model.client, ProxyClient)
    assert model.client.function == "camosur-converse"
    ((name, kwargs),) = made
    assert name == "lambda"
    boto_config = kwargs["config"]
    assert boto_config.retries == {"max_attempts": 0}
    assert boto_config.read_timeout > 120
    assert boto_config.use_dualstack_endpoint is True
    assert kwargs["region_name"] == "us-west-2"


def test_weather_proxy_returns_none_without_function():
    assert runner.weather_proxy(aws_config()) is None


def test_weather_proxy_invokes_dualstack_lambda(monkeypatch):
    import io
    import json

    invoked = []

    class FakeLambda:
        def invoke(self, **kwargs):
            invoked.append(kwargs)
            return {"Payload": io.BytesIO(json.dumps({"results": []}).encode())}

    made = []
    monkeypatch.setattr(
        "boto3.client",
        lambda name, **kwargs: made.append((name, kwargs)) or FakeLambda(),
    )
    proxy = runner.weather_proxy(aws_config(weather_function="camosur-weather"))
    assert proxy is not None
    assert proxy({"action": "geocode", "query": "Seattle"}) == {"results": []}
    ((name, kwargs),) = made
    assert name == "lambda"
    assert kwargs["region_name"] == "us-west-2"
    assert kwargs["config"].use_dualstack_endpoint is True
    assert kwargs["config"].retries == {"max_attempts": 0}
    assert invoked[0]["FunctionName"] == "camosur-weather"


class Recorder:
    def __init__(self):
        self.calls = []

    def put_metric_data(self, **kwargs):
        self.calls.append(("metric", kwargs))

    def put_object(self, **kwargs):
        self.calls.append(("object", kwargs))


def load_with(monkeypatch, config):
    seen = {}
    recorder = Recorder()
    monkeypatch.setattr(runner, "chat_model", lambda c: "model")
    monkeypatch.setattr(runner.aws, "client", lambda service, **kwargs: recorder)
    monkeypatch.setattr(
        runner, "ship_logs", lambda client, group, side: ("shipper", group, side)
    )
    monkeypatch.setattr(
        runner,
        "build",
        lambda c, store, model, **callbacks: seen.update(callbacks, model=model),
    )
    monkeypatch.setattr(runner, "map_publisher", lambda c: None)
    for name in (
        "review_source",
        "review_history",
        "review_publisher",
        "review_answers",
        "review_answer_dropper",
    ):
        monkeypatch.setattr(runner, name, lambda c: None)
    app, shipper = runner.load_app(config, Db())
    return seen, recorder, shipper


def test_load_app_hands_the_chat_model_to_build(monkeypatch):
    seen, _, _ = load_with(monkeypatch, aws_config())
    assert seen["model"] == "model"


def test_without_a_log_group_or_bucket_the_brain_wires_no_aws(monkeypatch):
    seen, recorder, shipper = load_with(monkeypatch, aws_config())
    assert shipper is None
    seen["spend_today"](0.5)
    seen["publish_status"]({"as_of": "x", "sections": {}})
    assert recorder.calls == []


def test_a_log_group_ships_the_brain_logs_and_sends_spend_today(monkeypatch):
    config = aws_config(log_group="/camosur/relay")
    seen, recorder, shipper = load_with(monkeypatch, config)
    assert shipper == ("shipper", "/camosur/relay", "brain")
    seen["spend_today"](0.5)
    ((kind, call),) = recorder.calls
    assert kind == "metric"
    assert call["Namespace"] == "camosur"
    assert call["MetricData"] == [{"MetricName": "SpendToday", "Value": 0.5}]


@pytest.mark.parametrize(
    ("out", "key"),
    [
        ("s3://data-bucket", "status/sections.json"),
        ("s3://data-bucket/bot", "bot/status/sections.json"),
    ],
)
def test_an_s3_out_publishes_the_status_document_as_json(out, key, monkeypatch):
    config = aws_config()
    config.out = out
    seen, recorder, _ = load_with(monkeypatch, config)
    document = {"as_of": "x", "sections": {"presence": {"title": "Presence"}}}
    seen["publish_status"](document)
    ((kind, call),) = recorder.calls
    assert kind == "object"
    assert (call["Bucket"], call["Key"]) == ("data-bucket", key)
    assert json.loads(call["Body"]) == document
    assert call["ContentType"] == "application/json"


def test_a_directory_out_gets_the_status_document(tmp_path, monkeypatch):
    config = aws_config()
    config.out = str(tmp_path)
    seen, _, _ = load_with(monkeypatch, config)
    document = {"as_of": "x", "sections": {}}

    seen["publish_status"](document)

    assert json.loads((tmp_path / "status" / "sections.json").read_text()) == document


def test_the_relay_ships_its_logs_and_sends_site_up(tmp_path, monkeypatch):
    recorder = Recorder()
    shipped = []
    monkeypatch.setattr(runner.aws, "client", lambda service, **kwargs: recorder)
    monkeypatch.setattr(
        runner, "ship_logs", lambda client, group, side: shipped.append((group, side))
    )
    aws = {"region": "us-west-2", "log_group": "/camosur/relay"}
    spec = runner.load(write_config(tmp_path, aws=aws))
    relay, shipper = runner.load_relay(spec, Db(), asyncio.Event())
    assert shipped == [("/camosur/relay", "relay")]
    relay.metric(1)
    assert recorder.calls[0][1]["MetricData"] == [{"MetricName": "SiteUp", "Value": 1}]


def test_init_subcommand_writes_config_and_persona(tmp_path, capsys):
    assert runner.main(["init", "--dir", str(tmp_path)]) == 0
    assert (tmp_path / "camosur.toml").exists()
    assert (tmp_path / "persona.toml").exists()
    assert "camosur.toml" in capsys.readouterr().out


class StubChatModel:
    def complete(self, route, system, messages, temperature=0.8, tools=None):
        if not route.speaks:
            return llm.Reply("KEEP", 10, 2, "end_turn", (), "KEEP")
        return llm.Reply("hey alice", 20, 5, "end_turn", (), "hey alice")


def answer_at_once(monkeypatch):
    """A stub model, and no typing or settle delays."""
    monkeypatch.setattr(runner, "chat_model", lambda c: StubChatModel())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setattr(
        outbox, "delays", lambda first, lines, rng, pace: [0.0] * len(lines)
    )
    monkeypatch.setattr(outbox, "NOTICE_SECONDS", (0, 0))
    monkeypatch.setattr(
        feed, "rhythm_of", lambda pk_state: rhythm.PRIOR._replace(settle=0)
    )


class LoopbackIrcd:
    """One client's server half: welcomes it, echoes its JOIN and flags what it says."""

    def __init__(self):
        self.received: list[str] = []
        self.writer: asyncio.StreamWriter | None = None
        self.joined = asyncio.Event()
        self.replied = asyncio.Event()
        self.claimed = asyncio.Event()
        self.status = asyncio.Event()

    async def handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ):
        self.writer = writer
        while raw := await reader.readline():
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            self.received.append(line)
            await self.react(line)

    async def react(self, line: str):
        if line.startswith("USER "):
            await self.send(":srv 001 wren :Welcome", ":srv 376 wren :End of MOTD")
        elif line.startswith("JOIN #test"):
            await self.send(":wren!~wren@127.0.0.1 JOIN #test")
            self.joined.set()
        elif line.startswith("PRIVMSG #test :"):
            self.replied.set()
        elif line.startswith("NOTICE alice :claimed owner"):
            self.claimed.set()
        elif line.startswith("NOTICE alice :"):
            self.status.set()

    async def send(self, *lines: str):
        for line in lines:
            self.writer.write(f"{line}\r\n".encode())
        await self.writer.drain()

    async def hear(self, target: str, text: str):
        """alice says `text` to `target`."""
        await self.send(f":alice!~alice@203.0.113.9 PRIVMSG {target} :{text}")


async def talk_then_claim(ircd: LoopbackIrcd, capsys):
    await asyncio.wait_for(ircd.joined.wait(), 5)
    await ircd.hear("#test", "wren: hi")
    await asyncio.wait_for(ircd.replied.wait(), 10)

    err_out = capsys.readouterr().err
    claim_line = next(ln for ln in err_out.splitlines() if "/msg wren claim " in ln)
    code = claim_line.split("claim ", 1)[1].strip()
    await ircd.hear("wren", f"claim {code}")
    await asyncio.wait_for(ircd.claimed.wait(), 10)

    await ircd.hear("wren", "presence")
    await asyncio.wait_for(ircd.status.wait(), 10)


async def stop_run(task: asyncio.Task, ircd: LoopbackIrcd, server: asyncio.Server):
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    if ircd.writer:
        ircd.writer.close()
    server.close()
    await server.wait_closed()


def test_url_run_joins_answers_and_accepts_claim_over_loopback_irc(
    tmp_path, monkeypatch, capsys
):
    answer_at_once(monkeypatch)
    ircd = LoopbackIrcd()

    async def scenario():
        server = await asyncio.start_server(ircd.handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        options = runner.parse(
            [
                "run",
                f"irc://127.0.0.1:{port}/#test",
                "--db",
                str(tmp_path / "camosur.db"),
                "--persona",
                "camosur/brain/persona.example.toml",
            ]
        )
        task = asyncio.create_task(runner.serve(options))
        try:
            await talk_then_claim(ircd, capsys)
        finally:
            await stop_run(task, ircd, server)

    asyncio.run(scenario())
    assert any(line.startswith("PRIVMSG #test :hey alice") for line in ircd.received)
    assert any(line.startswith("NOTICE alice :claimed owner") for line in ircd.received)


def test_a_brain_only_run_loads_the_persona_beside_its_config(tmp_path, monkeypatch):
    persona = tmp_path / "persona.toml"
    persona.write_text(
        EXAMPLE_PERSONA.read_text().replace('name = "wren"', 'name = "quill"')
    )
    monkeypatch.setattr(runner, "chat_model", lambda config: None)
    seen = []

    async def run(db, stop, relay, app, wake):
        seen.append((relay, app.persona.name))
        return 0

    monkeypatch.setattr(runner, "run", run)
    argv = ["run", "--only", "brain", "--config", write_config(tmp_path)]
    argv += ["--db", str(tmp_path / "camosur.db")]

    assert runner.main(argv) == 0
    assert seen == [(None, "quill")]


def test_check_prints_the_resolved_config_within_the_terminal(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("COLUMNS", "40")
    path = write_config(tmp_path, disclosure_note="AI bot - " + "caf\u00e9" * 20)

    assert runner.main(["check", "--config", path]) == 0

    out = capsys.readouterr().out
    assert out.isascii()
    assert max(len(line) for line in out.splitlines()) <= 40
    joined = "".join(line.strip() for line in out.splitlines())
    assert "caf\\xe9" * 20 in joined
    for title in ("[pages]", "[routes]", "[aws]", "[networks.efnet]"):
        assert title in out


def test_check_without_a_config_resolves_the_defaults(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("COLUMNS", "140")

    assert runner.main(["check"]) == 0

    out = capsys.readouterr().out
    assert "out = camosur-out" in out
    assert "url = http://127.0.0.1:8000" in out
    assert "review = -" in out


@pytest.mark.parametrize(("tls", "port"), [("true", 6697), ("false", 6667)])
def test_check_prints_the_port_the_relay_dials(
    tls, port, tmp_path, monkeypatch, capsys
):
    dialled = []

    async def opened(host, family, fingerprint=None, port=irc.PORT):
        dialled.append(port)

    async def opened_plain(host, family, port=irc.PLAIN_PORT):
        dialled.append(port)

    monkeypatch.setattr("camosur.irc.open_tls", opened)
    monkeypatch.setattr("camosur.irc.open_plain", opened_plain)
    monkeypatch.setenv("COLUMNS", "140")
    path = tmp_path / "camosur.toml"
    path.write_text(
        '[routes]\nbanter = "anthropic:claude-haiku-4-5"\n'
        "[networks.efnet]\n"
        f'servers = [{{ host = "irc.example.org", tls = {tls} }}]\n'
    )
    spec = runner.load(path)
    relay, _ = runner.load_relay(spec, Db(), asyncio.Event())

    asyncio.run(relay.open_pinned(spec.relay.networks["efnet"], "irc.example.org"))
    assert runner.main(["check", "--config", str(path)]) == 0

    assert dialled == [port]
    assert f"irc.example.org:{port} " in capsys.readouterr().out


def test_a_taken_pages_port_is_reported_after_the_banner(
    tmp_path, monkeypatch, capsys, caplog
):
    def unbound(config, store):
        raise web.Unbound("the address is in use")

    stub_run(monkeypatch)
    monkeypatch.setattr(runner.web, "start", unbound)
    monkeypatch.setattr(runner, "chat_model", lambda config: None)
    seen = []
    monkeypatch.setattr(
        runner.LOG,
        "warning",
        lambda message, *args: seen.append((capsys.readouterr().err, message % args)),
    )
    argv = ["run", "--only", "brain", "--config", write_config(tmp_path)]
    argv += ["--db", str(tmp_path / "camosur.db")]

    assert runner.main(argv) == 0

    ((printed_before, warning),) = seen
    assert "camosur " in printed_before
    joined = " ".join(printed_before.split())
    assert "(the address is in use); set [pages] listen" in joined
    assert warning.startswith("pages not served: cannot listen on 127.0.0.1:8000")
