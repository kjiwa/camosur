# ruff: noqa: F401, F811
import dataclasses
import random

import pytest

from camosur.brain import context, guard
from camosur.brain import outbox as outbox_mod
from camosur.brain.config import Slap as SlapConfig
from camosur.brain.slap import SLAP
from camosur.brain.slap.activity import MAX_QUEUED_SLAPS
from camosur.brain.slap.parse import clean_action as _clean_action
from camosur.brain.slap.parse import clean_reply as _clean_reply
from camosur.brain.slap.parse import parse_slap
from camosur.brain.testing import ALICE, BOB, PK, deliver, outbox
from camosur.brain.tests.test_handler import (
    SESSION_STATE,
    app,
    bedrock,
    clock,
    feed,
    here,
)
from camosur.brain.turn.session import BACKLOG_EVENTS, BACKLOG_SECONDS, open_session
from camosur.shared.events import ACT, SAY
from camosur.shared.keys import priv_pk


@pytest.fixture(autouse=True)
def reset_slap():
    SLAP.reset()
    yield
    SLAP.reset()


@pytest.fixture
def members(db):
    def _set(mapping):
        db.put(PK, "MEMBERS", {"members": mapping})

    return _set


def test_parse_slap_variants():
    assert parse_slap("!slap") == ("", "")
    assert parse_slap("  !SLAP   alice ") == ("alice", "")
    assert parse_slap("!slap alice:") == ("alice", "")
    assert parse_slap("!slap alice,") == ("alice", "")
    assert parse_slap("!slap alice with trout") == ("alice", "trout")
    assert parse_slap("!slap alice with a floppy disk") == ("alice", "a floppy disk")
    assert parse_slap("!slap alice extra words") == ("alice", "")
    long_prop = "x" * 200
    assert len(parse_slap(f"!slap alice with \x07{long_prop}")[1]) == 120
    long_nick = "n" * 60
    assert parse_slap(f"!slap \x07{long_nick}")[0] == "n" * 32


def test_clean_action_normalizes_prefixes():
    assert _clean_action("/me slaps Alice", ("camosur",)) == "slaps Alice"
    assert _clean_action("* camosur slaps Alice", ("camosur",)) == "slaps Alice"
    assert _clean_action("camosur slaps Alice", ("camosur",)) == "slaps Alice"
    assert _clean_action("*slaps Alice*", ("camosur",)) == "slaps Alice"
    assert _clean_action("\nslaps Alice\nsecond line", ("camosur",)) == "slaps Alice"
    assert _clean_action("Tickles daVE| with a feather", ("camosur",)) == (
        "tickles daVE| with a feather"
    )
    assert _clean_action("/me Pats Bob on the back", ("camosur",)) == (
        "pats Bob on the back"
    )
    assert _clean_action("BOOPS Bob", ("camosur",)) == "BOOPS Bob"


def test_clean_reply_never_says_a_command():
    assert _clean_reply("!weather Oslo", ("camosur",), allow_action=False) is None
    assert _clean_reply("camosur: !seen bob", ("camosur",), allow_action=False) is None


def test_clean_reply_handles_say_quotes_prefixes_and_actions():
    assert _clean_reply("Nice try, Alice.", ("camosur",), allow_action=False) == (
        SAY,
        "Nice try, Alice.",
    )
    assert _clean_reply('"Nice try, Alice."', ("camosur",), allow_action=False) == (
        SAY,
        "Nice try, Alice.",
    )
    assert _clean_reply(
        "12:34 <camosur> Nice try, Alice.", ("camosur",), allow_action=False
    ) == (SAY, "Nice try, Alice.")
    assert _clean_reply(
        "camosur: Nice try, Alice.", ("camosur",), allow_action=False
    ) == (SAY, "Nice try, Alice.")
    assert _clean_reply(
        "camosur, Nice try, Alice.", ("camosur",), allow_action=False
    ) == (SAY, "Nice try, Alice.")
    assert _clean_reply(
        "/me Ducks out of the way", ("camosur",), allow_action=True
    ) == (ACT, "ducks out of the way")
    assert _clean_reply(
        "* camosur ducks out of the way", ("camosur",), allow_action=True
    ) == (ACT, "ducks out of the way")
    assert (
        _clean_reply("/me ducks out of the way", ("camosur",), allow_action=False)
        is None
    )


def test_claim_only_channel_slap_lines(app, here, feed):
    dm_pk = priv_pk("efnet", "alice")
    chan_session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    dm_session = open_session(app, dm_pk, BACKLOG_SECONDS, BACKLOG_EVENTS)
    from camosur.brain.identity import Identity
    from camosur.brain.turn.session import Heard

    who = Identity("alice", "certain")
    slap_line = Heard(feed.line(PK, ALICE, "!SLAP bob"), who)
    other_line = Heard(feed.line(PK, ALICE, "hello world"), who)

    assert SLAP.claim(chan_session, [slap_line, other_line]) == [slap_line]
    assert SLAP.claim(dm_session, [slap_line]) == []


def test_bot_self_slap_calls_llm_and_guard_for_say_and_act(
    app, here, feed, bedrock, db, members
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.15, cooldown_seconds=0)
    )
    bedrock.guard_text = "KEEP"

    bedrock.text = "Nice try, Alice, I'm not hitting myself."
    deliver(app, feed.line(PK, ALICE, "!slap camosur"))

    bedrock.text = "/me Sidesteps neatly."
    deliver(app, feed.line(PK, ALICE, "!slap camosur with a trout", ago=-1))

    assert len(bedrock.calls) == 2
    assert len(bedrock.guard_calls) == 2
    assert "using a trout" in bedrock.calls[1]["messages"][0]["content"][0]["text"]
    assert (
        "Nice try, alice, I'm not hitting myself."
        in bedrock.calls[1]["messages"][0]["content"][0]["text"]
    )
    items = outbox(db)
    assert {(i["kind"], i["text"]) for i in items} == {
        (SAY, "Nice try, alice, I'm not hitting myself."),
        (ACT, "sidesteps neatly."),
    }


def test_bare_slap_and_help_reply_via_notice_without_llm(
    app, here, feed, bedrock, db, members
):
    members({"bob": "Bob!~b@h"})
    deliver(app, feed.line(PK, ALICE, "!slap"))
    deliver(app, feed.line(PK, ALICE, "!slap help", ago=-1))

    assert bedrock.calls == []
    assert bedrock.guard_calls == []
    items = outbox(db)
    assert len(items) == 1
    assert (
        items[0]["kind"] == "notice"
        and items[0]["target"] == "alice"
        and items[0]["text"]
        == "!slap <nick> [with <item>]: playfully slap someone in the channel"
    )


def test_absent_nick_fallback_is_screened(app, here, feed, bedrock, db, members):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )
    bedrock.guard_text = "DROP"
    bedrock.text = "nope"
    deliver(app, feed.line(PK, ALICE, "!slap alice@example.com"))
    items = outbox(db)
    assert len(items) == 1
    assert "alice@example.com" not in items[0]["text"]
    assert items[0]["text"] == "Nobody by that nick is in #lobby."


def test_absent_nick_calls_llm_and_guard(app, here, feed, bedrock, db, members):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.15, cooldown_seconds=0)
    )
    bedrock.guard_text = "KEEP"

    bedrock.text = "charlie wandered off somewhere else."
    deliver(app, feed.line(PK, ALICE, "!slap charlie"))

    assert len(bedrock.calls) == 1
    assert len(bedrock.guard_calls) == 1
    assert "playful IRC /me slap" in bedrock.guard_calls[0]["system"][0]["text"]
    items = outbox(db)
    assert {(i["kind"], i["text"]) for i in items} == {
        (SAY, "charlie wandered off somewhere else."),
    }


def test_edge_case_fallbacks_on_budget_cap_error_and_guard_drop(
    app, here, feed, bedrock, db, members, store, clock
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )

    bedrock.guard_text = "DROP"
    bedrock.text = "Mean refusal."
    deliver(app, feed.line(PK, ALICE, "!slap camosur"))
    clock.now += 100
    deliver(app, feed.line(PK, ALICE, "!slap charlie", ago=-2))

    store.update_budget_state({"hard_until": "2026-11-21"})
    clock.now += 100
    deliver(app, feed.line(PK, ALICE, "!slap charlie", ago=-4))

    items = outbox(db)
    assert len(items) == 3
    self_item, absent_drop, absent_cap = items
    if self_item["kind"] == SAY:
        assert self_item["text"][0].isupper()
    else:
        assert self_item["kind"] == ACT
        assert self_item["text"][0].islower()
    assert absent_drop["kind"] == SAY
    assert absent_drop["text"] == "charlie isn't in #lobby."
    assert absent_cap["text"] == "charlie isn't in #lobby."


def test_sender_self_slap_uses_full_pipeline_including_props_and_trout(
    app, here, feed, bedrock, db, members
):
    sender = "daVE|!~p@h"
    members({"dave|": sender})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )
    bedrock.guard_text = "KEEP"
    bedrock.text = "/me bonks daVE| with a rubber chicken"
    deliver(app, feed.line(PK, sender, "!slap daVE|"))

    bedrock.text = "/me pops a balloon right next to daVE|"
    deliver(app, feed.line(PK, sender, "!slap daVE| with a balloon", ago=-1))

    deliver(app, feed.line(PK, sender, "!slap daVE| with a trout", ago=-2))

    assert len(bedrock.calls) == 2
    assert "slap themselves" in bedrock.calls[0]["messages"][0]["content"][0]["text"]
    assert "slap themselves" in bedrock.calls[1]["messages"][0]["content"][0]["text"]
    assert "a balloon" in bedrock.calls[1]["messages"][0]["content"][0]["text"]

    items = outbox(db)
    assert [(i["kind"], i["text"]) for i in items] == [
        (ACT, "bonks daVE| with a rubber chicken"),
        (ACT, "pops a balloon right next to daVE|"),
        (ACT, "slaps daVE| around a bit with a large trout"),
    ]


def test_bot_self_slap_and_fallback_vary_with_rng(
    app, here, feed, bedrock, db, members
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )
    app.rng = random.Random(0)
    bedrock.guard_text = "DROP"
    bedrock.text = "Nope."

    for idx in range(6):
        deliver(app, feed.line(PK, ALICE, "!slap camosur", ago=-idx))

    bot_items = outbox(db)
    assert len({i["text"] for i in bot_items}) > 1
    for item in bot_items:
        if item["kind"] == SAY:
            assert item["text"][0].isupper()
        else:
            assert item["kind"] == ACT
            assert item["text"][0].islower()

    bedrock.text = "/me slaps Bob with mean_prop"
    for idx in range(6, 12):
        deliver(app, feed.line(PK, ALICE, "!slap bob with mean_prop", ago=-idx))

    fallback_replies = {i["text"] for i in outbox(db)[6:]}
    assert len(fallback_replies) > 1


def test_trout_throwback_explicit_and_configured_probability(
    app, here, feed, bedrock, db, members
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )

    deliver(app, feed.line(PK, ALICE, "!slap bob with trout"))
    deliver(app, feed.line(PK, ALICE, "!slap bob with a large trout", ago=-1))
    assert bedrock.calls == []
    items = outbox(db)
    assert [i["text"] for i in items] == [
        "slaps Bob around a bit with a large trout",
        "slaps Bob around a bit with a large trout",
    ]
    assert all(i["kind"] == ACT for i in items)

    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=1.0, cooldown_seconds=0)
    )
    app.rng.value = 0.99
    deliver(app, feed.line(PK, ALICE, "!slap bob", ago=-2))
    assert bedrock.calls == []
    assert outbox(db)[-1]["text"] == "slaps Bob around a bit with a large trout"


def test_llm_action_with_prop_and_guard_slap(app, here, feed, bedrock, db, members):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )
    bedrock.text = "/me whacks Bob with a floppy disk"
    bedrock.guard_text = "KEEP"

    deliver(app, feed.line(PK, ALICE, "!slap bob with a floppy disk"))

    assert len(bedrock.calls) == 1
    (gen_call,) = bedrock.calls
    (guard_call,) = bedrock.guard_calls
    assert "floppy disk" in gen_call["messages"][0]["content"][0]["text"]
    assert "Bob" in gen_call["messages"][0]["content"][0]["text"]
    assert guard_call["system"][0]["text"].startswith(
        context.named(guard.HEADER, "camosur")
    )
    assert "playful IRC /me slap" in guard_call["system"][0]["text"]
    items = outbox(db)
    assert len(items) == 1
    assert items[0]["kind"] == ACT
    assert items[0]["text"] == "whacks Bob with a floppy disk"
    assert items[0]["activity"] == "slap"


def test_fallback_on_budget_cap_or_guard_drop(
    app, here, feed, bedrock, db, members, store
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )

    bedrock.text = "/me slaps Bob with mean_prop"
    bedrock.guard_text = "DROP"
    deliver(app, feed.line(PK, ALICE, "!slap bob with mean_prop"))
    items = outbox(db)
    assert len(items) == 1
    assert items[0]["kind"] == ACT
    assert "mean_prop" not in items[0]["text"]
    assert "Bob" in items[0]["text"]

    bedrock.calls.clear()
    store.update_budget_state({"hard_until": "2026-11-21"})
    deliver(app, feed.line(PK, ALICE, "!slap bob with a keyboard", ago=-1))
    assert bedrock.calls == []
    assert len(outbox(db)) == 2


def test_cooldown_spaces_queued_slaps_instead_of_dropping(
    app, here, feed, bedrock, db, members, clock
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=1.0, cooldown_seconds=15)
    )

    deliver(app, feed.line(PK, ALICE, "!slap bob"))
    clock.now += 10
    deliver(app, feed.line(PK, ALICE, "!slap bob", ago=0))
    items = outbox(db)
    assert len(items) == 2
    first_at = outbox_mod.outbox_epoch(items[0]["sk"])
    second_at = outbox_mod.outbox_epoch(items[1]["sk"])
    assert second_at - first_at >= 15.0


def test_burst_of_multiple_slaps_in_one_batch_queues_all_spaced_by_cooldown(
    app, here, feed, bedrock, db, members
):
    sender = "daVE|!~p@h"
    members({"dave|": sender})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=15)
    )
    bedrock.guard_text = "KEEP"
    bedrock.text = "Politely declining."
    lines = [
        feed.line(PK, sender, "!slap camosur", ago=3),
        feed.line(PK, sender, "!slap daVE| tire", ago=2),
        feed.line(PK, sender, "!slap daVE| with a balloon", ago=1),
    ]
    deliver(app, *lines)

    items = outbox(db)
    assert len(items) == 3
    times = [outbox_mod.outbox_epoch(i["sk"]) for i in items]
    assert times[1] - times[0] >= 15.0
    assert times[2] - times[1] >= 15.0


def test_slap_flood_cap_drops_excess_and_logs(
    app, here, feed, bedrock, db, members, caplog
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=1.0, cooldown_seconds=15)
    )
    lines = [
        feed.line(PK, ALICE, "!slap bob", ago=i)
        for i in range(MAX_QUEUED_SLAPS + 2, 0, -1)
    ]
    with caplog.at_level("INFO", logger="brain"):
        deliver(app, *lines)

    assert len(outbox(db)) == MAX_QUEUED_SLAPS
    assert "slap_dropped channel=#lobby reason=queue_full" in caplog.text


def test_slap_replies_when_away_and_marks_answered(
    app, feed, bedrock, db, store, members
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=1.0, cooldown_seconds=0)
    )
    store.update_presence("efnet", {**SESSION_STATE, "here": False})
    line = feed.line(PK, ALICE, "!slap bob")

    deliver(app, line)

    items = outbox(db)
    assert len(items) == 1
    assert items[0]["text"] == "slaps Bob around a bit with a large trout"
    assert store.pk_state(PK)["answered"] == line["sk"]


def test_slap_passes_recent_actions_and_temperature(
    app, here, feed, bedrock, db, members
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )
    bedrock.guard_text = "KEEP"
    feed.line(PK, "camosur!~c@h", "bonks Alice with a CRT", kind=ACT, ago=20)

    bedrock.text = "Tickles Bob with a feather"
    deliver(app, feed.line(PK, ALICE, "!slap bob", ago=10))
    bedrock.text = "whacks Bob with a keyboard"
    deliver(app, feed.line(PK, ALICE, "!slap bob", ago=0))

    assert len(bedrock.calls) == 2
    assert bedrock.calls[0]["inferenceConfig"]["temperature"] == 1.0
    first_prompt = bedrock.calls[0]["messages"][0]["content"][0]["text"]
    second_prompt = bedrock.calls[1]["messages"][0]["content"][0]["text"]
    assert "bonks Alice with a CRT" in first_prompt
    assert "tickles Bob with a feather" in second_prompt
    assert {row["text"] for row in outbox(db)} == {
        "tickles Bob with a feather",
        "whacks Bob with a keyboard",
    }


def test_slap_restores_canonical_nick_case(app, here, feed, bedrock, db, members):
    members({"dave|": "daVE|!~p@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )
    bedrock.guard_text = "KEEP"
    bedrock.text = "whacks DAVE| with a floppy"
    deliver(app, feed.line(PK, ALICE, "!slap dave|", ago=0))

    (item,) = outbox(db)
    assert item["text"] == "whacks daVE| with a floppy"


def test_slap_prompt_includes_identity_and_typing_but_excludes_chat_only_fields(
    app, here, feed, bedrock, members
):
    members({"bob": "Bob!~b@h"})
    app.config = dataclasses.replace(
        app.config, slap=SlapConfig(trout_chance=0.0, cooldown_seconds=0)
    )
    bedrock.guard_text = "KEEP"
    bedrock.text = "/me bonks Bob with a rubber chicken"

    deliver(app, feed.line(PK, ALICE, "!slap Bob"))

    system = bedrock.calls[0]["system"][0]["text"]
    assert app.persona.voice.replace(app.persona.name, "camosur") in system
    assert f"About you: {app.persona.background}" in system
    assert "Never write:" in system
    assert app.persona.never[0] in system
    assert f"Typing: {app.persona.typing}" in system
    for excluded in (
        "Interests:",
        "Sample lines:",
        app.persona.interests[0],
        app.persona.samples[0],
        app.persona.activity_prompt("west_marches"),
    ):
        assert excluded not in system
