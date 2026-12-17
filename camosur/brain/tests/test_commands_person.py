import pytest

from camosur.brain.commands.records import place as _place
from camosur.brain.testing import add_person, ask, seen_at


def test_person_add_show_and_list(store):
    add_person(store)
    store.put_seen(
        "bob",
        "efnet",
        {
            "prefix": "bob!~bob@198.51.100.7",
            "seen_at": seen_at(18, 20, 15),
            "channel": "efnet##den",
        },
    )
    assert ask(store, "person list") == [
        "bob: seen 11-18 20:15 in #den",
        "erin (owner): never seen",
    ]
    shown = ["bob: 1 mask, 0 directives, 0 notes, 0 moments, 0 follow-ups"]
    assert ask(store, "person show bob") == [*shown, "mask 1: *!~bob@198.51.100.7"]
    assert ask(store, "person show BOB") == [*shown, "mask 1: *!~bob@198.51.100.7"]


def test_person_list_names_the_place_and_the_nick_when_it_differs(store):
    add_person(store, "frank", "*!~fr@198.51.100.8")
    store.put_seen(
        "frank",
        "efnet",
        {
            "prefix": "FRank!~fr@198.51.100.8",
            "seen_at": seen_at(21, 8, 26),
            "channel": "CHAN#efnet##lobby",
        },
    )
    store.put_seen(
        "erin",
        "efnet",
        {
            "prefix": "daVE|!~k@x",
            "seen_at": seen_at(20, 23, 44),
            "channel": "PRIV#efnet#dave|",
        },
    )
    assert ask(store, "person list") == [
        "erin (owner): seen 11-20 23:44 in private as daVE|",
        "frank: seen 11-21 08:26 in #lobby",
    ]


def test_a_nick_resolves_to_its_handle(store):
    add_person(store)
    store.put_seen("bob", "efnet", {"prefix": "RoBBy|!~bob@198.51.100.7", "seen_at": 1})
    store.put_seen("erin", "efnet", {"prefix": "Da[VE]!~k@x", "seen_at": 1})
    by_handle = ask(store, "person show bob")
    assert ask(store, "person show robby|") == by_handle
    assert ask(store, "person show ROBBY|") == by_handle
    assert ask(store, "person show da{vE}")[0].startswith("erin (owner): ")
    assert ask(store, "directive add robby| rib him") == ["added directive 1 for bob"]
    assert ask(store, "mask add ROBBY| *!b2@h") == ["added mask 2 for bob"]
    assert ask(store, "person show daVE|x") == [
        'no person "daVE|x"; "person list" shows handles'
    ]
    assert ask(store, "person show nobody|") == [
        'no person "nobody|"; "person list" shows handles'
    ]


def test_person_show_header_counts_an_empty_person(store):
    add_person(store)
    assert ask(store, "person show bob")[0] == (
        "bob: 1 mask, 0 directives, 0 notes, 0 moments, 0 follow-ups"
    )


def test_person_show_lists_everything(store):
    add_person(store)
    ask(store, "mask add bob *!bobby@example.net")
    ask(store, "directive add bob rib him about benchmarks")
    store.put_notes(
        "bob",
        {
            "life": [{"text": "three children", "channel": "efnet##den"}],
            "style": [{"text": "long solo runs"}],
        },
    )
    store.db.put(
        "PERSON#bob", "FOLLOWUP#2026-11-22#1", {"text": "ask about the garden"}
    )
    assert ask(store, "person show bob") == [
        "bob: 2 masks, 1 directive, 2 notes, 0 moments, 1 follow-up",
        "mask 1: *!~bob@198.51.100.7",
        "mask 2: *!bobby@example.net",
        "directive 1: rib him about benchmarks",
        "style: long solo runs",
        "life: three children (#den)",
        "follow-up due 2026-11-22: ask about the garden",
    ]


def test_person_show_owner_marks_tfvars_masks(store):
    assert ask(store, "person show erin") == [
        "erin (owner): 1 mask, 0 directives, 0 notes, 0 moments, 0 follow-ups",
        "mask (config, not editable): *!*erin@2001:db8:754:3c??:*",
    ]


def test_unknown_person_errors(store):
    expected = ['no person "gracee"; "person list" shows handles']
    for text in (
        "person show gracee",
        "person rm gracee",
        "person forget gracee",
        "mask add gracee a!b@c",
        "mask rm gracee 1",
        "directive add gracee hi",
        "directive rm gracee 1",
    ):
        assert ask(store, text) == expected


def test_person_add_validates_handle_and_mask(store):
    assert ask(store, "person add Bad.Handle a!b@c") == [
        'bad handle "bad.handle"; use a-z, 0-9, _ and -, up to 32 characters'
    ]
    assert ask(store, "person add bob nomask") == [
        'bad mask "nomask"; use nick!user@host with * and ? wildcards'
    ]
    add_person(store)
    assert ask(store, "person add bob x!y@z") == [
        'person "bob" exists; "person show bob" shows it'
    ]
    assert ask(store, "person add erin x!y@z") == [
        'person "erin" exists; "person show erin" shows it'
    ]


def test_person_rm_deletes_everything_but_the_owner(store):
    add_person(store)
    add_person(store, "carol", "*!~c@203.0.113.9")
    ask(store, "directive add bob rib him")
    store.put_notes("bob", {"life": [{"text": "x"}], "style": []})
    store.put_seen("bob", "efnet", {"prefix": "bob!~bob@198.51.100.7", "seen_at": 1})
    store.db.put("PERSON#bob", "PROBABLE#x@y", {})
    assert ask(store, "person rm bob") == [
        "removed bob and everything stored about them"
    ]
    assert store.person_items("bob") == []
    assert store.all_masks() == {"carol": ["*!~c@203.0.113.9"]}
    assert ask(store, "person rm erin") == [
        'erin is the owner; "person forget erin" clears notes, follow-ups, stats, regard, characters and the lines they said'
    ]


def test_person_forget_keeps_masks_and_directives(store):
    add_person(store)
    ask(store, "directive add bob rib him")
    store.put_notes("bob", {"life": [{"text": "x"}], "style": []})
    store.put_seen("bob", "efnet", {"prefix": "bob!~bob@198.51.100.7", "seen_at": 1})
    store.db.put("PERSON#bob", "FOLLOWUP#2026-11-22#1", {"text": "f"})
    store.put_stats("bob", "2026-11-20", "CHAN#efnet##a", {"lines": 3})
    assert ask(store, "person forget bob") == [
        "cleared notes, follow-ups, stats, regard and characters for bob"
    ]
    assert sorted(i["sk"] for i in store.person_items("bob")) == [
        "DIRECTIVE#1",
        "SEEN#efnet",
    ]
    assert store.all_masks() == {"bob": ["*!~bob@198.51.100.7"]}
    assert ask(store, "person forget erin") == [
        "cleared notes, follow-ups, stats, regard and characters for erin"
    ]


def test_person_add_adopts_matching_guest_notes(store):
    store.db.put(
        "GUEST#~bob@198.51.100.7",
        "NOTES",
        {
            "life": [{"text": "three children", "channel": "efnet##a"}],
            "style": [{"text": "terse"}],
        },
    )
    store.db.put(
        "GUEST#~bobby@198.51.100.7",
        "NOTES",
        {"life": [{"text": "from another host"}], "style": []},
    )
    store.db.put("GUEST#~other@203.0.113.1", "NOTES", {"life": [], "style": []})
    assert ask(store, "person add bob bob!*@198.51.100.7") == [
        "added bob with mask 1",
        "adopted notes from 2 guests",
    ]
    assert store.notes("bob") == {
        "life": [
            {"text": "three children", "channel": "efnet##a"},
            {"text": "from another host"},
        ],
        "style": [{"text": "terse"}],
        "moments": [],
    }
    assert [i["pk"] for i in store.guest_notes()] == ["GUEST#~other@203.0.113.1"]


@pytest.mark.parametrize(
    ("pk", "place"),
    [
        ("CHAN#efnet##lobby", "#lobby"),
        ("CHAN#efnet#&local", "&local"),
        ("PRIV#efnet#dave|", "private"),
    ],
)
def test_place_names_a_channel_or_private(pk, place):
    assert _place(pk) == place


def test_a_nick_shared_by_two_people_is_ambiguous(store):
    for handle, user in (("bob", "bob"), ("carol", "carol")):
        add_person(store, handle, f"*!~{user}@198.51.100.9")
        store.put_seen(
            handle,
            "efnet",
            {"prefix": f"Robby|!~{user}@x", "seen_at": 1, "channel": "CHAN#efnet##c"},
        )
    reply = ask(store, "person forget robby|")
    assert reply == [
        '"robby|" matches bob, carol; use a handle, "person list" shows them'
    ]


def _said(store, pk, seq, source, text, **fields):
    store.db.put(
        pk,
        f"EV#2026-11-20T10:00:00.000Z#{seq:06d}",
        {"kind": "say", "source": source, "text": text, **fields},
    )


def _texts(store):
    rows = store.db.conn.execute(
        "SELECT json_extract(body, '$.text') FROM items WHERE sk >= 'EV#' AND sk < 'EV$'"
    ).fetchall()
    return {row[0] for row in rows}


def _bob_has_talked(store):
    add_person(store)
    bob = "bob!~bob@198.51.100.7"
    _said(store, "CHAN#efnet##den", 1, bob, "in the den")
    _said(store, "CHAN#efnet##den", 2, bob, "waves", kind="act")
    _said(store, "PRIV#efnet#bob", 3, bob, "in private")
    _said(store, "CHAN#efnet##den", 4, "grace!g@203.0.113.9", "bob said in the den")
    _said(store, "CHAN#othernet##den", 5, bob, "same mask elsewhere")
    store.put_channel_seen("CHAN#efnet##den", "bob", {"nick": "bob", "text": "waves"})
    store.put_channel_seen("CHAN#efnet##den", "grace", {"nick": "grace", "text": "hi"})


@pytest.mark.parametrize("verb", ["forget", "rm"])
def test_forgetting_a_person_deletes_the_lines_they_said(store, verb):
    _bob_has_talked(store)

    assert "deleted 3 lines they said" in ask(store, f"person {verb} bob")
    assert _texts(store) == {"bob said in the den", "same mask elsewhere"}


@pytest.mark.parametrize("verb", ["forget", "rm"])
def test_forgetting_a_person_deletes_what_seen_quotes_of_them(store, verb):
    _bob_has_talked(store)

    ask(store, f"person {verb} bob")

    assert store.channel_seen("CHAN#efnet##den", "bob") == {}
    assert store.channel_seen("CHAN#efnet##den", "grace")["text"] == "hi"


def test_forgetting_again_reports_no_lines(store):
    _bob_has_talked(store)
    ask(store, "person forget bob")

    assert ask(store, "person forget bob") == [
        "cleared notes, follow-ups, stats, regard and characters for bob"
    ]


def test_forgetting_the_owner_deletes_their_lines(store):
    _said(store, "CHAN#efnet##den", 1, "erin!erin@2001:db8:754:3c01::1", "mine")
    _said(store, "CHAN#efnet##den", 2, "mallory!m@203.0.113.4", "not mine")

    assert "deleted 1 line they said" in ask(store, "person forget erin")
    assert _texts(store) == {"not mine"}


def test_forgetting_the_owner_finds_their_lines_by_account(store):
    store.update_auth("efnet", {"owner_accounts": ["erin_acct"]})
    away = "erin!erin@198.51.100.99"
    _said(store, "CHAN#efnet##den", 1, away, "logged in", account="erin_acct")
    _said(store, "CHAN#efnet##den", 2, away, "logged out")

    assert "deleted 1 line they said" in ask(store, "person forget erin")
    assert _texts(store) == {"logged out"}


def test_forgetting_a_person_keeps_the_lines_of_someone_a_broader_mask_matches(store):
    add_person(store, "carol", "*!~carol@198.51.100.7")
    add_person(store, "dan", "*!*@198.51.100.*")
    _said(store, "CHAN#efnet##den", 1, "carol!~carol@198.51.100.7", "carol's")
    _said(store, "CHAN#efnet##den", 2, "dan!~dan@198.51.100.8", "dan's")

    assert "deleted 1 line they said" in ask(store, "person forget dan")
    assert _texts(store) == {"carol's"}


def test_forgetting_a_person_keeps_the_record_of_whoever_has_their_old_nick_now(store):
    _bob_has_talked(store)
    taken = {"nick": "bob", "kind": "say", "text": "a different bob"}
    store.put_channel_seen("CHAN#efnet##den", "bob", taken)

    ask(store, "person forget bob")

    assert store.channel_seen("CHAN#efnet##den", "bob") == taken


def test_forgetting_a_person_deletes_a_quit_message_seen_quotes(store):
    _bob_has_talked(store)
    _said(
        store, "CHAN#efnet##den", 9, "bob!~bob@198.51.100.7", "off to bed", kind="QUIT"
    )
    store.put_channel_seen(
        "CHAN#efnet##den", "bob", {"nick": "bob", "kind": "quit", "text": "off to bed"}
    )

    ask(store, "person forget bob")

    assert store.channel_seen("CHAN#efnet##den", "bob") == {}


def _moment(text, channel="efnet##room"):
    return {
        "text": text,
        "first": "2026-11-02",
        "last": "2026-11-19",
        "channel": channel,
    }


def test_person_show_lists_moments_between_notes_and_follow_ups(store):
    add_person(store)
    store.put_notes(
        "bob",
        {
            "life": [{"text": "bakes"}],
            "style": [],
            "moments": [_moment("called every tea soup")],
        },
    )
    store.db.put(
        "PERSON#bob", "FOLLOWUP#2026-11-22#1", {"text": "ask about the garden"}
    )
    assert ask(store, "person show bob") == [
        "bob: 1 mask, 0 directives, 1 note, 1 moment, 1 follow-up",
        "mask 1: *!~bob@198.51.100.7",
        "life: bakes",
        "moment: called every tea soup (#room, 11-02..11-19)",
        "follow-up due 2026-11-22: ask about the garden",
    ]


def test_person_add_keeps_stored_moments_and_adopts_a_guests(store):
    mine = _moment("called every tea soup")
    theirs = _moment("counted pigeons as a bit", "efnet##other")
    store.put_notes("bob", {"life": [], "style": [], "moments": [mine]})
    store.db.put("GUEST#~bob@198.51.100.7", "NOTES", {"moments": [theirs]})
    ask(store, "person add bob bob!*@198.51.100.7")
    assert store.notes("bob")["moments"] == [mine, theirs]


@pytest.mark.parametrize("verb", ["forget", "rm"])
def test_forgetting_a_person_deletes_their_moments(store, verb):
    add_person(store)
    store.put_notes("bob", {"life": [], "style": [], "moments": [_moment("a bit")]})
    ask(store, f"person {verb} bob")
    assert store.notes("bob")["moments"] == []


def test_person_forget_deletes_appraisals(store):
    add_person(store)
    store.put_appraisal("bob", "EV#2026-11-20T00:00:00.000Z#000001", "stop", "CHAN#a")

    ask(store, "person forget bob")

    assert store.appraisals("bob") == []


def test_person_show_ends_with_the_regard_line_when_there_is_evidence(store):
    add_person(store)
    assert not any(line.startswith("regard:") for line in ask(store, "person show bob"))
    store.put_appraisal("bob", "EV#2026-11-20T02:00:00.000Z#000001", "stop", "CHAN#a")
    assert ask(store, "person show bob")[-1] == (
        "regard: welcome -2.8, warmth 0.0, distant"
    )
