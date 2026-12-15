import asyncio
from dataclasses import replace

import pytest

from camosur.irc.tests.support import FakeServer, scenario, wait_for
from camosur.relay.tests.support import CONFIG, FakeStore, running


def ctcp_notices(server):
    return [line for line in server.lines if line.startswith("NOTICE bob")]


def ctcp_items(store):
    return [(seq, event) for pk, seq, event in store.events if pk.startswith("NET#")]


async def ctcp_request(server, store, text, expect):
    """Sends one request and waits until the relay has stored it."""
    await server.until(lambda: server.welcomed)
    server.send(f":bob!~bob@h1 PRIVMSG camosur :{text}")
    await wait_for(lambda: len(ctcp_items(store)) == expect)


def test_ctcp_version_names_the_version():
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server, config=replace(CONFIG, version="abc12345")):
            await ctcp_request(server, store, "\x01VERSION\x01", 1)
            await server.until(lambda: ctcp_notices(server))
        assert ctcp_notices(server) == ["NOTICE bob :\x01VERSION camosur abc12345\x01"]

    scenario(body)


@pytest.mark.parametrize(
    "request_text",
    ["FINGER", "TIME", "USERINFO", "SOURCE", "DCC SEND f 1 2 3", "NOPE x"],
)
def test_ctcp_unanswered_commands_get_nothing_but_are_recorded(request_text):
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await ctcp_request(server, store, f"\x01{request_text}\x01", 1)
            await asyncio.sleep(0.1)
        assert ctcp_notices(server) == []
        ((_, item),) = ctcp_items(store)
        assert item["command"] == request_text.split()[0]

    scenario(body)


def test_ctcp_requests_are_stored_without_arguments():
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await ctcp_request(server, store, "\x01PING secret-argument\x01", 1)
        ((_, item),) = ctcp_items(store)
        assert item == {
            "kind": "CTCP",
            "source": "bob!~bob@h1",
            "command": "PING",
            "target": "camosur",
        }

    scenario(body)


def test_ctcp_flood_gets_one_reply_and_every_request_is_stored():
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            for _ in range(20):
                server.send(":bob!~bob@h1 PRIVMSG camosur :\x01VERSION\x01")
            await wait_for(lambda: len(ctcp_items(store)) == 20)
            await asyncio.sleep(0.1)
        assert len(ctcp_notices(server)) <= 1

    scenario(body)


def test_ctcp_log_line_holds_the_command_and_the_outcome(caplog):
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await ctcp_request(server, store, "\x01VERSION\x01", 1)
            await ctcp_request(server, store, "\x01FINGER x\x01", 2)

    with caplog.at_level("INFO", logger="relay"):
        scenario(body)
    lines = [
        r.getMessage() for r in caplog.records if r.getMessage().startswith("ctcp")
    ]
    assert lines == [
        "ctcp command=VERSION replied=True stored=True network=efnet",
        "ctcp command=FINGER replied=False stored=True network=efnet",
    ]


def test_ctcp_storage_is_capped_per_minute(caplog):
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            for _ in range(200):
                server.send(":bob!~bob@h1 PRIVMSG camosur :\x01FINGER\x01")
            server.send(":bob!~bob@h1 PRIVMSG #nowhere :hi")
            await asyncio.sleep(0.5)
        assert len(ctcp_items(store)) == 20

    with caplog.at_level("INFO", logger="relay"):
        scenario(body)
    stored = [
        r.getMessage() for r in caplog.records if "stored=False" in r.getMessage()
    ]
    assert len(stored) == 180
