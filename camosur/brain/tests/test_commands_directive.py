from camosur.brain.tests.commands_support import (
    add_person,
    ask,
)


def test_directive_list_covers_everyone_or_one_person(store):
    add_person(store)
    assert ask(store, "directive list") == ["no directives"]
    assert ask(store, "directive list bob") == ["no directives"]
    ask(store, "directive add bob rib him")
    ask(store, "directive add erin be nice")
    assert ask(store, "directive list") == [
        "bob directive 1: rib him",
        "erin directive 1: be nice",
    ]
    assert ask(store, "directive list bob") == ["bob directive 1: rib him"]


def test_directive_add_and_rm(store):
    add_person(store)
    assert ask(store, "directive add bob rib him about benchmark posts") == [
        "added directive 1 for bob"
    ]
    assert ask(store, "directive add BOB then ask how the build went") == [
        "added directive 2 for bob"
    ]
    assert [d["text"] for d in store.directives("bob")] == [
        "rib him about benchmark posts",
        "then ask how the build went",
    ]
    assert ask(store, "directive rm bob 1") == ["removed directive 1 for bob"]
    assert ask(store, "directive add bob more") == ["added directive 3 for bob"]
    assert ask(store, "directive rm bob 1") == [
        'no directive 1 for bob; "person show bob" lists ids'
    ]
    assert ask(store, "directive rm bob x") == ['bad id "x"; ids are numbers']


def test_directive_text_refusals(store):
    add_person(store)
    assert ask(store, f"directive add bob {'a' * 301}") == [
        "directive text is over 300 characters"
    ]
    assert ask(store, f"directive add bob {'a' * 300}") == ["added directive 1 for bob"]
    assert ask(store, "directive add bob call him at 555-123-4567") == [
        "directive text looks like personal identifiers; not stored"
    ]
    assert len(store.directives("bob")) == 1


def test_directives_attach_to_the_owner_too(store):
    assert ask(store, "directive add erin be nice") == ["added directive 1 for erin"]
