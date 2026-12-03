import pytest

from camosur.irc.ctcp import CtcpAnswerer, name_of
from camosur.irc.tests.support import FakeServer, connected, scenario, wait_for


def notices(server):
    return [line for line in server.lines if line.startswith("NOTICE bob")]


async def request(server, client, text, expect):
    await server.until(lambda: server.welcomed)
    server.send(f":bob!~bob@h1 PRIVMSG camosur :{text}")
    await wait_for(lambda: len(client.ctcp_requests) == expect)


def test_ping_is_echoed_cleaned_and_capped():
    async def body():
        server = FakeServer()
        async with connected(server):
            await server.until(lambda: server.welcomed)
            server.send(f":bob!~bob@h1 PRIVMSG camosur :\x01PING {'x' * 50}\x01")
            await server.until(lambda: notices(server))
        assert notices(server) == [f"NOTICE bob :\x01PING {'x' * 32}\x01"]

    scenario(body)


def test_version_names_the_given_version():
    async def body():
        server = FakeServer()
        async with connected(server) as client:
            await request(server, client, "\x01VERSION\x01", 1)
            await server.until(lambda: notices(server))
        assert notices(server) == ["NOTICE bob :\x01VERSION camosur test\x01"]

    scenario(body)


def test_clientinfo_lists_the_answered_commands():
    async def body():
        server = FakeServer()
        async with connected(server) as client:
            await request(server, client, "\x01CLIENTINFO\x01", 1)
            await server.until(lambda: notices(server))
        assert notices(server) == [
            "NOTICE bob :\x01CLIENTINFO ACTION CLIENTINFO PING VERSION\x01"
        ]

    scenario(body)


@pytest.mark.parametrize("text", ["FINGER", "TIME", "DCC SEND f 1 2 3", "NOPE x"])
def test_unanswered_commands_get_nothing_but_are_reported(text):
    async def body():
        server = FakeServer()
        async with connected(server) as client:
            await request(server, client, f"\x01{text}\x01", 1)
        assert notices(server) == []
        assert client.ctcp_requests == [
            ("bob!~bob@h1", "camosur", text.split()[0], False)
        ]

    scenario(body)


def test_a_flood_gets_one_reply_and_every_request_is_reported():
    async def body():
        server = FakeServer()
        async with connected(server) as client:
            await server.until(lambda: server.welcomed)
            for _ in range(20):
                server.send(":bob!~bob@h1 PRIVMSG camosur :\x01VERSION\x01")
            await wait_for(lambda: len(client.ctcp_requests) == 20)
        assert len(notices(server)) == 1
        assert [replied for *_, replied in client.ctcp_requests].count(True) == 1

    scenario(body)


def test_a_request_to_a_channel_is_reported_but_not_answered():
    async def body():
        server = FakeServer()
        async with connected(server, join=("#a",)) as client:
            await server.until(lambda: "WHO #a" in server.lines)
            server.send(":bob!~bob@h1 PRIVMSG #a :\x01VERSION\x01")
            await wait_for(lambda: client.ctcp_requests)
        assert notices(server) == []
        assert client.ctcp_requests == [("bob!~bob@h1", "#a", "VERSION", False)]

    scenario(body)


def test_name_of_keeps_alphanumerics_and_caps_the_length():
    assert name_of("ver sion\r\n") == "VERSION"
    assert name_of("!!!") == "?"
    assert len(name_of("a" * 40)) == 16


def test_answerer_spends_one_reply_per_interval():
    answerer = CtcpAnswerer("camosur x", 60)
    assert answerer.reply("VERSION", "") == "VERSION camosur x"
    assert answerer.reply("VERSION", "") is None
    assert CtcpAnswerer("v", 60).reply("FINGER", "") is None
