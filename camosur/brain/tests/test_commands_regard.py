from camosur.brain.testing import add_person, ask

CHAN = "efnet##den"
OLD = "EV#2026-11-19T02:00:00.000Z#000001"
NEWER = "EV#2026-11-20T03:30:00.000Z#000002"


def _appraise(store, kind, event=OLD, handle="bob", channel=CHAN):
    store.put_appraisal(handle, event, kind, channel)


def test_regard_list_is_empty_without_evidence(store):
    add_person(store)
    assert ask(store, "regard list") == ["no regard recorded"]
    assert ask(store, "regard") == ["no regard recorded"]


def test_regard_list_has_a_line_per_person_with_evidence(store):
    add_person(store)
    add_person(store, "frank", "*!~fr@198.51.100.8")
    _appraise(store, "putdown")
    _appraise(store, "talk", NEWER, handle="frank")
    assert ask(store, "regard list") == [
        "bob: welcome -1.8, warmth -2.7, distant wry (1 appraisal)",
        "frank: welcome 1.0, warmth 0.1, ordinary (1 appraisal)",
    ]


def test_appraisals_are_oldest_first_whatever_the_insert_order(store):
    _appraise(store, "putdown", NEWER)
    _appraise(store, "stop")
    assert [a["kind"] for a in store.appraisals("bob")] == ["stop", "putdown"]


def test_regard_list_ignores_expired_appraisals(store):
    add_person(store)
    _appraise(store, "stop")
    store.db.put(
        "PERSON#bob",
        f"APPRAISAL#{OLD}",
        {"kind": "stop", "channel": CHAN, "expires": 1},
    )
    assert ask(store, "regard list") == ["no regard recorded"]


def test_regard_show_numbers_the_slights_and_counts_the_rest(store):
    add_person(store)
    _appraise(store, "talk", "EV#2026-11-18T02:00:00.000Z#000001")
    _appraise(store, "stop")
    _appraise(store, "putdown", NEWER, channel="efnet##lab")
    assert ask(store, "regard show bob") == [
        "bob: welcome -3.7, warmth -2.8, distant wry",
        "1: 11-18 18:00 #den stop",
        "2: 11-19 19:30 #lab putdown",
        "1 other appraisal",
    ]


def test_regard_show_without_evidence(store):
    add_person(store)
    assert ask(store, "regard show bob") == ["bob: no regard recorded"]
    assert ask(store, "regard show gracee") == [
        'no person "gracee"; "person list" shows handles'
    ]


def test_regard_rm_deletes_the_numbered_slight(store):
    add_person(store)
    _appraise(store, "stop")
    _appraise(store, "putdown", NEWER)
    assert ask(store, "regard rm bob 1") == ["removed slight 1 for bob"]
    assert [a["kind"] for a in store.appraisals("bob")] == ["putdown"]
    assert ask(store, "regard rm bob 2") == [
        'no slight 2 for bob; "regard show bob" lists them'
    ]
    assert ask(store, "regard rm bob x") == ['bad id "x"; ids are numbers']


def test_regard_clear_deletes_every_appraisal(store):
    add_person(store)
    _appraise(store, "stop")
    _appraise(store, "talk", NEWER)
    assert ask(store, "regard clear bob") == ["cleared regard for bob (2 appraisals)"]
    assert store.appraisals("bob") == []
    assert ask(store, "regard clear bob") == ["bob: no regard recorded"]


def test_regard_commands_are_owner_only(store):
    add_person(store)
    _appraise(store, "stop")
    assert ask(store, "regard list", sender="bob") == [
        'no command "regard"; "help" lists nouns'
    ]
    assert len(store.appraisals("bob")) == 1
