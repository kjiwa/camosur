import asyncio
import socket
from dataclasses import replace

from camosur.irc.tests.support import FakeServer, scenario, wait_for
from camosur.relay.config import Config, NetworkConfig
from camosur.relay.tests.support import CONFIG, FakeStore, running

TILDE = NetworkConfig(
    name="tilde",
    servers=("irc.tilde.chat",),
    nicks=("camosur", "camosur_", "camosur^"),
    realname="camosur",
    family=socket.AF_INET6,
    ident=False,
    botlist=True,
    maintainer="daVE|",
    description="AI conversational IRC bot",
    botlist_commands=("!seen",),
)
TILDE_CONFIG = Config(networks={"tilde": TILDE}, version="test0000")


def notices(server):
    return [line for line in server.lines if line.startswith("NOTICE alice")]


def test_botlist_replies_with_maintainer_description_and_commands():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#bots"}
        async with running(store, server, config=TILDE_CONFIG):
            await server.until(lambda: "JOIN #bots" in server.lines)
            server.send(":alice!~a@h1 PRIVMSG #bots :!botlist")
            await server.until(lambda: notices(server))
            await asyncio.sleep(0.05)
        assert notices(server) == [
            "NOTICE alice :Maintainer: daVE| | AI conversational IRC bot | Commands: !seen"
        ]
        assert [e for _, _, e in store.events if e["kind"] == "say"] == []

    scenario(body)


def test_rollcall_replies_with_commands_and_never_echoes_triggers():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#bots"}
        async with running(store, server, config=TILDE_CONFIG):
            await server.until(lambda: "JOIN #bots" in server.lines)
            server.send(":alice!~a@h1 PRIVMSG #bots :!ROLLCALL ")
            await server.until(lambda: notices(server))
            await asyncio.sleep(0.05)
        assert notices(server) == ["NOTICE alice :Commands: !seen"]
        assert "!botlist" not in notices(server)[0].lower()
        assert "!rollcall" not in notices(server)[0].lower()
        assert [e for _, _, e in store.events if e["kind"] == "say"] == []

    scenario(body)


def test_botlist_flood_is_rate_limited():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#bots"}
        async with running(store, server, config=TILDE_CONFIG):
            await server.until(lambda: "JOIN #bots" in server.lines)
            for _ in range(10):
                server.send(":alice!~a@h1 PRIVMSG #bots :!botlist")
            await server.until(lambda: notices(server))
            await asyncio.sleep(0.1)
        assert len(notices(server)) <= 1

    scenario(body)


def test_botlist_disabled_network_passes_through_to_store():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#lobby"}
        async with running(store, server, config=CONFIG):
            await server.until(lambda: "JOIN #lobby" in server.lines)
            server.send(":alice!~a@h1 PRIVMSG #lobby :!botlist")
            server.send(":alice!~a@h1 PRIVMSG #lobby :!rollcall")
            await wait_for(lambda: store.kinds("CHAN#efnet##lobby").count("say") == 2)
        assert notices(server) == []

    scenario(body)


def test_botlist_log_line_records_command_and_outcome_without_text(caplog):
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#bots"}
        async with running(
            store, server, config=replace(TILDE_CONFIG, networks={"tilde": TILDE})
        ):
            await server.until(lambda: "JOIN #bots" in server.lines)
            server.send(":alice!~a@secret.host PRIVMSG #bots :!botlist")
            await server.until(lambda: notices(server))

    with caplog.at_level("INFO", logger="relay"):
        scenario(body)
    lines = [
        r.getMessage() for r in caplog.records if r.getMessage().startswith("botlist")
    ]
    assert lines == ["botlist command=!botlist replied=True network=tilde"]
    assert "secret.host" not in lines[0]


def test_botlist_derives_commands_from_store_when_unset():
    derived_tilde = replace(TILDE, botlist_commands=None)
    derived_config = Config(networks={"tilde": derived_tilde}, version="test0000")

    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#bots"}
        store.public_commands = ("!seen", "!slap")
        async with running(store, server, config=derived_config):
            await server.until(lambda: "JOIN #bots" in server.lines)
            server.send(":alice!~a@h1 PRIVMSG #bots :!rollcall")
            await server.until(lambda: notices(server))
            await asyncio.sleep(0.05)
        assert notices(server) == ["NOTICE alice :Commands: !seen, !slap"]

    scenario(body)
