import asyncio
import contextlib
import socket
from dataclasses import replace

import pytest

from camosur.irc.tests.support import FakeServer, scenario, wait_for
from camosur.relay.supervisor import Seams
from camosur.relay.tests.support import CONFIG, EFNET, FakeStore, running

IDENT_CONFIG = replace(CONFIG, networks={"efnet": replace(EFNET, ident=True)})


async def ident_exchange(relay, payload, *, close=True):
    port = next(
        sock.getsockname()[1]
        for sock in relay.ident.server.sockets
        if sock.family == socket.AF_INET
    )
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(payload)
    await writer.drain()
    if close:
        writer.write_eof()
    reply = await asyncio.wait_for(reader.read(), 3)
    writer.close()
    return reply


@contextlib.asynccontextmanager
async def ident_relay():
    store, server = FakeStore(), FakeServer()
    async with running(store, server, config=IDENT_CONFIG, ident_port=0) as relay:
        await wait_for(lambda: relay.ident.links and relay.ident.server)
        yield relay, server


def _only_link(relay):
    return next(iter(relay.ident.links.items()))


def test_ident_refuses_a_remote_port_other_than_the_irc_port():
    async def body():
        async with ident_relay() as (relay, server):
            lport, (sock, _, user) = _only_link(relay)
            relay.ident.links[lport] = (sock, ("127.0.0.1", 6697), user)
            reply = await ident_exchange(relay, f"{lport} , {server.port}\r\n".encode())
            assert reply == f"{lport} , {server.port} : ERROR : NO-USER\r\n".encode()

    scenario(body)


def test_ident_answers_userid_when_the_ports_and_peer_match():
    async def body():
        async with ident_relay() as (relay, _):
            lport, (sock, _, user) = _only_link(relay)
            relay.ident.links[lport] = (sock, ("::ffff:127.0.0.1", 6697), user)
            reply = await ident_exchange(relay, f"{lport} , 6697\r\n".encode())
            assert reply == f"{lport} , 6697 : USERID : UNIX : camosur\r\n".encode()

    scenario(body)


def test_ident_refuses_the_wrong_local_port():
    async def body():
        async with ident_relay() as (relay, _):
            lport, (sock, _, user) = _only_link(relay)
            relay.ident.links[lport] = (sock, ("127.0.0.1", 6697), user)
            wrong = lport + 1
            reply = await ident_exchange(relay, f"{wrong} , 6697\r\n".encode())
            assert reply == f"{wrong} , 6697 : ERROR : NO-USER\r\n".encode()

    scenario(body)


def test_ident_waits_for_a_connection_still_in_its_handshake():
    async def body():
        async with ident_relay() as (relay, _):
            lport, (sock, _, user) = _only_link(relay)
            relay.ident.unregister_link(lport)

            async def register_late():
                await asyncio.sleep(0.05)
                relay.ident.register_link(sock, ("127.0.0.1", 6697), user)

            late = asyncio.create_task(register_late())
            reply = await ident_exchange(relay, f"{lport} , 6697\r\n".encode())
            await late
            assert reply == f"{lport} , 6697 : USERID : UNIX : camosur\r\n".encode()

    scenario(body)


def test_ident_refuses_a_querier_that_is_not_the_irc_peer():
    async def body():
        async with ident_relay() as (relay, _):
            lport, (sock, _, user) = _only_link(relay)
            relay.ident.links[lport] = (sock, ("192.0.2.1", 6697), user)
            reply = await ident_exchange(relay, f"{lport} , 6697\r\n".encode())
            assert reply == f"{lport} , 6697 : ERROR : NO-USER\r\n".encode()

    scenario(body)


@pytest.mark.parametrize(
    "payload", [b"hello\r\n", b"1 , 2 , 3\r\n", b"99999999 , 1\r\n"]
)
def test_ident_rejects_a_malformed_line(payload):
    async def body():
        async with ident_relay() as (relay, _):
            reply = await ident_exchange(relay, payload)
            assert reply == b"0 , 0 : ERROR : INVALID-PORT\r\n"

    scenario(body)


def test_ident_closes_on_an_oversize_line_without_replying():
    async def body():
        async with ident_relay() as (relay, _):
            assert await ident_exchange(relay, b"1" * 5000 + b"\r\n") == b""


def test_ident_caps_concurrent_connections():
    async def body():
        async with ident_relay() as (relay, _):
            relay.ident._semaphore = asyncio.Semaphore(1)
            port = next(
                sock.getsockname()[1]
                for sock in relay.ident.server.sockets
                if sock.family == socket.AF_INET
            )
            r1, w1 = await asyncio.open_connection("127.0.0.1", port)
            try:
                await asyncio.sleep(0.05)
                r2, w2 = await asyncio.open_connection("127.0.0.1", port)
                try:
                    reply = await asyncio.wait_for(r2.read(), 2)
                    assert reply == b""
                finally:
                    w2.close()
            finally:
                w1.close()

    scenario(body)

    scenario(body)


def test_ident_closes_a_silent_client_after_the_timeout():
    async def body():
        async with ident_relay() as (relay, _):
            assert await ident_exchange(relay, b"", close=False) == b""

    scenario(body)


def test_ident_refuses_while_no_irc_connection_is_live():
    async def body():
        async with ident_relay() as (relay, _):
            relay.ident.links.clear()
            reply = await ident_exchange(relay, b"1 , 6697\r\n")
            assert reply == b"1 , 6697 : ERROR : NO-USER\r\n"

    scenario(body)


def test_no_ident_server_when_ident_is_off():
    async def body():
        async with running(FakeStore(), FakeServer(), ident_port=0) as relay:
            await wait_for(lambda: relay.connected)
            assert relay.ident.server is None

    scenario(body)


def test_relay_connects_without_ident_when_the_port_cannot_be_bound():
    async def body():
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as taken:
            taken.bind(("::", 0))
            taken.listen()
            port = taken.getsockname()[1]
            async with running(
                FakeStore(), FakeServer(), config=IDENT_CONFIG, ident_port=port
            ) as relay:
                await wait_for(lambda: relay.connected)
                assert relay.ident.server is None

    scenario(body)


def test_ident_tracks_two_simultaneous_links_by_local_port():
    async def body():
        from camosur.relay.config import Config, NetworkConfig

        cfg = Config(
            networks={
                "efnet": NetworkConfig(
                    "efnet", ("ef.test",), ("efbot",), "ef", socket.AF_INET6, True
                ),
                "tilde": NetworkConfig(
                    "tilde", ("ti.test",), ("tibot",), "ti", socket.AF_INET6, True
                ),
            }
        )
        srv1, srv2 = FakeServer(), FakeServer()
        await srv1.start()
        await srv2.start()

        async def opener(network, host):
            port = srv1.port if network.name == "efnet" else srv2.port
            return await asyncio.open_connection("127.0.0.1", port)

        from camosur.relay.supervisor import Relay
        from camosur.relay.tests.support import FAST, LINK

        relay = Relay(
            cfg,
            FakeStore(),
            lambda v, _ts=None: None,
            seams=Seams(opener, FAST, LINK, ident_port=0),
        )
        task = asyncio.create_task(relay.run())
        try:
            await wait_for(lambda: len(relay.ident.links) == 2 and relay.ident.server)
            replies = {}
            for lport, (_, peer, _) in relay.ident.links.items():
                replies[lport] = await ident_exchange(
                    relay, f"{lport} , {peer[1]}\r\n".encode()
                )
            usernames = {r.decode().split(" : ")[-1].strip() for r in replies.values()}
            assert usernames == {"efbot", "tibot"}
        finally:
            relay.stop.set()
            await asyncio.wait_for(task, 5)
            await srv1.stop()
            await srv2.stop()

    scenario(body)
