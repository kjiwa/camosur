import asyncio
import re
import socket
from pathlib import Path

from camosur.irc.tests.support import FakeServer, scenario, wait_for
from camosur.relay.config import Config, NetworkConfig
from camosur.relay.store import Store
from camosur.relay.supervisor import STOPPED, Relay, Seams
from camosur.relay.tests.support import CONFIG, FAST, LINK, FakeStore, running
from camosur.shared.sqlite import Db


def test_two_relays_over_one_store_both_connect():
    async def body():
        store = Store(Db())
        first, second = FakeServer(), FakeServer()
        async with running(store, first), running(store, second):
            await first.until(lambda: first.welcomed)
            await second.until(lambda: second.welcomed)

    scenario(body)


def test_written_fires_once_per_stored_event():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#a"}
        calls = []
        async with running(store, server, written=lambda: calls.append(1)) as relay:
            await server.until(lambda: "WHO #a" in server.lines)
            server.send(":bob!~bob@h1 PRIVMSG #a :one")
            server.send(":bob!~bob@h1 PRIVMSG #a :two")
            await wait_for(lambda: len(store.events) >= 2)
            await wait_for(lambda: len(calls) == len(store.events))
            relay.stop.set()
        assert len(calls) == len(store.events)

    scenario(body)


def test_stop_sends_quit_flushes_events():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#a"}
        async with running(store, server) as relay:
            await server.until(lambda: "WHO #a" in server.lines)
            server.send(":bob!~bob@h1 PRIVMSG #a :last words")
            await asyncio.sleep(0.05)
            relay.stop.set()
            await server.until(lambda: "QUIT :shutting down" in server.lines)
        assert relay.result == 0
        assert "say" in store.kinds("CHAN#efnet##a")

    scenario(body)


def test_reconnects_to_next_server_after_failure():
    async def body():
        store, server = FakeStore(), FakeServer()
        hosts = []

        async def opener(network, host):
            hosts.append(host)
            if len(hosts) == 1:
                raise ConnectionRefusedError
            return await asyncio.open_connection("127.0.0.1", server.port)

        async with running(store, server, opener):
            await server.until(lambda: server.welcomed)
        assert hosts[:2] == ["one.test", "two.test"]

    scenario(body)


def test_reconnects_after_server_drops_connection():
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            server.writer.close()
            await server.until(lambda: server.connections == 2 and server.welcomed)

    scenario(body)


def test_connected_metric_reports_state():
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server) as relay:
            await server.until(lambda: server.welcomed)
            await wait_for(lambda: 1 in relay.metrics)
        assert relay.metrics[0] in (0, 1)

    scenario(body)


def test_emit_accepts_every_attribute_the_relay_passes():
    root = Path(__file__).resolve().parents[2]
    source = (root / "relay" / "session.py").read_text()
    source += (root / "irc" / "client.py").read_text()
    calls = re.findall(
        r"\b(?:emit|emit_ctcp|channel_event)\((.*?)\)\n", source, re.DOTALL
    )
    names = {name for call in calls for name in re.findall(r"(?<![\w.])(\w+)=", call)}
    names |= {"text"}  # text_of() builds {"text": ...}
    assert {"new_nick", "target", "command", "self_line"} <= names

    relay = Relay(CONFIG, FakeStore(), lambda value: None)
    relay.emit("CHAN#a", "X", "a!u@h", **dict.fromkeys(sorted(names), "v"))
    _, _, _, _, item = relay.queue.get_nowait()
    assert set(item) == {
        "kind",
        "source",
        *(n for n in names if n != "self_line"),
        "self",
    }


def test_queue_drops_oldest_when_full():
    relay = Relay(CONFIG, FakeStore(), lambda value: None, seams=Seams(queue_maxsize=2))
    relay.emit("CHAN#a", "say", "a!u@h", text="one")
    relay.emit("CHAN#a", "say", "a!u@h", text="two")
    relay.emit("CHAN#a", "say", "a!u@h", text="three")

    assert relay.queue.qsize() == 2
    texts = []
    while not relay.queue.empty():
        _, _, _, _, item = relay.queue.get_nowait()
        texts.append(item["text"])
        relay.queue.task_done()
    assert texts == ["two", "three"]


def test_relay_pins_only_hosts_with_a_fingerprint(monkeypatch):
    seen = []

    async def fake_open_tls(host, family, fingerprint=None):
        seen.append((host, family, fingerprint))

    monkeypatch.setattr("camosur.irc.open_tls", fake_open_tls)
    config = Config(
        networks={
            "efnet": NetworkConfig(
                name="efnet",
                servers=("a.test", "b.test"),
                nicks=("x",),
                realname="x",
                family=socket.AF_INET,
                ident=False,
                fingerprints={"a.test": "ab" * 32},
            )
        }
    )
    relay = Relay(config, FakeStore(), lambda value: None)
    net = config.networks["efnet"]
    asyncio.run(relay.opener(net, "a.test"))
    asyncio.run(relay.opener(net, "b.test"))
    assert seen == [
        ("a.test", socket.AF_INET, "ab" * 32),
        ("b.test", socket.AF_INET, None),
    ]


def test_site_up_sends_one_sample_per_calendar_minute_under_put_latency(monkeypatch):
    import random

    rng = random.Random(42)
    clock = [1763683217.3]  # 2025-11-21T00:00:17.3Z
    samples = []

    async def fake_sleep(seconds):
        clock[0] += max(0.0, seconds)
        if len(samples) >= 600:
            raise asyncio.CancelledError

    def fake_metric(*args):
        clock[0] += rng.uniform(0.1, 2.0)
        samples.append(args)

    monkeypatch.setattr("camosur.relay.supervisor.time.time", lambda: clock[0])
    monkeypatch.setattr("camosur.relay.supervisor.asyncio.sleep", fake_sleep)

    relay = Relay(CONFIG, FakeStore(), fake_metric)
    relay.set_connected("efnet", True)

    async def body():
        try:
            await relay.report_metric()
        except asyncio.CancelledError:
            pass

    asyncio.run(body())

    assert len(samples) == 600
    timestamps = [ts for _, ts in samples]
    assert all(ts % 60 == 0 for ts in timestamps)
    assert [b - a for a, b in zip(timestamps[:-1], timestamps[1:], strict=True)] == [
        60
    ] * 599


def test_multi_network_relay_connects_both_routes_outbox_and_reports_site_up():
    async def body():
        store = Store(Db())
        efnet_srv, tilde_srv = FakeServer(), FakeServer()
        await efnet_srv.start()
        await tilde_srv.start()
        store.db.put(
            "CHAN#efnet##a", "META", {"network": "efnet", "name": "#a", "joined": True}
        )
        store.db.put(
            "CHAN#tilde##b", "META", {"network": "tilde", "name": "#b", "joined": True}
        )
        config = Config(
            networks={
                "efnet": NetworkConfig(
                    "efnet", ("ef.test",), ("ef_bot",), "ef", socket.AF_INET6, False
                ),
                "tilde": NetworkConfig(
                    "tilde", ("ti.test",), ("ti_bot",), "ti", socket.AF_INET6, False
                ),
            }
        )

        async def opener(network, host):
            port = efnet_srv.port if network.name == "efnet" else tilde_srv.port
            return await asyncio.open_connection("127.0.0.1", port)

        seams = Seams(opener, FAST, LINK)
        relay = Relay(config, store, lambda v, _ts=None: None, seams=seams)
        task = asyncio.create_task(relay.run())
        try:
            await efnet_srv.until(lambda: "JOIN #a" in efnet_srv.lines)
            await tilde_srv.until(lambda: "JOIN #b" in tilde_srv.lines)
            assert relay.connected is True
            assert "NICK ef_bot" in efnet_srv.lines
            assert "NICK ti_bot" in tilde_srv.lines

            store.db.put(
                "OUTBOX",
                "2020-01-01T00:00:00.000Z#1",
                {
                    "network": "tilde",
                    "target": "#b",
                    "text": "hello tilde",
                    "kind": "say",
                },
            )
            await tilde_srv.until(lambda: "PRIVMSG #b :hello tilde" in tilde_srv.lines)
            assert not any("hello tilde" in ln for ln in efnet_srv.lines)

            relay.set_connected("tilde", False)
            assert relay.connected is False
        finally:
            relay.stop.set()
            await asyncio.wait_for(task, 5)
            await efnet_srv.stop()
            await tilde_srv.stop()

    scenario(body)


def test_the_log_names_the_peer_and_the_servers_reason(caplog):
    reason = "Closing Link: bot[192.0.2.1] (G-lined: test reason)"

    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            server.send(f"ERROR :{reason}")
            server.writer.close()
            await wait_for(lambda: "session ended" in caplog.text)

    caplog.set_level("INFO", logger="relay")
    scenario(body)
    assert "connected network=efnet host=one.test peer=127.0.0.1" in caplog.text
    assert f"session ended network=efnet error=ConnectionError detail={reason}" in (
        caplog.text
    )


def test_welcome_writes_the_link_up_and_a_failed_session_writes_it_down():
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            await wait_for(lambda: ("efnet", True, "") in store.links)
            server.send("ERROR :Closing Link: x (G-lined: test reason)")
            server.writer.close()
            await wait_for(lambda: any(not link[1] for link in store.links))
        down = [link for link in store.links if not link[1]]
        assert down[0] == (
            "efnet",
            False,
            "Closing Link: x (G-lined: test reason)",
        )

    scenario(body)


def test_a_failure_without_a_message_is_named_by_its_type():
    async def body():
        store = FakeStore()

        async def opener(network, host):
            raise TimeoutError

        async with running(store, FakeServer(), opener):
            await wait_for(lambda: store.links)
        assert store.links[0] == ("efnet", False, "TimeoutError")

    scenario(body)


def test_a_clean_stop_writes_the_link_down():
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            await wait_for(lambda: ("efnet", True, "") in store.links)
        assert store.links[-1] == ("efnet", False, STOPPED)

    scenario(body)
