from camosur.shared.keys import EVENT_TTL_SECONDS, iso

PK = "CHAN#efnet##lobby"


def test_a_turn_is_stored_under_its_time_with_the_event_ttl(store, db, clock):
    fields = {"kind": "channel", "action": "answer", "said": 2}

    store.put_turn(PK, clock.now, fields)

    (item,) = db.between(PK, "TURN#", "TURN#~")
    assert item["sk"] == f"TURN#{iso(clock.now)}"
    assert item["expires"] == int(clock.now) + EVENT_TTL_SECONDS
    assert (item["kind"], item["action"], item["said"]) == ("channel", "answer", 2)


def test_a_turn_is_not_a_recent_event(store, clock):
    store.put_turn(PK, clock.now, {"kind": "channel", "action": "pass"})

    assert store.recent_events(PK, iso(clock.now - 60)) == []
