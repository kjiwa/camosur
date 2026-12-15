import asyncio
import dataclasses

import pytest

from camosur.irc.tests.support import FakeServer, scenario, wait_for
from camosur.relay.config import Config
from camosur.relay.tests.support import CONFIG, EFNET, FakeStore, running

SUPERVISED = Config(
    networks={
        "efnet": dataclasses.replace(EFNET, supervised=True, owner_accounts=("Ada",))
    },
    version="test0000",
)
ALONE = {"##Ada|": {"bob": ("~b", "h2")}}
TOGETHER = {"##Ada|": {"ada": ("~a", "h1"), "bob": ("~b", "h2")}}
PART = "PART ##Ada|"
JOIN = "JOIN ##Ada|"
SETTLE = 0.3


def supervised(members, accounts=None, caps="", config=SUPERVISED):
    store = FakeStore()
    store.joined = {"##Ada|"}
    server = FakeServer(members=members, accounts=accounts or {}, caps=caps)
    return store, server, running(store, server, config=config)


def test_it_leaves_a_channel_no_owner_is_in_and_stays_out(caplog):
    async def body():
        store, server, relay = supervised(ALONE, {"bob": "Bob"})
        async with relay:
            await server.until(lambda: PART in server.lines)
            await wait_for(lambda: store.waiting.get("efnet") == ["##ada|"])
            await asyncio.sleep(SETTLE)
            assert server.lines.count(JOIN) == 1
            assert server.lines.count(PART) == 1

    caplog.set_level("INFO", logger="relay")
    scenario(body)
    assert "supervision action=part channel=##ada| network=efnet" in caplog.text


def test_it_stays_while_an_owner_account_is_in_the_channel():
    async def body():
        store, server, relay = supervised(TOGETHER, {"ada": "ada"})
        async with relay:
            await wait_for(lambda: "##ada|" in store.members)
            await asyncio.sleep(SETTLE)
            assert PART not in server.lines
            assert store.waiting == {"efnet": []}

    scenario(body)


def test_an_owner_nick_without_the_account_does_not_count():
    async def body():
        _, server, relay = supervised(TOGETHER, {"bob": "Ada2"})
        async with relay:
            await server.until(lambda: PART in server.lines)

    scenario(body)


@pytest.mark.parametrize(
    "line",
    [
        ":ada!~a@h1 PART ##Ada|",
        ":ada!~a@h1 QUIT :bye",
        ":ada!~a@h1 ACCOUNT *",
        ":bob!~b@h2 KICK ##Ada| ada :out",
    ],
)
def test_it_leaves_when_the_owner_does(line):
    async def body():
        store, server, relay = supervised(TOGETHER, {"ada": "Ada"})
        async with relay:
            await wait_for(lambda: "##ada|" in store.members)
            server.send(line)
            await server.until(lambda: PART in server.lines)

    scenario(body)


def test_a_join_before_the_member_list_ends_does_not_decide():
    async def body():
        store, server, relay = supervised(ALONE)
        server.on_who = lambda msg: None
        async with relay:
            await server.until(lambda: "WHO ##Ada| %tcuhna,1" in server.lines)
            server.send(":eve!~e@h3 JOIN ##Ada| * :Eve")
            await wait_for(lambda: "eve" in store.members.get("##ada|", {}))
            assert PART not in server.lines
            server.send(":srv 354 camosur 1 ##Ada| ~a h1 ada Ada")
            server.send(":srv 315 camosur ##Ada| :End of WHO list")
            await wait_for(lambda: "ada" in store.members["##ada|"])
            await asyncio.sleep(SETTLE)
            assert PART not in server.lines

    scenario(body)


def test_an_owner_invite_brings_it_back(caplog):
    async def body():
        store, server, relay = supervised(ALONE, caps="account-tag")
        async with relay:
            await server.until(lambda: PART in server.lines)
            server.members, server.accounts = TOGETHER, {"ada": "Ada"}
            server.send("@account=Ada :ada!~a@h1 INVITE camosur ##Ada|")
            await server.until(lambda: server.lines.count(JOIN) == 2)
            await wait_for(lambda: store.waiting["efnet"] == [])
            await asyncio.sleep(SETTLE)
            assert server.lines.count(PART) == 1

    caplog.set_level("INFO", logger="relay")
    scenario(body)
    assert "supervision action=join channel=##ada| network=efnet" in caplog.text


@pytest.mark.parametrize(
    "line",
    [
        "@account=Bob :bob!~b@h2 INVITE camosur ##Ada|",
        ":ada!~a@h1 INVITE camosur ##Ada|",
        "@account=Ada :ada!~a@h1 INVITE camosur #elsewhere",
    ],
)
def test_any_other_invite_is_ignored(line):
    async def body():
        _, server, relay = supervised(ALONE, caps="account-tag")
        async with relay:
            await server.until(lambda: PART in server.lines)
            server.send(line)
            await asyncio.sleep(SETTLE)
            assert [ln for ln in server.lines if ln.startswith("JOIN")] == [JOIN]

    scenario(body)


def test_a_channel_no_longer_wanted_is_no_longer_waited_for():
    async def body():
        store, server, relay = supervised(ALONE)
        async with relay:
            await wait_for(lambda: store.waiting.get("efnet") == ["##ada|"])
            store.joined = set()
            await wait_for(lambda: store.waiting["efnet"] == [])

    scenario(body)


def test_a_network_that_is_not_supervised_stays():
    async def body():
        store, server, relay = supervised(ALONE, config=CONFIG)
        async with relay:
            await wait_for(lambda: "##ada|" in store.members)
            await asyncio.sleep(SETTLE)
            assert PART not in server.lines
            assert store.waiting == {"efnet": []}

    scenario(body)


def test_a_server_that_hides_accounts_is_named_in_the_log(caplog):
    async def body():
        _, server, relay = supervised(ALONE, caps="extended-join account-tag")
        async with relay:
            await server.until(lambda: PART in server.lines)

    scenario(body)
    assert (
        "supervision cannot see every account network=efnet missing=account-notify"
        in caplog.text
    )
    assert "WHOX" not in caplog.text


def test_an_empty_owner_account_matches_nobody():
    config = Config(
        networks={
            "efnet": dataclasses.replace(EFNET, supervised=True, owner_accounts=("",))
        },
        version="test0000",
    )

    async def body():
        _, server, relay = supervised(ALONE, config=config)
        async with relay:
            await server.until(lambda: PART in server.lines)

    scenario(body)
