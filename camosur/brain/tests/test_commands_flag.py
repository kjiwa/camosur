from datetime import datetime
from zoneinfo import ZoneInfo

from camosur.brain.tests.commands_support import ask
from camosur.shared.keys import chan_pk, event_sk

LA = ZoneInfo("America/Los_Angeles")


def at(hour, minute=0, day=24):
    return datetime(2026, 11, day, hour, minute, tzinfo=LA)


def seed_channel(store, name="#tavern"):
    store.put_channel("efnet", name, {"joined": True})
    return chan_pk("efnet", name)


def add_event(store, pk, moment, source, text, seq=1, self_line=False):
    item = {"kind": "say", "source": source, "text": text}
    if self_line:
        item["self"] = True
    sk = event_sk(moment.timestamp(), seq)
    store.db.put(pk, sk, item)
    return sk


def test_flag_bookmarks_newest_line_and_lists_and_removes(store):
    pk = seed_channel(store)
    add_event(store, pk, at(19, 3), "alice!a@h", "hello", seq=1)
    sk2 = add_event(store, pk, at(19, 5), "camosur", "hi there", seq=2, self_line=True)

    assert ask(store, "flag", at(19, 6)) == ["no flags saved"]
    assert ask(store, "flag #tavern too terse", at(19, 6)) == [
        "flagged #tavern at 19:05 as 1: too terse"
    ]
    assert ask(store, "flag list", at(19, 6)) == [
        "1: #tavern 2026-11-24 19:05 [owner] -- too terse"
    ]
    saved = store.flag(1)
    assert saved["anchor_sk"] == sk2
    assert len(saved["events"]) == 2

    assert ask(store, "flag rm 1", at(19, 7)) == ["removed flag 1"]
    assert ask(store, "flag", at(19, 7)) == ["no flags saved"]
    assert ask(store, "flag rm 1", at(19, 7)) == ['no flag 1; "flag list" shows them']


def test_flag_with_clock_picks_latest_line_at_or_before_hhmm(store):
    pk = seed_channel(store)
    sk1 = add_event(store, pk, at(19, 2), "alice!a@h", "first", seq=1)
    add_event(store, pk, at(19, 8), "alice!a@h", "later", seq=2)

    assert ask(store, "flag #tavern 19:05 missed chance", at(19, 10)) == [
        "flagged #tavern at 19:02 as 1: missed chance"
    ]
    saved = store.flag(1)
    assert saved["anchor_sk"] == sk1
    assert [e["text"] for e in saved["events"]] == ["first"]


def test_flag_usage_and_single_word_note(store):
    pk = seed_channel(store)
    add_event(store, pk, at(19, 2), "alice!a@h", "hello", seq=1)

    assert any(
        "flag <#chan> [HH:MM] <note...>" in line for line in ask(store, "help flag")
    )
    assert ask(store, "flag #tavern 19:05", at(19, 10)) == [
        "usage: flag <#chan> [HH:MM] <note...>"
    ]
    assert ask(store, "flag #tavern oops", at(19, 10)) == [
        "flagged #tavern at 19:02 as 1: oops"
    ]
