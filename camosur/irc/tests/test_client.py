import asyncio
import base64

import pytest

from camosur import irc
from camosur.irc.tests.support import (
    FakeServer,
    Recorder,
    connected,
    scenario,
    wait_for,
)


def test_registers_joins_and_reports_events_in_order():
    async def body():
        server = FakeServer()
        async with connected(server, join=("#Den",)) as client:
            await server.until(lambda: "WHO #Den" in server.lines)
            assert server.lines[:3] == [
                "CAP LS 302",
                "NICK camosur",
                "USER camosur 0 * camosur",
            ]
            server.send(":bob!~bob@h1 PRIVMSG #Den :hello")
            server.send(":bob!~bob@h1 PRIVMSG #Den :\x01ACTION waves\x01")
            server.send(":bob!~bob@h1 TOPIC #Den :new topic")
            server.send(":bob!~bob@h1 PRIVMSG camosur :psst")
            server.send(":srv PRIVMSG camosur :server noise")
            await wait_for(lambda: client.private_events)
            await wait_for(lambda: len(client.channel_events) >= 4)
        assert client.channel_events == [
            ("#den", "JOIN", None),
            ("#den", "PRIVMSG", "hello"),
            ("#den", "ACTION", "waves"),
            ("#den", "TOPIC", "new topic"),
        ]
        assert client.private_events == [("bob", "PRIVMSG", "psst")]

    scenario(body)


def test_events_in_unjoined_channels_are_ignored():
    async def body():
        server = FakeServer()
        async with connected(server) as client:
            await server.until(lambda: server.welcomed)
            server.send(":bob!~bob@h1 PRIVMSG #other :hi")
            server.send(":bob!~bob@h1 PRIVMSG someoneelse :hi")
            await asyncio.sleep(0.2)
        assert client.channel_events == [] and client.private_events == []

    scenario(body)


def test_nick_fallback_then_reclaim_by_ison():
    async def body():
        server = FakeServer(taken={"camosur"})
        async with connected(server):
            await server.until(lambda: server.nick == "camosur_" and server.welcomed)
            assert "NICK camosur_" in server.lines
            server.taken.clear()
            await server.until(lambda: server.nick == "camosur")

    scenario(body)


def test_reclaim_when_holder_quits():
    async def body():
        server = FakeServer(taken={"camosur"})
        async with connected(server):
            await server.until(lambda: server.nick == "camosur_" and server.welcomed)
            server.taken.clear()
            server.send(":camosur!~x@h QUIT :bye")
            await server.until(lambda: server.nick == "camosur")

    scenario(body)


def test_reclaim_when_holder_renames():
    async def body():
        server = FakeServer(taken={"camosur"})
        async with connected(server):
            await server.until(lambda: server.nick == "camosur_" and server.welcomed)
            server.taken.clear()
            server.send(":camosur!~x@h NICK :elsewhere")
            await server.until(lambda: server.nick == "camosur")

    scenario(body)


def test_all_nicks_taken_uses_numeric_suffix():
    async def body():
        server = FakeServer(taken={"camosur", "camosur_", "camosur^"})
        async with connected(server):
            await server.until(lambda: server.nick == "camosur01")

    scenario(body)


def test_forced_rename_polls_before_reclaiming():
    async def body():
        server = FakeServer()
        async with connected(server):
            await server.until(lambda: server.welcomed)
            mark = len(server.lines)
            server.send(":camosur!~u@h NICK :Guest123")
            await server.until(
                lambda: "ISON camosur camosur_ camosur^" in server.lines[mark:]
            )
            after = server.lines[mark:]
            assert (
                "NICK camosur"
                not in after[: after.index("ISON camosur camosur_ camosur^")]
            )

    scenario(body)


def test_pre_isupport_nick_fallback_does_not_truncate_long_nicks():
    async def body():
        server = FakeServer(taken={"camosur_long"}, nicklen=30)
        async with connected(server, nicks=("camosur_long", "camosur_alt")):
            await server.until(lambda: server.nick == "camosur_alt" and server.welcomed)
            assert "NICK camosur_alt" in server.lines

    scenario(body)


def test_reclaim_higher_priority_fallback_by_ison():
    async def body():
        server = FakeServer(taken={"camosur", "camosur_"})
        async with connected(server):
            await server.until(lambda: server.nick == "camosur^" and server.welcomed)
            server.taken.discard("camosur_")
            await server.until(lambda: server.nick == "camosur_")
            server.taken.discard("camosur")
            await server.until(lambda: server.nick == "camosur")

    scenario(body)


def test_reclaim_higher_priority_fallback_on_quit_and_nick():
    async def body():
        server = FakeServer(taken={"camosur", "camosur_"})
        async with connected(server):
            await server.until(lambda: server.nick == "camosur^" and server.welcomed)
            server.taken.discard("camosur_")
            server.send(":camosur_!~x@h QUIT :bye")
            await server.until(lambda: server.nick == "camosur_")
            server.taken.discard("camosur")
            server.send(":camosur!~x@h NICK :elsewhere")
            await server.until(lambda: server.nick == "camosur")

    scenario(body)


def test_members_tracked_and_quit_fans_out_to_shared_channels():
    async def body():
        server = FakeServer(
            members={
                "#a": {"Bob": ("~bob", "h1"), "Amy": ("~amy", "h2")},
                "#b": {"Bob": ("~bob", "h1")},
                "#c": {"Amy": ("~amy", "h2")},
            }
        )
        async with connected(server, join=("#a", "#b", "#c")) as client:
            await wait_for(lambda: set(client.member_maps) == {"#a", "#b", "#c"})
            assert client.member_maps["#a"] == {
                "bob": "Bob!~bob@h1",
                "amy": "Amy!~amy@h2",
            }
            server.send(":Bob!~bob@h1 QUIT :gone")
            await wait_for(lambda: client.member_maps["#a"] == {"amy": "Amy!~amy@h2"})
            await wait_for(lambda: client.member_maps["#b"] == {})
        assert client.kinds("#a").count("QUIT") == 1
        assert client.kinds("#b").count("QUIT") == 1
        assert "QUIT" not in client.kinds("#c")

    scenario(body)


def test_nick_change_rekeys_members_and_reports_per_channel():
    async def body():
        server = FakeServer(members={"#a": {"Bob": ("~bob", "h1")}})
        async with connected(server, join=("#a",)) as client:
            await wait_for(
                lambda: client.member_maps.get("#a") == {"bob": "Bob!~bob@h1"}
            )
            server.send(":Bob!~bob@h1 NICK :Robert")
            await wait_for(
                lambda: client.member_maps["#a"] == {"robert": "Robert!~bob@h1"}
            )
        assert "NICK" in client.kinds("#a")

    scenario(body)


def test_part_and_kick_update_members():
    async def body():
        server = FakeServer(
            members={"#a": {"Bob": ("~bob", "h1"), "Amy": ("~amy", "h2")}}
        )
        async with connected(server, join=("#a",)) as client:
            await wait_for(lambda: len(client.member_maps.get("#a", {})) == 2)
            server.send(":Bob!~bob@h1 PART #a :later")
            server.send(":op!~op@h3 KICK #a Amy :behave")
            await wait_for(lambda: client.member_maps["#a"] == {})
        assert client.kinds("#a").count("PART") == 1
        assert client.kinds("#a").count("KICK") == 1

    scenario(body)


def test_short_and_odd_lines_do_not_end_the_session():
    async def body():
        server = FakeServer()
        async with connected(server, join=("#a",)) as client:
            await server.until(lambda: "WHO #a" in server.lines)
            server.send(":srv 352 camosur #a")
            server.send(":srv 001")
            server.send(":bob!~bob@h1 KICK #a")
            server.send(":bob!~bob@h1 PRIVMSG #a extra :three params")
            server.send(":bob!~bob@h1 PRIVMSG #a :still alive")
            await wait_for(lambda: "PRIVMSG" in client.kinds("#a"))
        assert server.connections == 1

    scenario(body)


def test_server_ping_answered():
    async def body():
        server = FakeServer()
        async with connected(server):
            await server.until(lambda: server.welcomed)
            server.send("PING :abc")
            await server.until(lambda: "PONG abc" in server.lines)

    scenario(body)


def test_bot_mode_is_set_before_joining():
    async def body():
        server = FakeServer(bot_token="B")
        async with connected(server, join=("#Den",)):
            await server.until(lambda: "JOIN #Den" in server.lines)
        assert server.lines.index("MODE camosur +B") < server.lines.index("JOIN #Den")

    scenario(body)


def test_no_mode_without_a_bot_token():
    async def body():
        server = FakeServer()
        async with connected(server, join=("#Den",)):
            await server.until(lambda: "JOIN #Den" in server.lines)
        assert not [line for line in server.lines if line.startswith("MODE")]

    scenario(body)


def test_malformed_bot_token_sends_no_mode():
    async def body():
        server = FakeServer(bot_token="Bx")
        async with connected(server, join=("#Den",)):
            await server.until(lambda: "JOIN #Den" in server.lines)
        assert not [line for line in server.lines if line.startswith("MODE")]

    scenario(body)


def test_no_join_before_the_motd_ends():
    async def body():
        server = FakeServer(motd="372")
        async with connected(server, join=("#Den",)):
            await server.until(lambda: server.welcomed)
            await asyncio.sleep(0.3)
            assert "JOIN #Den" not in server.lines
            server.send(f":srv 376 {server.nick} :end of MOTD")
            await server.until(lambda: "JOIN #Den" in server.lines)

    scenario(body)


def test_missing_motd_numeric_also_readies_the_client():
    async def body():
        server = FakeServer(bot_token="B", motd="422")
        async with connected(server, join=("#Den",)):
            await server.until(lambda: "JOIN #Den" in server.lines)
        assert server.lines.index("MODE camosur +B") < server.lines.index("JOIN #Den")

    scenario(body)


def test_join_proceeds_when_the_server_sends_no_motd_numeric():
    async def body():
        server = FakeServer(motd="372")
        async with connected(server, join=("#Den",)):
            await server.until(lambda: "JOIN #Den" in server.lines)

    scenario(body)


def test_refused_join_is_logged(caplog):
    async def body():
        server = FakeServer()
        async with connected(server):
            await server.until(lambda: server.welcomed)
            server.send(f":srv 474 {server.nick} #Den :Cannot join channel (+b)")
            await wait_for(lambda: "join refused" in caplog.text)

    caplog.set_level("WARNING", logger="camosur.irc")
    scenario(body)
    assert "join refused numeric=474 channel=#Den" in caplog.text


def test_send_text_frames_each_kind():
    async def body():
        server = FakeServer()
        async with connected(server) as client:
            await server.until(lambda: server.welcomed)
            await client.send_text("#a", "PRIVMSG", "hi")
            await client.send_text("Bob", "NOTICE", "psst")
            await client.send_text("#a", "ACTION", "waves")
            await server.until(
                lambda: "PRIVMSG #a :\x01ACTION waves\x01" in server.lines
            )
        assert "PRIVMSG #a hi" in server.lines
        assert "NOTICE Bob psst" in server.lines

    scenario(body)


def test_stop_sends_quit():
    async def body():
        server = FakeServer()
        async with connected(server):
            await server.until(lambda: server.welcomed)
        await server.until(
            lambda: any(line.startswith("QUIT") for line in server.lines)
        )

    scenario(body)


async def read_command(reader):
    raw = await reader.readline()
    return raw.decode().rstrip("\r\n")


async def reply_with(writer, data):
    writer.write(data)
    await writer.drain()


async def negotiate_sasl(reader, writer):
    """Expects registration with CAP, then a SASL PLAIN login, and accepts it."""
    assert await read_command(reader) == "CAP LS 302"
    assert await read_command(reader) == "NICK camosur"
    assert await read_command(reader) == "USER camosur 0 * camosur"
    await reply_with(
        writer,
        b":srv CAP * LS * :multi-prefix sasl=EXTERNAL,PLAIN\r\n"
        b":srv CAP * LS :account-tag extended-join chghost\r\n",
    )
    assert await read_command(reader) == "CAP REQ :account-tag extended-join sasl"
    await reply_with(
        writer, b":srv CAP camosur ACK :account-tag extended-join sasl\r\n"
    )
    assert await read_command(reader) == "AUTHENTICATE PLAIN"
    await reply_with(writer, b"AUTHENTICATE +\r\n")
    auth_line = await read_command(reader)
    expected = base64.b64encode(b"camosur\x00camosur\x00s3cr3t").decode("ascii")
    assert auth_line == f"AUTHENTICATE {expected}"
    await reply_with(
        writer,
        b":srv 900 camosur camosur!~c@h camosur :You are now logged in as camosur\r\n"
        b":srv 903 camosur :SASL authentication successful\r\n",
    )
    assert await read_command(reader) == "CAP END"


async def welcome_with_accounts(reader, writer):
    """Welcomes the client and sends lines that carry accounts, and one that does not."""
    await reply_with(
        writer, b":srv 001 camosur :welcome\r\n:srv 376 camosur :end of MOTD\r\n"
    )
    assert await read_command(reader) == "JOIN #test"
    await reply_with(
        writer,
        b":camosur!~c@h JOIN #test camosur :camosur\r\n"
        b":alice!~a@h JOIN #test alice_acct :Alice\r\n"
        b"@account=alice_acct :alice!~a@h PRIVMSG #test :hello\r\n"
        b":alice!~a@h PRIVMSG camosur :logged out dm\r\n",
    )


def test_sasl_plain_success_and_capabilities_from_transcript():
    async def body():
        done = asyncio.Event()

        async def handler(reader, writer):
            await negotiate_sasl(reader, writer)
            await welcome_with_accounts(reader, writer)
            done.set()
            while await reader.readline():
                pass
            writer.close()

        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        stop = asyncio.Event()
        client = Recorder(
            reader,
            writer,
            stop,
            join=("#test",),
            sasl=irc.SaslPlain("camosur", "s3cr3t"),
        )
        task = asyncio.create_task(client.run())
        try:
            await asyncio.wait_for(done.wait(), 3)
            await wait_for(lambda: len(client.private_attrs) == 1)
            assert client.sasl_authenticated is True
            assert client.enabled_caps == {"account-tag", "extended-join", "sasl"}
            assert client.channel_attrs[1][3]["account"] == "alice_acct"
            assert client.channel_attrs[2][3]["account"] == "alice_acct"
            assert "account" not in client.private_attrs[0][3]
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)
            srv.close()

    scenario(body)


def test_sasl_plain_chunks_long_payload_and_exact_400_boundary():
    async def body():
        auth_lines = []

        async def handler(reader, writer):
            for _ in range(3):
                await reader.readline()
            writer.write(b":srv CAP * LS :sasl=PLAIN\r\n")
            await writer.drain()
            await reader.readline()  # CAP REQ
            writer.write(b":srv CAP camosur ACK :sasl\r\n")
            await writer.drain()
            await reader.readline()  # AUTHENTICATE PLAIN
            writer.write(b"AUTHENTICATE +\r\n")
            await writer.drain()
            while True:
                line = (await reader.readline()).decode().rstrip("\r\n")
                if not line.startswith("AUTHENTICATE "):
                    break
                auth_lines.append(line)
                if len(line.removeprefix("AUTHENTICATE ")) < 400:
                    break
            writer.write(b":srv 903 camosur :ok\r\n")
            await writer.drain()
            await reader.readline()  # CAP END
            writer.write(b":srv 001 camosur :hi\r\n:srv 376 camosur :end\r\n")
            await writer.drain()
            while await reader.readline():
                pass
            writer.close()

        # 291 bytes raw -> 388 b64? Let's pick exact 300 raw bytes -> 400 b64 bytes.
        # "u\x00u\x00" is 4 bytes, so 296-byte password gives 300 bytes -> 400 base64 chars.
        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        stop = asyncio.Event()
        client = Recorder(
            reader,
            writer,
            stop,
            sasl=irc.SaslPlain("u", "p" * 296),
        )
        task = asyncio.create_task(client.run())
        try:
            await wait_for(lambda: client.sasl_authenticated)
            assert len(auth_lines) == 2
            assert len(auth_lines[0].removeprefix("AUTHENTICATE ")) == 400
            assert auth_lines[1] == "AUTHENTICATE +"
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)
            srv.close()

    scenario(body)


@pytest.mark.parametrize(
    ("server_reply", "expected_error"),
    [
        (
            b":srv 904 camosur :SASL authentication failed\r\n",
            "SASL authentication failed",
        ),
        (b":srv CAP camosur NAK :sasl\r\n", "SASL capability rejected"),
    ],
)
def test_sasl_failure_raises_connection_error(server_reply, expected_error):
    async def body():
        async def handler(reader, writer):
            for _ in range(3):
                await reader.readline()
            writer.write(b":srv CAP * LS :sasl=PLAIN\r\n")
            await writer.drain()
            await reader.readline()  # CAP REQ
            if b"NAK" in server_reply:
                writer.write(server_reply)
                await writer.drain()
            else:
                writer.write(b":srv CAP camosur ACK :sasl\r\n")
                await writer.drain()
                await reader.readline()  # AUTHENTICATE PLAIN
                writer.write(b"AUTHENTICATE +\r\n")
                await writer.drain()
                await reader.readline()  # AUTHENTICATE <b64>
                writer.write(server_reply)
                await writer.drain()
            while await reader.readline():
                pass
            writer.close()

        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        stop = asyncio.Event()
        client = Recorder(
            reader,
            writer,
            stop,
            sasl=irc.SaslPlain("camosur", "wrong"),
        )
        try:
            with pytest.raises(ConnectionError, match=expected_error):
                await asyncio.wait_for(client.run(), 3)
        finally:
            srv.close()

    scenario(body)


def test_sasl_missing_from_cap_ls_raises():
    async def body():
        async def handler(reader, writer):
            for _ in range(3):
                await reader.readline()
            writer.write(b":srv CAP * LS :account-tag extended-join\r\n")
            await writer.drain()
            while await reader.readline():
                pass
            writer.close()

        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        stop = asyncio.Event()
        client = Recorder(
            reader,
            writer,
            stop,
            sasl=irc.SaslPlain("camosur", "pw"),
        )
        try:
            with pytest.raises(ConnectionError, match="SASL PLAIN not supported"):
                await asyncio.wait_for(client.run(), 3)
        finally:
            srv.close()

    scenario(body)


def test_no_cap_services_fallback_still_registers():
    async def body():
        async def handler(reader, writer):
            for _ in range(3):
                await reader.readline()
            writer.write(
                b":srv 421 * CAP :Unknown command\r\n"
                b":srv 001 camosur :welcome\r\n"
                b":srv 376 camosur :end\r\n"
            )
            await writer.drain()
            while await reader.readline():
                pass
            writer.close()

        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        stop = asyncio.Event()
        client = Recorder(reader, writer, stop)
        task = asyncio.create_task(client.run())
        try:
            await wait_for(lambda: client.is_ready)
            assert client.enabled_caps == set()
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)
            srv.close()

    scenario(body)


def test_extended_join_account_tracking_and_nick_quit_lifecycle():
    async def body():
        async def handler(reader, writer):
            for _ in range(3):
                await reader.readline()
            writer.write(b":srv CAP * LS :extended-join\r\n")
            await writer.drain()
            await reader.readline()  # CAP REQ
            writer.write(b":srv CAP camosur ACK :extended-join\r\n")
            await writer.drain()
            await reader.readline()  # CAP END
            writer.write(b":srv 001 camosur :hi\r\n:srv 376 camosur :end\r\n")
            await writer.drain()
            await reader.readline()  # JOIN #test
            writer.write(
                b":camosur!~c@h JOIN #test * :camosur\r\n"
                b":bob!~b@h JOIN #test bob_acct :Bob\r\n"
                b":bob!~b@h PRIVMSG #test :hi\r\n"
                b":bob!~b@h NICK :bobby\r\n"
                b":bobby!~b@h PRIVMSG camosur :dm\r\n"
                b":bobby!~b@h QUIT :bye\r\n"
            )
            await writer.drain()
            while await reader.readline():
                pass
            writer.close()

        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        stop = asyncio.Event()
        client = Recorder(reader, writer, stop, join=("#test",))
        task = asyncio.create_task(client.run())
        try:
            await wait_for(lambda: len(client.channel_attrs) >= 5)
            await wait_for(lambda: len(client.private_attrs) == 1)
            assert client.channel_attrs[1][3]["account"] == "bob_acct"
            assert client.channel_attrs[2][3]["account"] == "bob_acct"
            assert client.channel_attrs[3][3]["account"] == "bob_acct"
            assert client.private_attrs[0][3]["account"] == "bob_acct"
            assert "bobby" not in client.accounts
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)
            srv.close()

    scenario(body)


def test_account_notify_updates_tracked_accounts():
    async def body():
        req_lines = []

        async def handler(reader, writer):
            for _ in range(3):
                await reader.readline()
            writer.write(b":srv CAP * LS :account-notify extended-join\r\n")
            await writer.drain()
            req = (await reader.readline()).decode().strip()
            req_lines.append(req)
            writer.write(b":srv CAP camosur ACK :account-notify extended-join\r\n")
            await writer.drain()
            await reader.readline()  # CAP END
            writer.write(b":srv 001 camosur :hi\r\n:srv 376 camosur :end\r\n")
            await writer.drain()
            await reader.readline()  # JOIN #test
            writer.write(
                b":camosur!~c@h JOIN #test * :camosur\r\n"
                b":bob!~b@h JOIN #test * :Bob\r\n"
                b":bob!~b@h ACCOUNT bob_acct\r\n"
                b":bob!~b@h PRIVMSG #test :logged in\r\n"
                b":bob!~b@h ACCOUNT *\r\n"
                b":bob!~b@h PRIVMSG #test :logged out\r\n"
            )
            await writer.drain()
            while await reader.readline():
                pass
            writer.close()

        srv = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        stop = asyncio.Event()
        client = Recorder(reader, writer, stop, join=("#test",))
        task = asyncio.create_task(client.run())
        try:
            await wait_for(lambda: len(client.channel_attrs) >= 4)
            assert "account-notify" in req_lines[0]
            assert client.channel_attrs[2][3]["account"] == "bob_acct"
            assert "account" not in client.channel_attrs[3][3]
            assert "bob" not in client.accounts
        finally:
            stop.set()
            await asyncio.wait_for(task, 5)
            srv.close()

    scenario(body)


def test_nick_changed_fires_on_fallback_welcome_and_self_rename():
    async def body():
        server = FakeServer(taken={"camosur"})
        async with connected(server) as client:
            await server.until(lambda: server.welcomed)
            await wait_for(lambda: client.nick_changes == ["camosur_"])
            server.send(":camosur_!~u@h NICK :Guest123")
            await wait_for(lambda: client.nick_changes == ["camosur_", "Guest123"])

    scenario(body)


async def run_until_eof(server, *lines):
    await server.start()
    reader, writer = await asyncio.open_connection("127.0.0.1", server.port)
    client = Recorder(reader, writer, asyncio.Event())
    task = asyncio.create_task(client.run())
    try:
        await server.until(lambda: server.welcomed)
        for line in lines:
            server.send(line)
        server.writer.close()
        with pytest.raises(ConnectionError) as raised:
            await asyncio.wait_for(task, 3)
    finally:
        await server.stop()
    return str(raised.value)


def test_a_server_error_reason_rides_the_eof_and_is_logged(caplog):
    reason = "Closing Link: bot[192.0.2.1] (G-lined: test reason)"

    async def body():
        return await run_until_eof(FakeServer(), f"ERROR :{reason}")

    caplog.set_level("INFO", logger="camosur.irc")
    assert scenario_result(body) == reason
    assert f"server error reason={reason}" in caplog.text


def test_a_plain_eof_raises_the_closed_message():
    async def body():
        return await run_until_eof(FakeServer())

    assert scenario_result(body) == irc.CLOSED


def test_a_server_error_reason_outlives_a_silent_server():
    async def body():
        client = irc.Client(
            asyncio.StreamReader(),
            None,
            identity=irc.Identity(("bot",), "bot", "bot", "test"),
            timing=irc.Timing(idle_ping=0.01),
            stop=asyncio.Event(),
        )
        client.on_error(irc.Message("ERROR", ["Closing Link: x (K-lined: test)"]))
        client.pinged = True
        with pytest.raises(ConnectionError) as raised:
            await client.read_loop()
        return str(raised.value)

    assert scenario_result(body) == "Closing Link: x (K-lined: test)"


def scenario_result(coroutine):
    return asyncio.run(coroutine())


ADA = {"##Ada|": {"ada": ("~a", "h1"), "bob": ("~b", "h2")}}


def test_whox_join_fills_member_accounts():
    async def body():
        server = FakeServer(members=ADA, accounts={"ada": "Ada"})
        async with connected(server, join=("##Ada|",)) as client:
            await wait_for(lambda: "##ada|" in client.member_maps)
            assert "WHO ##Ada| %tcuhna,1" in server.lines
            assert client.member_maps["##ada|"] == {
                "ada": "ada!~a@h1",
                "bob": "bob!~b@h2",
            }
            assert client.accounts == {"ada": "Ada"}
            assert client.listed == {"##ada|"}
            server.send(":srv 354 camosur 9 ##Ada| ~e h3 eve Ada")
            server.send(":srv 354 camosur 1 ##Ada| ~e h3")
            server.send(":bob!~b@h2 PRIVMSG ##Ada| :done")
            await wait_for(lambda: "PRIVMSG" in client.kinds("##ada|"))
            assert client.accounts == {"ada": "Ada"}

    scenario(body)


def test_a_channel_is_not_listed_until_its_who_ends():
    async def body():
        server = FakeServer(members=ADA, accounts={})
        server.on_who = lambda msg: None
        async with connected(server, join=("##Ada|",)) as client:
            await server.until(lambda: "WHO ##Ada| %tcuhna,1" in server.lines)
            assert client.listed == set()
            server.send(":srv 315 camosur ##Ada| :End of WHO list")
            await wait_for(lambda: client.listed == {"##ada|"})
            client.send("PART", "##Ada|")
            await client.flush()
            await wait_for(lambda: not client.channels)
            assert client.listed == set()

    scenario(body)


def test_an_account_change_is_reported_for_each_shared_channel():
    async def body():
        server = FakeServer(members=ADA, accounts={"ada": "Ada"})
        async with connected(server, join=("##Ada|",)) as client:
            await wait_for(lambda: "##ada|" in client.member_maps)
            server.send(":ada!~a@h1 ACCOUNT *")
            await wait_for(lambda: client.account_changes == ["##ada|"])
            assert client.accounts == {}
            server.send(":bob!~b@h2 ACCOUNT Bob")
            await wait_for(lambda: len(client.account_changes) == 2)
            assert client.accounts == {"bob": "Bob"}

    scenario(body)


def test_an_invite_reports_the_channel_and_the_inviters_account():
    async def body():
        server = FakeServer(caps="account-tag")
        async with connected(server) as client:
            await server.until(lambda: server.welcomed)
            server.send("@account=Ada :ada!~a@h1 INVITE bob ##Ada|")
            server.send("@account=Ada :ada!~a@h1 INVITE camosur ##Ada|")
            server.send(":eve!~e@h3 INVITE camosur ##Ada|")
            await wait_for(lambda: len(client.invites) == 2)
            assert client.invites == [
                ("##ada|", "ada!~a@h1", "Ada"),
                ("##ada|", "eve!~e@h3", ""),
            ]

    scenario(body)


def test_leaving_a_channel_forgets_the_accounts_seen_only_there():
    async def body():
        members = {**ADA, "#Den": {"bob": ("~b", "h2")}}
        server = FakeServer(members=members, accounts={"ada": "Ada", "bob": "Bob"})
        async with connected(server, join=("##Ada|", "#Den")) as client:
            await wait_for(lambda: client.listed == {"##ada|", "#den"})
            client.send("PART", "##Ada|")
            await client.flush()
            await wait_for(lambda: "##ada|" not in client.channels)
            assert client.accounts == {"bob": "Bob"}

    scenario(body)
