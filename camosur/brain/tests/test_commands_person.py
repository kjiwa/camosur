import pytest

from camosur.brain.commands.person import _place
from camosur.brain.testing import add_person, ask, seen_at
from camosur.brain.tests.west_marches_support import away, open_campaign
from camosur.brain.west_marches import campaigns, expedition
from camosur.brain.west_marches.characters import build
from camosur.brain.west_marches.commands import TEXT
from camosur.brain.west_marches.srd import SRD_DIR, Srd
from camosur.brain.west_marches.store import campaign_store

SRD = Srd.load(SRD_DIR)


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
    shown = ["bob: 1 mask, 0 directives, 0 notes, 0 follow-ups"]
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
        "bob: 1 mask, 0 directives, 0 notes, 0 follow-ups"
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
        "bob: 2 masks, 1 directive, 2 notes, 1 follow-up",
        "mask 1: *!~bob@198.51.100.7",
        "mask 2: *!bobby@example.net",
        "directive 1: rib him about benchmarks",
        "style: long solo runs",
        "life: three children (#den)",
        "follow-up due 2026-11-22: ask about the garden",
    ]


def test_person_show_owner_marks_tfvars_masks(store):
    assert ask(store, "person show erin") == [
        "erin (owner): 1 mask, 0 directives, 0 notes, 0 follow-ups",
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
        'erin is the owner; "person forget erin" clears notes, follow-ups, stats and characters'
    ]


def test_person_forget_keeps_masks_and_directives(store):
    add_person(store)
    ask(store, "directive add bob rib him")
    store.put_notes("bob", {"life": [{"text": "x"}], "style": []})
    store.put_seen("bob", "efnet", {"prefix": "bob!~bob@198.51.100.7", "seen_at": 1})
    store.db.put("PERSON#bob", "FOLLOWUP#2026-11-22#1", {"text": "f"})
    store.put_stats("bob", "2026-11-20", "CHAN#efnet##a", {"lines": 3})
    assert ask(store, "person forget bob") == [
        "cleared notes, follow-ups, stats and characters for bob"
    ]
    assert sorted(i["sk"] for i in store.person_items("bob")) == [
        "DIRECTIVE#1",
        "SEEN#efnet",
    ]
    assert store.all_masks() == {"bob": ["*!~bob@198.51.100.7"]}
    assert ask(store, "person forget erin") == [
        "cleared notes, follow-ups, stats and characters for erin"
    ]


def _pc_world(store):
    gs = campaign_store(store)
    item = build(SRD, "Ada", "Human", "Fighter").item()
    store.put_channel("efnet", "#west", {"joined": True})
    gs.create_campaign("open", "efnet##west", "2026-11-20", 1, "Oakby")
    for campaign in ("open", "shut"):
        for handle in ("bob", "carol"):
            gs.create_pc(campaign, handle, item)
    exp = expedition.propose("", "bob", "x", [], policy=TEXT)
    exp = expedition.join(exp, "carol", [])
    return campaigns.create_expedition(gs, "open", exp)


def test_person_rm_removes_characters_pointers_and_expedition_seats(store):
    gs = campaign_store(store)
    add_person(store)
    exp = _pc_world(store)
    ask(store, "person rm bob")
    assert gs.pc_campaigns("bob") == []
    assert gs.pc("open", "bob") == {} and gs.pc("shut", "bob") == {}
    assert gs.pc("open", "carol") != {} and gs.pc("shut", "carol") != {}
    assert gs.expedition("open", exp.id).party == ("carol",)


def test_person_forget_clears_characters_and_keeps_masks(store):
    gs = campaign_store(store)
    add_person(store)
    _pc_world(store)
    ask(store, "person forget bob")
    assert gs.pc_campaigns("bob") == []
    assert gs.pc("open", "carol") != {}
    assert store.all_masks() == {"bob": ["*!~bob@198.51.100.7"]}


def test_person_rm_is_one_transaction(store, monkeypatch):
    gs = campaign_store(store)
    add_person(store)
    _pc_world(store)
    real = store.delete_items

    def fails(keys):
        real(keys[:1])
        raise RuntimeError("boom")

    monkeypatch.setattr(store, "delete_items", fails)
    with pytest.raises(RuntimeError):
        ask(store, "person rm bob")
    assert gs.pc_campaigns("bob") == ["open", "shut"]
    assert store.all_masks()["bob"]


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


def test_person_forget_reports_the_characters_and_expeditions_it_removed(store):
    add_person(store, "ada", "*!~ada@198.51.100.9")
    open_campaign(store)
    away(store, 1.0, party=("ada",))
    assert ask(store, "person forget ada") == [
        "cleared notes, follow-ups, stats and characters for ada",
        "ended expedition 0001 in west: nobody else was in it",
        "deleted character ada in west",
    ]
    assert ask(store, "person forget ada") == [
        "cleared notes, follow-ups, stats and characters for ada"
    ]


def test_person_rm_reports_what_it_removed_and_names_no_one_else(store):
    add_person(store)
    _pc_world(store)
    assert ask(store, "person rm bob") == [
        "removed bob and everything stored about them",
        "deleted character Ada in open",
        "deleted character Ada in shut",
    ]


def test_forgetting_one_of_two_ends_nothing_and_names_only_the_character(store):
    add_person(store, "ada", "*!~ada@198.51.100.9")
    open_campaign(store)
    away(store, 1.0)
    assert ask(store, "person forget ada") == [
        "cleared notes, follow-ups, stats and characters for ada",
        "deleted character ada in west",
    ]
