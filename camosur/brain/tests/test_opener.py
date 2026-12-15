from camosur.brain import context, llm
from camosur.brain.app import App
from camosur.brain.chat import opener
from camosur.brain.tests.schedule_support import WEEK_ITEM
from camosur.brain.tests.state_support import put_state
from camosur.brain.tests.test_handler import (
    CONFIG,
    FRIDAY_8PM,
    PK,
    SESSION_STATE,
    FakeBedrock,
    Feed,
    StubRng,
    open_room,
    tick,
)
from camosur.shared.keys import iso

INTERESTS = ("hip hop", "FreeBSD and DOS", "Bluey", "BBS days")


def test_opener_history_respects_window_limit_and_ttl(store, clock):
    for i in range(12):
        clock.now = 1_800_000_000.0 + i * 60
        store.put_opener(
            PK,
            clock.now,
            f"opener {i}",
            seeds=("hip hop",),
            expires=int(clock.now) + opener.OPENER_WINDOW_SECONDS,
        )

    got = store.recent_openers(
        PK,
        iso(clock.now - opener.OPENER_WINDOW_SECONDS),
        opener.OPENER_HISTORY_LIMIT,
    )
    assert [entry["text"] for entry in got] == [f"opener {i}" for i in range(2, 12)]
    assert got[0]["seeds"] == ["hip hop"]

    clock.now += opener.OPENER_WINDOW_SECONDS + 1
    assert (
        store.recent_openers(
            PK,
            iso(clock.now - opener.OPENER_WINDOW_SECONDS),
            opener.OPENER_HISTORY_LIMIT,
        )
        == []
    )
    assert store.purge_expired() == 12


def test_least_recent_interests_rotates_and_matches_keywords():
    assert opener.least_recent_interests(INTERESTS, []) == (
        "hip hop",
        "FreeBSD and DOS",
    )

    history = [
        {"text": "first", "seeds": ["hip hop", "FreeBSD and DOS"]},
        {"text": "anyone been watching Bluey lately?"},
    ]
    assert opener.least_recent_interests(INTERESTS, history) == (
        "BBS days",
        "hip hop",
    )
    assert opener.least_recent_interests(("solo",), history) == ("solo",)
    assert opener.least_recent_interests((), history) == ()


def test_opener_tick_persists_history_and_feeds_next_session(
    db, store, clock, persona, monkeypatch
):
    clock.now = FRIDAY_8PM.timestamp()
    bedrock = FakeBedrock()
    monkeypatch.setattr(llm, "_model", llm.ConverseChatModel(bedrock))
    feed = Feed(db, clock)
    db.put(
        PK,
        "META",
        {"network": "efnet", "name": "#lobby", "joined": True, "chattiness": 3},
    )
    db.put("SELF", "SCHEDULE", {**WEEK_ITEM})
    app = App(CONFIG, persona, store, StubRng())
    put_state(store, SESSION_STATE)
    store.update_pk_state(PK, {"caught_up": SESSION_STATE["since"]})
    store.put_room_note(PK, "Regulars talk homelabs and retro games.", "2026-11-20")
    open_room(feed)

    bedrock.text = "been messing with an old 486 sound card all morning"
    tick(app)

    stored = store.recent_openers(PK, iso(0), 10)
    assert len(stored) == 1
    assert stored[0]["text"] == "been messing with an old 486 sound card all morning"
    assert len(stored[0]["seeds"]) == 2

    first_call = bedrock.calls[0]
    first_sys = first_call["system"][0]["text"]
    first_user = first_call["messages"][0]["content"][0]["text"]
    assert "Interests:" not in first_sys
    assert "Regulars talk homelabs" not in first_sys
    assert "Regulars talk homelabs and retro games." in first_user
    assert "Optional interest seeds" in first_user

    new_session = "2026-11-20T19:45:00"
    store.update_presence("efnet", {"since": new_session})
    store.update_pk_state(PK, {"caught_up": new_session})
    bedrock.text = context.outbox.SILENCE
    tick(app)

    second_user = bedrock.calls[1]["messages"][0]["content"][0]["text"]
    assert "<recent_openers>" in second_user
    assert "been messing with an old 486 sound card all morning" in second_user
    assert len(store.recent_openers(PK, iso(0), 10)) == 1
