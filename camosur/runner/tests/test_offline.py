"""`camosur run <network> --nick <nick>` with no model, over loopback IRC."""

import asyncio
import logging
import socket
import time
import urllib.request
from datetime import date
from functools import partial

import pytest

from camosur import irc
from camosur.brain import detect, feed, llm, outbox, rhythm
from camosur.brain.reflect.job import reflect_pk
from camosur.brain.store import Store
from camosur.brain.web.status import COOKIE
from camosur.irc.tests.support import FakeServer
from camosur.relay.config import Timing
from camosur.relay.store import Store as RelayStore
from camosur.relay.supervisor import Relay, Seams
from camosur.runner import main as runner
from camosur.shared.keys import chan_pk
from camosur.shared.sqlite import Db

ALICE = ":alice!~alice@203.0.113.9 PRIVMSG"


@pytest.fixture(autouse=True)
def no_provider(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(detect, "probe_ollama", lambda host: None)
    monkeypatch.setattr(detect, "probe_aws", lambda env: None)
    monkeypatch.setattr(outbox, "NOTICE_SECONDS", (0, 0))
    monkeypatch.setattr(
        feed, "rhythm_of", lambda pk_state: rhythm.PRIOR._replace(settle=0)
    )
    unpaced = Seams(link=irc.Timing(send_interval=0.001), timing=Timing(outbox=0.05))
    monkeypatch.setattr(runner, "Relay", partial(Relay, seams=unpaced))


class Chat:
    """alice, talking to a running bot through the fake server."""

    def __init__(self, server: FakeServer):
        self.server = server

    def said(self, start: str) -> list[str]:
        return [line for line in self.server.lines if line.startswith(start)]

    async def hear(self, target: str, text: str, answer: str) -> str:
        """Says `text` to `target` and returns the next line starting with `answer`."""
        seen = len(self.said(answer))
        self.server.send(f"{ALICE} {target} :{text}")
        await self.server.until(lambda: len(self.said(answer)) > seen, timeout=20)
        return self.said(answer)[seen]


def claim_command(err: str) -> str:
    line = next(ln for ln in err.splitlines() if "/msg demo claim " in ln)
    return "claim " + line.split(" claim ", 1)[1].strip()


def url_argv(port: int) -> list[str]:
    return [f"irc://127.0.0.1:{port}/#test", "--nick", "demo"]


def run_bot(scenario, capsys, argv_for=url_argv):
    """Runs the bot against a fake server while `scenario(chat, banner)` talks to it."""

    async def main():
        server = FakeServer()
        await server.start()
        options = runner.parse(["run", *argv_for(server.port)])
        task = asyncio.create_task(runner.serve(options))
        try:
            await server.until(
                lambda: any(ln.startswith("JOIN #test") for ln in server.lines),
                timeout=20,
            )
            await scenario(Chat(server), capsys.readouterr().err)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await server.stop()

    asyncio.run(main())


def offline_file(tmp_path, listen_port: int):
    """The argv of a run from a config that names no model."""

    def argv(irc_port: int) -> list[str]:
        (tmp_path / "camosur.toml").write_text(
            f'[pages]\nlisten = "127.0.0.1:{listen_port}"\n'
            "[networks.local]\n"
            'nicks = ["demo"]\nchannels = ["#test"]\n'
            f'servers = [{{ host = "127.0.0.1", port = {irc_port}, tls = false }}]\n'
        )
        return ["--config", "camosur.toml"]

    return argv


def free_port() -> int:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        return held.getsockname()[1]


def get(url: str, token: str) -> int:
    request = urllib.request.Request(url, headers={"Cookie": f"{COOKIE}={token}"})
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.status


async def play_alone(chat: Chat):
    """One owner from a new campaign to the end of an expedition."""
    table = "PRIVMSG #test :"
    await chat.hear(
        "demo", "campaign create west #test", "NOTICE alice :created campaign"
    )
    await chat.hear("#test", "!dnd status", f"{table}Next:")
    await chat.hear(
        "#test", "!dnd character new Pim fighter human", f"{table}created Pim"
    )
    await chat.hear("#test", "!dnd expedition propose look about", f"{table}proposed")
    started = await chat.hear("#test", "!dnd expedition start", f"{table}Next:")
    assert "!dnd go <" in started
    await chat.hear("#test", "!dnd go e", f"{table}Result: moved e")
    await chat.hear("#test", "!dnd attack the-dark", f"{table}no foes stand here")
    await chat.hear("#test", "!dnd look about", f"{table}No language")
    await chat.hear("#test", "!dnd expedition end", f"{table}expedition 0001 ended")


def test_an_offline_run_claims_tells_each_person_once_and_plays_dnd(
    capsys, caplog, tmp_path
):
    caplog.set_level(logging.INFO)
    listen = free_port()

    async def scenario(chat, banner):
        assert "no language model" in " ".join(banner.split())
        assert f"http://127.0.0.1:{listen}/status" in banner
        await chat.hear("demo", claim_command(banner), "NOTICE alice :claimed")
        told = await chat.hear("#test", "demo: hi there", "NOTICE alice :")
        assert "no language model" in told
        chat.server.send(f"{ALICE} #test :demo: still there?")
        await chat.hear("#test", "!slap alice", "PRIVMSG #test :\x01ACTION ")
        await chat.hear("#test", "!seen nobody", "PRIVMSG #test :")
        await chat.hear("#test", "!yomama slow", "PRIVMSG #test :Yo mama is so slow ")
        await chat.hear("#test", "!help", "NOTICE alice :!help")
        await play_alone(chat)
        line = await chat.hear("demo", "status", "NOTICE alice :page: ")
        url, _, token = line.split("page: ", 1)[1].partition("#token=")
        assert get(url.removesuffix("/signin") + "/status", token) == 200
        assert sum("no language model" in ln for ln in chat.said("NOTICE alice :")) == 1

    run_bot(scenario, capsys, offline_file(tmp_path, listen))
    loud = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert loud == []
    typed = ("hi there", "still there?", "the-dark", "look about")
    assert not [text for text in typed if text in caplog.text]
    day = date.today()
    assert Store(Db("camosur.db")).spend(day.isoformat(), f"{day:%Y-%m}") == (0, 0)


def test_a_port_that_cannot_be_bound_hands_out_no_link(capsys, tmp_path):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]

        def from_file(irc_port: int) -> list[str]:
            (tmp_path / "camosur.toml").write_text(
                f'[pages]\nlisten = "127.0.0.1:{port}"\n'
                '[routes]\nbanter = "anthropic:claude-haiku-4-5"\n'
                "[networks.local]\n"
                'nicks = ["demo"]\nchannels = ["#test"]\n'
                f'servers = [{{ host = "127.0.0.1", port = {irc_port}, tls = false }}]\n'
            )
            return ["--config", "camosur.toml"]

        async def scenario(chat, banner):
            await chat.hear("demo", claim_command(banner), "NOTICE alice :claimed")
            await chat.hear("demo", "status", "NOTICE alice :page:")
            replies = chat.said("NOTICE alice :")
            assert not [ln for ln in replies if f":{port}" in ln and "http" in ln]
            assert any("page: unavailable" in ln for ln in replies)

        run_bot(scenario, capsys, from_file)


def test_check_says_no_model_is_configured(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "140")
    assert runner.main(["check"]) == 0
    out = capsys.readouterr().out
    assert "banter = none: no language model is configured (offline)" in out


def test_the_banner_fits_a_narrow_pane(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    options = runner.parse(["run", "irc.example.org", "--nick", "demo"])
    spec = runner.resolve_spec(options)

    runner.announce(spec.relay, spec.brain, Store(Db()))

    err = capsys.readouterr().err
    assert err.isascii()
    assert max(len(line) for line in err.splitlines()) <= 40
    said = " ".join(err.split())
    assert "network = example (irc.example.org:6697 tls)" in said
    assert "channels = none; once yours: /msg demo channel join #name" in said
    assert "/msg demo claim " in err


def test_an_offline_reflection_calls_no_model_and_stays_unmarked(caplog, monkeypatch):
    caplog.set_level(logging.INFO)
    options = runner.parse(["run", "irc.example.org/#test", "--nick", "demo"])
    db = Db()
    app, _ = runner.load_app(runner.resolve_spec(options).brain, db)
    monkeypatch.setattr(llm.OfflineChatModel, "complete", None)
    pk = chan_pk("example", "#test")
    RelayStore(db).put_event(
        pk, time.time(), 1, {"kind": "say", "source": "alice!a@h", "text": "lunch"}
    )

    reflect_pk(app, pk)

    assert "skipped=offline" in caplog.text
    assert "reflected" not in app.store.pk_state(pk)
