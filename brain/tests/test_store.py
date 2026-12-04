from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from brain import outbox
from brain.chat import chattiness
from brain.chat.schedule import Span, Week
from brain.chat.store import chat_store
from brain.game.store import game_store
from brain.store import LOCK_SECONDS, LockBusy
from shared.keys import chan_pk, channel_id, iso

ZONE = ZoneInfo("America/Los_Angeles")


def test_recent_events_since_and_limit(store, db, clock):
    pk = "CHAN#efnet##a"
    for i in range(5):
        db.put(pk, f"EV#{iso(clock.now + i)}#{i:06d}", {"text": str(i)})
    db.put(pk, "MEMBERS", {"members": {}})
    got = store.recent_events(pk, iso(clock.now + 1))
    assert [e["text"] for e in got] == ["1", "2", "3", "4"]
    assert [e["text"] for e in store.recent_events(pk, iso(clock.now), limit=2)] == [
        "3",
        "4",
    ]


def test_members(store, db):
    assert store.members("CHAN#efnet##a") == {}
    db.put("CHAN#efnet##a", "MEMBERS", {"members": {"b": "b!u@h"}})
    assert store.members("CHAN#efnet##a") == {"b": "b!u@h"}


def test_all_masks_groups_by_handle(store, db):
    for sk, handle, mask in [
        ("a#1", "a", "m1"),
        ("a#2", "a", "m2"),
        ("b#1", "b", "m3"),
    ]:
        db.put("MASK", sk, {"handle": handle, "mask": mask})
    assert store.all_masks() == {"a": ["m1", "m2"], "b": ["m3"]}


def test_person_items(store, db):
    pk = "PERSON#zed"
    for sk in (
        "DIRECTIVE#1",
        "DIRECTIVE#2",
        "FOLLOWUP#2026-11-20#a",
        "FOLLOWUP#2026-11-25#b",
    ):
        db.put(pk, sk, {"text": sk})
    db.put(pk, "NOTES", {"life": [{"text": "x"}]})
    assert [d["sk"] for d in store.directives("zed")] == ["DIRECTIVE#1", "DIRECTIVE#2"]
    due = store.followups("zed", "2026-11-20")
    assert [f["sk"] for f in due] == ["FOLLOWUP#2026-11-20#a"]
    assert store.notes("zed") == {"life": [{"text": "x"}], "style": []}
    assert store.notes("nobody") == {"life": [], "style": []}


def test_guest_notes_use_the_guest_pk(store, db):
    db.put("GUEST#~b@h", "NOTES", {"style": [{"text": "s"}]})
    assert store.notes("GUEST#~b@h")["style"] == [{"text": "s"}]


def test_seen_and_scoped_state_round_trip(store):
    assert store.seen("zed", "efnet") == {}
    store.put_seen("zed", "efnet", {"prefix": "a!b@c", "connected": True, "seen_at": 5})
    store.put_seen(
        "zed", "tilde", {"prefix": "a!b@d", "connected": False, "seen_at": 6}
    )
    assert store.seen("zed", "efnet")["prefix"] == "a!b@c"
    assert set(store.seens("zed")) == {"efnet", "tilde"}
    assert store.presence("efnet") == {}
    store.update_presence("efnet", {"here": True, "until": "2026-11-26T21:00:00"})
    assert store.presence("efnet") == {"here": True, "until": "2026-11-26T21:00:00"}
    assert store.presence("tilde") == {}


def test_lock_contention_raises_and_release_frees(store):
    store.acquire_lock("##a", "one")
    with pytest.raises(LockBusy):
        store.acquire_lock("##a", "two")
    store.acquire_lock("##b", "two")
    assert not store.release_lock("##a", "two")
    assert store.release_lock("##a", "one")
    store.acquire_lock("##a", "two")


def test_expired_lock_lets_a_second_holder_in(store, clock):
    store.acquire_lock("##a", "one")
    clock.now += LOCK_SECONDS + 1
    store.acquire_lock("##a", "two")
    assert not store.release_lock("##a", "one")


def test_reserve_adds_to_both_counters(store):
    assert store.reserve("2026-11-20", "2026-11", 0.25, 1.0, 20.0)
    assert store.spend("2026-11-20", "2026-11") == (0.25, 0.25)
    assert store.spend("2026-11-21", "2026-11") == (0.0, 0.25)


def test_only_one_of_two_reservations_fits(store):
    assert store.reserve("d", "m", 0.6, 1.0, 20.0)
    assert not store.reserve("d", "m", 0.6, 1.0, 20.0)
    assert store.spend("d", "m") == (0.6, 0.6)


def test_month_cap_blocks_without_touching_the_day(store):
    assert store.reserve("d1", "m", 0.9, 1.0, 1.0)
    assert not store.reserve("d2", "m", 0.2, 1.0, 1.0)
    assert store.spend("d2", "m") == (0.0, 0.9)


def test_reservation_above_cap_never_fits_a_fresh_counter(store):
    assert not store.reserve("d", "m", 2.0, 1.0, 20.0)
    assert store.spend("d", "m") == (0.0, 0.0)


def test_settle_adds_actual_minus_reserved(store):
    store.reserve("d", "m", 0.5, 1.0, 20.0)
    store.settle("d", "m", 0.5, 0.125)
    assert store.spend("d", "m") == (0.125, 0.125)
    store.reserve("d", "m", 0.25, 1.0, 20.0)
    store.settle("d", "m", 0.25, 0.0)
    assert store.spend("d", "m") == (0.125, 0.125)


def test_put_outbox_writes_items(store, db, clock):
    items = [
        {"sk": f"{iso(clock.now)}#a", "target": "#a", "text": "x", "kind": "say"},
        {"sk": f"{iso(clock.now)}#b", "target": "#a", "text": "y", "kind": "say"},
    ]
    store.put_outbox(items)
    got = db.between("OUTBOX")
    assert [i["text"] for i in got] == ["x", "y"]


def test_probable_link_writes_one_notice(store, db, clock):
    def notice(tag):
        return {
            "sk": f"{iso(clock.now)}#{tag}",
            "target": "op",
            "text": "t",
            "kind": "notice",
        }

    assert store.put_probable("grace", "grace@net", notice("a"))
    assert not store.put_probable("grace", "grace@net", notice("b"))
    outbox = db.between("OUTBOX")
    assert len(outbox) == 1
    link = db.get("PERSON#grace", "PROBABLE#grace@net")
    assert int(link["expires"]) == int(clock.now) + 7 * 86400


def test_channels_are_joined_only_keyed_by_folded_name(store, db):
    db.put(
        chan_pk("efnet", "#den{"),
        "META",
        {"network": "efnet", "name": "#Den[", "joined": True, "chattiness": 2},
    )
    db.put(
        chan_pk("efnet", "#quiet"),
        "META",
        {"network": "efnet", "name": "#quiet", "joined": False},
    )
    db.put(
        chan_pk("efnet", "#dflt"),
        "META",
        {"network": "efnet", "name": "#dflt", "joined": True},
    )

    assert store.channels(("efnet",)) == {
        "efnet##den{": {"network": "efnet", "name": "#Den[", "chattiness": 2},
        "efnet##dflt": {"network": "efnet", "name": "#dflt", "chattiness": 3},
    }


def test_channels_on_unconfigured_networks_are_not_live(store):
    store.put_channel("efnet", "#a", {"joined": True})
    store.put_channel("tilde", "#bots", {"joined": True})

    assert [i["name"] for i in store.joined_items(("efnet",))] == ["#a"]
    assert list(store.channels(("efnet",))) == [channel_id("efnet", "#a")]
    assert store.channel_pks(("efnet",)) == [chan_pk("efnet", "#a")]
    assert len(store.channel_pks(("efnet", "tilde"))) == 2
    assert len(store.channel_items()) == 2


def test_update_presence_and_runtime_and_pk_state(store):
    store.update_presence("efnet", {"here": True, "rested_until": "x"})
    store.update_presence("efnet", {"here": False}, remove=("rested_until", "absent"))
    assert store.presence("efnet") == {"here": False}
    store.update_runtime({"served": "EV#1", "claim_hash": "abc"})
    store.update_runtime({"owner_handle": "erin"}, remove=("claim_hash",))
    assert store.runtime() == {"served": "EV#1", "owner_handle": "erin"}
    store.update_pk_state("CHAN#efnet##a", {"answered": "EV#1"})
    assert store.pk_state("CHAN#efnet##a") == {"answered": "EV#1"}


def test_week_is_empty_without_an_item_and_round_trips_with_one(store):
    cs = chat_store(store)
    assert cs.week(ZONE) == Week()
    start = datetime(2026, 11, 20, 20, tzinfo=ZONE)
    week = (
        Week()
        .with_days((0,), (Span.parse("09:00-10:00"),))
        .with_extra(start, start + timedelta(hours=1))
    )

    cs.put_week(week, start)

    assert cs.week(ZONE) == week
    assert cs.week(ZONE, "efnet") == week
    assert not cs.has_network_week("efnet")

    net_week = Week().with_days((1,), (Span.parse("11:00-12:00"),))
    cs.put_week(net_week, start, network="efnet")
    assert cs.has_network_week("efnet")
    assert cs.week(ZONE, "efnet") == net_week
    assert cs.week(ZONE, "tilde") == week
    assert cs.delete_network_week("efnet") is True
    assert cs.week(ZONE, "efnet") == week


def test_put_week_prunes_the_one_offs_that_ended(store):
    cs = chat_store(store)
    start = datetime(2026, 11, 20, 20, tzinfo=ZONE)
    week = Week().with_extra(start, start + timedelta(hours=1))

    cs.put_week(week, start + timedelta(hours=1))

    assert cs.week(ZONE).extra == ()


def test_claim_signoff_succeeds_once_per_day(store):
    store.update_budget_state({"hard_until": "2026-11-22"})
    assert store.claim_signoff("2026-11-20") is True
    assert store.claim_signoff("2026-11-20") is False
    assert store.claim_signoff("2026-11-21") is True
    assert store.budget_state()["hard_until"] == "2026-11-22"


def test_mask_items_and_all_masks_share_the_rows(store, db):
    db.put("MASK", "a#1", {"handle": "a", "mask": "m1"})
    db.put("MASK", "a#2", {"handle": "a", "mask": "m2"})
    assert [i["sk"] for i in store.mask_items()] == ["a#1", "a#2"]
    assert store.all_masks() == {"a": ["m1", "m2"]}


def test_person_items_are_every_item_under_the_person(store, db):
    for sk in ("DIRECTIVE#1", "NOTES", "SEEN"):
        db.put("PERSON#zed", sk, {})
    db.put("PERSON#zedd", "SEEN", {})
    assert [i["sk"] for i in store.person_items("zed")] == [
        "DIRECTIVE#1",
        "NOTES",
        "SEEN",
    ]
    assert store.person_items("nobody") == []


def test_delete_items_removes_more_than_one_batch(store, db):
    keys = [{"pk": "PERSON#zed", "sk": f"DIRECTIVE#{i}"} for i in range(30)]
    for key in keys:
        db.put(key["pk"], key["sk"], {})
    db.put("PERSON#zed", "SEEN", {})
    store.delete_items(keys)
    assert [i["sk"] for i in store.person_items("zed")] == ["SEEN"]


def test_put_mask_refuses_an_existing_id(store, db):
    assert store.put_mask("a", 1, "*!*a@h") is True
    assert store.put_mask("a", 1, "other") is False
    assert db.get("MASK", "a#1") == {
        "pk": "MASK",
        "sk": "a#1",
        "handle": "a",
        "mask": "*!*a@h",
    }


def test_delete_mask_refuses_a_missing_id(store):
    store.put_mask("a", 1, "m")
    assert store.delete_mask("a", 1) is True
    assert store.delete_mask("a", 1) is False
    assert store.mask_items() == []


def test_put_and_delete_directive_are_conditional(store):
    assert store.put_directive("a", 1, "rib him") is True
    assert store.put_directive("a", 1, "again") is False
    assert [d["text"] for d in store.directives("a")] == ["rib him"]
    assert store.delete_directive("a", 1) is True
    assert store.delete_directive("a", 1) is False


def test_a_channel_without_chattiness_gets_the_default_level(store, db):
    db.put(
        chan_pk("efnet", "#d"),
        "META",
        {"network": "efnet", "name": "#d", "joined": True},
    )

    assert (
        store.channels(("efnet",))[channel_id("efnet", "#d")]["chattiness"]
        == chattiness.DEFAULT
    )


def test_channel_items_include_unjoined_and_put_channel_keeps_other_fields(store):
    store.put_channel("efnet", "#a", {"joined": True, "chattiness": 2})
    store.put_channel("efnet", "#b", {"joined": False})
    store.put_channel("efnet", "#a", {"chattiness": 4})
    items = {i["name"]: i for i in store.channel_items()}
    assert set(items) == {"#a", "#b"}
    assert items["#a"]["pk"] == "CHAN#efnet##a"
    assert items["#a"]["sk"] == "META"
    assert items["#a"]["joined"] is True
    assert items["#a"]["chattiness"] == 4
    assert items["#b"]["joined"] is False


def test_guest_notes_return_only_guest_notes(store, db):
    db.put("GUEST#~b@h", "NOTES", {"style": []})
    db.put("GUEST#~c@h", "NOTES", {"life": []})
    db.put("GUEST#~b@h", "OTHER", {})
    db.put("PERSON#zed", "NOTES", {"life": []})
    assert sorted(i["pk"] for i in store.guest_notes()) == ["GUEST#~b@h", "GUEST#~c@h"]


def test_put_notes_writes_the_person_notes(store):
    store.put_notes("zed", {"life": [{"text": "x"}], "style": []})
    assert store.notes("zed") == {"life": [{"text": "x"}], "style": []}


def test_campaign_create_refuses_a_second_campaign_on_a_channel(store):
    gs = game_store(store)
    store.put_channel("efnet", "#a", {"joined": True})
    store.put_channel("efnet", "#b", {"joined": True})
    assert (
        gs.create_campaign("west", "efnet##a", "game", "2026-11-20", 7, "Oakby") is True
    )
    assert (
        gs.create_campaign("other", "efnet##a", "game", "2026-11-20", 7, "Oakby")
        is False
    )
    assert gs.campaign("other") == {}
    assert gs.campaign("west") == {
        "channel": "efnet##a",
        "route": "game",
        "created": "2026-11-20",
        "seed": 7,
        "town": "Oakby",
    }
    channels = {i["name"]: i for i in store.channel_items()}
    assert channels["#a"]["campaign"] == "west"
    assert "campaign" not in channels["#b"]


def test_campaign_create_refuses_a_reused_name_and_a_missing_channel(store):
    gs = game_store(store)
    store.put_channel("efnet", "#a", {"joined": True})
    store.put_channel("efnet", "#b", {"joined": True})
    assert (
        gs.create_campaign("west", "efnet##a", "game", "2026-11-20", 7, "Oakby") is True
    )
    assert (
        gs.create_campaign("west", "efnet##b", "game", "2026-11-21", 7, "Oakby")
        is False
    )
    assert (
        gs.create_campaign("north", "efnet##missing", "game", "2026-11-21", 7, "Oakby")
        is False
    )
    assert gs.campaign("north") == {}


def test_campaign_close_marks_meta_and_frees_the_channel(store):
    gs = game_store(store)
    store.put_channel("efnet", "#a", {"joined": True})
    gs.create_campaign("west", "efnet##a", "game", "2026-11-20", 7, "Oakby")
    assert gs.close_campaign("west", "efnet##a", "2026-11-25") is True
    assert gs.campaign("west")["closed"] == "2026-11-25"
    assert "campaign" not in store.channel_items()[0]
    assert gs.close_campaign("west", "efnet##a", "2026-11-26") is False
    assert gs.campaign("west")["closed"] == "2026-11-25"
    assert (
        gs.create_campaign("west", "efnet##a", "game", "2026-11-27", 7, "Oakby")
        is False
    )
    assert (
        gs.create_campaign("east", "efnet##a", "game", "2026-11-27", 7, "Oakby") is True
    )


def test_put_stats_and_stats_since_a_day(store, db, clock):
    store.put_stats("zed", "2026-11-18", "CHAN#efnet##a", {"lines": 3})
    store.put_stats("zed", "2026-11-20", "CHAN#efnet##a", {"lines": 5})
    store.put_stats("zed", "2026-11-20", "CHAN#efnet##b", {"lines": 2})

    got = store.stats("zed", "2026-11-19")

    assert [(g["lines"]) for g in got] == [5, 2]
    assert [
        g["lines"] for g in store.stats("zed", "2026-11-19", pk="CHAN#efnet##a")
    ] == [5]
    item = db.get("PERSON#zed", "STATS#2026-11-20#CHAN#efnet##a")
    assert int(item["expires"]) == int(clock.now) + 90 * 86400


def test_put_followup_uses_a_sortable_due_key(store):
    store.put_followup(
        "zed", "2026-11-22", "abc", {"text": "ask", "channel": "efnet##a"}
    )

    (item,) = store.followups("zed", "2026-11-22")

    assert item["sk"] == "FOLLOWUP#2026-11-22#abc"
    assert store.followups("zed", "2026-11-21") == []


def test_put_notes_expires_only_when_asked(store, db):
    store.put_notes("GUEST#~b@h", {"life": [], "style": []}, 123)
    store.put_notes("zed", {"life": [], "style": []})

    assert db.get("GUEST#~b@h", "NOTES")["expires"] == 123
    assert "expires" not in db.get("PERSON#zed", "NOTES")


def test_put_drop_stores_the_lines_for_seven_days(store, db, clock):
    store.put_drop("abc", ["first", "second"])

    item = db.get("SELF", f"DROPPED#{iso(clock.now)}#abc")
    assert item["text"] == "first\nsecond"
    assert int(item["expires"]) == int(clock.now) + 7 * 86400


def test_queued_outbox_returns_the_lines_for_one_target(store, clock):
    line = outbox.Line("say", "hi")
    for target, moment in [("#Chan", 2.0), ("alice", 1.0), ("#chan", 1.0)]:
        store.put_outbox(outbox.items("efnet", target, [line], [moment], clock.now))

    assert [i["target"] for i in store.queued_outbox("efnet", "#chan")] == [
        "#chan",
        "#Chan",
    ]
    assert store.queued_outbox("efnet", "bob") == []


def test_campaign_at_finds_the_open_campaign_of_a_channel_pk(store):
    gs = game_store(store)
    store.put_channel("efnet", "#West", {"joined": True})
    store.put_channel("efnet", "#b", {"joined": True})
    gs.create_campaign("west", "efnet##West", "game", "2026-11-20", 7, "Oakby")
    assert gs.campaign_at("CHAN#efnet##west") == "west"
    assert gs.campaign_at("CHAN#efnet##b") is None
    assert gs.campaign_at("PRIV#efnet#ada") is None
    gs.close_campaign("west", "efnet##West", "2026-11-25")
    assert gs.campaign_at("CHAN#efnet##west") is None
