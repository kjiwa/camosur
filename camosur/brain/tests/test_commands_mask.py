import pytest

from camosur.brain.tests.commands_support import (
    add_person,
    ask,
)


def test_mask_list_covers_everyone_or_one_person(store):
    add_person(store)
    ask(store, "mask add bob *!b2@h")
    assert ask(store, "mask list") == [
        "bob mask 1: *!~bob@198.51.100.7",
        "bob mask 2: *!b2@h",
        "erin mask (config, not editable): *!*erin@2001:db8:754:3c??:*",
    ]
    assert ask(store, "mask list BOB") == [
        "bob mask 1: *!~bob@198.51.100.7",
        "bob mask 2: *!b2@h",
    ]
    assert ask(store, "mask list nobody") == [
        'no person "nobody"; "person list" shows handles'
    ]


def test_mask_must_be_unique(store):
    add_person(store)
    assert ask(store, "person add carol *!~BOB@198.51.100.7") == [
        'mask "*!~BOB@198.51.100.7" is already used by bob'
    ]
    assert ask(store, "mask add erin a!b@c") == ["erin's masks are set in config"]
    assert ask(store, "person add carol *!*erin@2001:db8:754:3c??:*") == [
        'mask "*!*erin@2001:db8:754:3c??:*" is already used by erin'
    ]
    carol = "person add carol c!~c@203.0.113.9"
    assert ask(store, carol) == ["added carol with mask 1"]
    assert ask(store, "mask add carol *!~bob@198.51.100.7") == [
        'mask "*!~bob@198.51.100.7" is already used by bob'
    ]


def test_mask_matching_another_persons_seen_prefix_is_refused(store):
    add_person(store)
    store.put_seen("bob", "efnet", {"prefix": "bob!~roam@203.0.113.50", "seen_at": 1})
    store.put_seen(
        "erin", "efnet", {"prefix": "p!~k@2001:db8:754:3c00::1", "seen_at": 1}
    )
    assert ask(store, "person add carol *!~roam@203.0.113.*") == [
        'mask "*!~roam@203.0.113.*" matches where bob was last seen'
    ]
    assert ask(store, "person add carol *!~k@2001:db8:754:3c00::*") == [
        'mask "*!~k@2001:db8:754:3c00::*" matches where erin was last seen'
    ]
    assert ask(store, "mask add bob *!~roam@203.0.113.*") == ["added mask 2 for bob"]


def test_mask_add_and_rm_use_the_next_id(store):
    add_person(store)
    assert ask(store, "mask add bob *!b2@h") == ["added mask 2 for bob"]
    assert ask(store, "mask add bob *!b3@h") == ["added mask 3 for bob"]
    assert ask(store, "mask rm bob 2") == ["removed mask 2 for bob"]
    assert ask(store, "mask add bob *!b4@h") == ["added mask 4 for bob"]
    assert store.all_masks() == {"bob": ["*!~bob@198.51.100.7", "*!b3@h", "*!b4@h"]}


def test_mask_rm_errors(store):
    add_person(store)
    assert ask(store, "mask rm erin 1") == ["erin's masks are set in config"]
    assert ask(store, "mask rm bob x") == ['bad id "x"; ids are numbers']
    assert ask(store, "mask rm bob 7") == [
        'no mask 7 for bob; "person show bob" lists ids'
    ]
    assert ask(store, "mask rm bob 1") == [
        'bob has one mask; "person rm bob" deletes the person'
    ]
    assert store.all_masks() == {"bob": ["*!~bob@198.51.100.7"]}


@pytest.mark.parametrize("mask", ["*!*@*", "*!**@*", "?!?@*"])
def test_a_mask_that_matches_everyone_is_refused(store, mask):
    assert "matches everyone" in ask(store, f"person add zed {mask}")[0]


def test_masks_are_scoped_per_network(store):
    from dataclasses import replace

    from camosur.brain.config import NetworkConfig
    from camosur.brain.tests.commands_support import CONFIG

    multi = replace(
        CONFIG,
        networks={
            "efnet": NetworkConfig("efnet", ("camosur",), ("*!*op@efnet.test",)),
            "tilde": NetworkConfig("tilde", ("camosur",), ("*!*op@tilde.test",)),
        },
    )
    assert ask(store, "person add bob *!~bob@198.51.100.7 efnet", config=multi) == [
        "added bob with mask 1"
    ]
    assert ask(store, "mask add bob *!~bob@198.51.100.7 tilde", config=multi) == [
        "added mask 2 for bob"
    ]
    assert ask(store, "mask list bob", config=multi) == [
        "bob mask 1: [efnet] *!~bob@198.51.100.7",
        "bob mask 2: [tilde] *!~bob@198.51.100.7",
    ]
