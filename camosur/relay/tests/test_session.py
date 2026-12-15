import asyncio

from camosur.irc.tests.support import FakeServer, scenario, wait_for
from camosur.relay.tests.support import FakeStore, running


async def in_channel(store, server, name="#a"):
    """Waits until the session is in `name`, then forgets the events of getting there."""
    await wait_for(lambda: name in store.members)
    store.events.clear()


def test_registers_joins_and_stores_events_in_order():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#Den"}
        async with running(store, server):
            await server.until(lambda: "JOIN #Den" in server.lines)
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
            await wait_for(lambda: len(store.events) >= 5)
        chan = [
            (e["kind"], e.get("text"))
            for p, _, e in store.events
            if p == "CHAN#efnet##den"
        ]
        assert chan == [
            ("JOIN", None),
            ("say", "hello"),
            ("act", "waves"),
            ("TOPIC", "new topic"),
        ]
        assert store.kinds("PRIV#efnet#bob") == ["say"]
        seqs = [s for _, s, _ in store.events]
        assert seqs == sorted(seqs)

    scenario(body)


def test_outbox_line_is_claimed_then_sent_once():
    async def body():
        store, server = FakeStore(), FakeServer()
        item = {"sk": "t#1", "target": "#Den", "text": "hello world"}
        store.joined = {"#Den"}
        async with running(store, server):
            await server.until(lambda: "WHO #Den" in server.lines)
            store.outbox.append(item)
            await server.until(lambda: "PRIVMSG #Den :hello world" in server.lines)
            assert store.outbox == []
            await asyncio.sleep(0.2)
            assert server.lines.count("PRIVMSG #Den :hello world") == 1
        assert ("say", True) in [
            (e["kind"], e.get("self"))
            for p, _, e in store.events
            if p == "CHAN#efnet##den"
        ]

    scenario(body)


def test_outbox_line_lost_claim_is_not_sent():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.lose_claims = 1
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            store.outbox.append({"sk": "t#1", "target": "#a", "text": "dup"})
            await asyncio.sleep(0.2)
            assert not any("dup" in line for line in server.lines)

    scenario(body)


def test_outbox_kinds_and_private_target():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#a"}
        async with running(store, server):
            await in_channel(store, server)
            store.outbox.append(
                {"sk": "t#1", "target": "Bob", "text": "hi", "kind": "notice"}
            )
            store.outbox.append(
                {"sk": "t#2", "target": "#a", "text": "waves", "kind": "act"}
            )
            await server.until(lambda: "NOTICE Bob hi" in server.lines)
            await server.until(
                lambda: "PRIVMSG #a :\x01ACTION waves\x01" in server.lines
            )
            await wait_for(lambda: len(store.events) == 2)
        assert store.kinds("PRIV#efnet#bob") == ["notice"]
        assert store.kinds("CHAN#efnet##a") == ["act"]

    scenario(body)


def test_outbox_text_cannot_inject_a_command():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#a"}
        async with running(store, server):
            await in_channel(store, server)
            store.outbox.append(
                {"sk": "t#1", "target": "#a", "text": "hi\r\nQUIT :pwned"}
            )
            store.outbox.append(
                {"sk": "t#6", "target": "#a", "text": "\x01VERSION\x01"}
            )
            store.outbox.append({"sk": "t#2", "target": "#a b", "text": "x"})
            store.outbox.append({"sk": "t#3", "target": "#a\r\nQUIT", "text": "x"})
            store.outbox.append(
                {"sk": "t#4", "target": "#a", "text": "x", "kind": "KICK"}
            )
            store.outbox.append({"sk": "t#5", "target": "#a", "text": "  "})
            await server.until(lambda: "PRIVMSG #a :hiQUIT :pwned" in server.lines)
            await asyncio.sleep(0.2)
            assert not any(line.startswith("QUIT") for line in server.lines)
            assert "PRIVMSG #a VERSION" in server.lines
            assert not any("\x01" in line for line in server.lines)
            assert store.outbox == []
            assert len(store.events) == 2

    scenario(body)


def test_long_outbox_text_is_split():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#a"}
        async with running(store, server):
            await in_channel(store, server)
            store.outbox.append(
                {"sk": "t#1", "target": "#a", "text": " ".join(["word"] * 200)}
            )
            await server.until(
                lambda: sum(line.startswith("PRIVMSG #a") for line in server.lines) == 3
            )
            assert all(len(line.encode()) <= 512 for line in server.lines)

    scenario(body)


def test_reconcile_joins_and_parts():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#one"}
        async with running(store, server):
            await server.until(lambda: "JOIN #one" in server.lines)
            store.joined = {"#one", "#two"}
            await server.until(lambda: "JOIN #two" in server.lines)
            store.joined = {"#two"}
            await server.until(lambda: "PART #one" in server.lines)
            await asyncio.sleep(0.2)
            assert server.lines.count("JOIN #two") == 1

    scenario(body)


def test_members_tracked_and_quit_fans_out_to_shared_channels():
    async def body():
        store = FakeStore()
        store.joined = {"#a", "#b", "#c"}
        server = FakeServer(
            members={
                "#a": {"Bob": ("~bob", "h1"), "Amy": ("~amy", "h2")},
                "#b": {"Bob": ("~bob", "h1")},
                "#c": {"Amy": ("~amy", "h2")},
            }
        )
        async with running(store, server):
            await wait_for(lambda: set(store.members) == {"#a", "#b", "#c"})
            assert store.members["#a"] == {"bob": "Bob!~bob@h1", "amy": "Amy!~amy@h2"}
            server.send(":Bob!~bob@h1 QUIT :gone")
            await wait_for(lambda: store.members["#a"] == {"amy": "Amy!~amy@h2"})
            await wait_for(lambda: store.members["#b"] == {})
        assert store.kinds("CHAN#efnet##a").count("QUIT") == 1
        assert store.kinds("CHAN#efnet##b").count("QUIT") == 1
        assert "QUIT" not in store.kinds("CHAN#efnet##c")

    scenario(body)


def test_nick_change_rekeys_members_and_emits_per_channel():
    async def body():
        store = FakeStore()
        store.joined = {"#a"}
        server = FakeServer(members={"#a": {"Bob": ("~bob", "h1")}})
        async with running(store, server):
            await wait_for(lambda: store.members.get("#a") == {"bob": "Bob!~bob@h1"})
            server.send(":Bob!~bob@h1 NICK :Robert")
            await wait_for(lambda: store.members["#a"] == {"robert": "Robert!~bob@h1"})
        nick_events = [e for p, _, e in store.events if e["kind"] == "NICK"]
        assert nick_events[0]["new_nick"] == "Robert"

    scenario(body)


def test_part_and_kick_update_members():
    async def body():
        store = FakeStore()
        store.joined = {"#a"}
        server = FakeServer(
            members={"#a": {"Bob": ("~bob", "h1"), "Amy": ("~amy", "h2")}}
        )
        async with running(store, server):
            await wait_for(lambda: len(store.members.get("#a", {})) == 2)
            server.send(":Bob!~bob@h1 PART #a :later")
            server.send(":op!~op@h3 KICK #a Amy :behave")
            await wait_for(lambda: store.members["#a"] == {})
        assert store.kinds("CHAN#efnet##a").count("PART") == 1
        kick = next(e for _, _, e in store.events if e["kind"] == "KICK")
        assert (kick["target"], kick["text"]) == ("Amy", "behave")

    scenario(body)


def test_session_emits_account_tag_from_irc_events():
    async def body():
        store = FakeStore()
        store.joined = {"#a"}
        server = FakeServer(caps="account-tag")
        async with running(store, server):
            await server.until(lambda: "WHO #a" in server.lines)
            server.send("@account=alice :alice!~a@h PRIVMSG #a :hi")
            server.send("@account=alice :alice!~a@h PRIVMSG camosur :status")
            await wait_for(lambda: len(store.events) >= 3)
        chan_msg = next(
            e for p, _, e in store.events if p == "CHAN#efnet##a" and e["kind"] == "say"
        )
        dm_msg = next(e for p, _, e in store.events if p == "PRIV#efnet#alice")
        assert chan_msg["account"] == "alice"
        assert dm_msg["account"] == "alice"

    scenario(body)


def test_outbox_reply_to_propagates_to_emitted_self_event():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#a"}
        async with running(store, server):
            await in_channel(store, server)
            store.outbox.append(
                {
                    "sk": "t#1",
                    "target": "#a",
                    "text": "Digging that vibe",
                    "kind": "say",
                    "reply_to": "frank",
                }
            )
            await wait_for(lambda: len(store.events) == 1)
        _, _, event = store.events[0]
        assert event["self"] is True
        assert event["reply_to"] == "frank"

    scenario(body)


def test_outbox_opener_mark_propagates_to_emitted_self_event():
    async def body():
        store, server = FakeStore(), FakeServer()
        store.joined = {"#a"}
        async with running(store, server):
            await in_channel(store, server)
            store.outbox.append(
                {
                    "sk": "t#1",
                    "target": "#a",
                    "text": "quiet in here",
                    "kind": "say",
                    "opener": True,
                }
            )
            await wait_for(lambda: len(store.events) == 1)
        _, _, event = store.events[0]
        assert event["opener"] is True

    scenario(body)


def test_session_persists_active_nick_on_welcome_and_rename():
    async def body():
        store, server = FakeStore(), FakeServer(taken={"camosur"})
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            await wait_for(lambda: store.nicks.get("efnet") == "camosur_")
            server.send(":camosur_!~u@h NICK :Guest123")
            await wait_for(lambda: store.nicks.get("efnet") == "Guest123")

    scenario(body)


def test_outbox_line_for_a_channel_it_is_not_in_is_dropped(caplog):
    async def body():
        store, server = FakeStore(), FakeServer()
        async with running(store, server):
            await server.until(lambda: server.welcomed)
            store.outbox.append({"sk": "t#1", "target": "#Den", "text": "anyone"})
            await wait_for(lambda: store.outbox == [])
            await asyncio.sleep(0.2)
            assert not any("anyone" in line for line in server.lines)
        assert store.events == []

    scenario(body)
    assert "dropped outbox line for unjoined channel=#Den network=efnet" in caplog.text
