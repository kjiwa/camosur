# ruff: noqa: F401, F811
import pytest

from camosur.brain.limits import screen
from camosur.brain.one_line import COOLDOWN_SECONDS, MAX_QUEUED
from camosur.brain.testing import ALICE, PK, deliver, outbox
from camosur.brain.tests.test_handler import app, bedrock, clock, feed, here
from camosur.brain.turn.session import (
    BACKLOG_EVENTS,
    BACKLOG_SECONDS,
    Heard,
    open_session,
)
from camosur.brain.yomama import YOMAMA
from camosur.brain.yomama.activity import STATIC_JOKES, parse_topic, static_joke
from camosur.shared.events import NOTICE, SAY
from camosur.shared.keys import priv_pk

STATIC_LINES = {static_joke(word) for word in STATIC_JOKES}


@pytest.fixture(autouse=True)
def reset_yomama():
    YOMAMA.reset()
    yield
    YOMAMA.reset()


@pytest.fixture
def members(db):
    def _set(mapping):
        db.put(PK, "MEMBERS", {"members": mapping})

    return _set


def drafted(bedrock, *jokes, verdict="KEEP"):
    """Has the banter model draft each joke and then judge it with `verdict`."""
    bedrock.texts = [text for joke in jokes for text in (joke, verdict)]


def user_text(call):
    return call["messages"][0]["content"][0]["text"]


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("!yomama", ""),
        ("!yomama is so", ""),
        ("!yomama so", ""),
        ("!yomama slow", "slow"),
        ("  !YOMAMA   so   slow ", "slow"),
        ("!yomama is so slow", "slow"),
        ("!yomama IS SO slow!!", "slow"),
        ("!yomama is so bad at chess.", "bad at chess"),
        ("!yomama island", "island"),
        ("!yomama so-so", "so-so"),
        ("!yomama \x07sl\x02ow", "slow"),
        ("!yomama " + "n" * 60, "n" * 40),
        ("!yomama \u202eslow\u2069", "slow"),
        ("!yomama sl\u200bow\tpoke", "slow poke"),
        (
            "!yomama is so obsessed with reorganising her spice cabinet",
            "obsessed with reorganising her spice",
        ),
    ],
)
def test_parse_topic_strips_one_optional_lead_in(text, topic):
    assert parse_topic(text) == topic


def test_static_jokes_are_ascii_and_pass_the_screen():
    for line in STATIC_LINES:
        assert line.isascii()
        assert screen(line) == line


def test_yomama_claim_ignores_dms(app, feed):
    dm_session = open_session(
        app, priv_pk("libera", "alice"), BACKLOG_SECONDS, BACKLOG_EVENTS
    )
    chan_session = open_session(app, PK, BACKLOG_SECONDS, BACKLOG_EVENTS)
    who = object()
    joke_line = Heard(feed.line(PK, ALICE, "!YOMAMA slow"), who)
    other_line = Heard(feed.line(PK, ALICE, "yomama slow"), who)
    longer = Heard(feed.line(PK, ALICE, "!yomamas"), who)
    assert YOMAMA.claim(chan_session, [joke_line, other_line, longer]) == [joke_line]
    assert YOMAMA.claim(dm_session, [joke_line]) == []


def test_yomama_help_notice_and_rate_limit(app, feed, bedrock, db, clock):
    deliver(app, feed.line(PK, ALICE, "!yomama help"))
    notices = [item for item in outbox(db) if item["kind"] == NOTICE]
    assert len(notices) == 1
    assert notices[0]["target"] == "alice"
    assert notices[0]["text"] == "!yomama [[is so] <word>]: tell a yo mama joke"
    assert bedrock.calls == []

    clock.now += 5
    deliver(app, feed.line(PK, ALICE, "!yomama HELP"))
    assert len([item for item in outbox(db) if item["kind"] == NOTICE]) == 1

    clock.now += COOLDOWN_SECONDS
    deliver(app, feed.line(PK, ALICE, "!yomama help"))
    assert len([item for item in outbox(db) if item["kind"] == NOTICE]) == 2


def test_yomama_sends_the_models_joke_with_the_topic_as_data(app, feed, bedrock, db):
    joke = "Yo mama is so slow she finished last in a one-woman race"
    drafted(bedrock, joke)
    deliver(app, feed.line(PK, ALICE, "!yomama is so slow"))

    (item,) = outbox(db)
    assert (item["kind"], item["text"]) == (SAY, joke)
    assert item["activity"] == "yomama"
    draft, _ = bedrock.calls
    assert draft["inferenceConfig"]["temperature"] == 1.0
    system = "\n".join(block["text"] for block in draft["system"])
    assert "slow" not in system
    assert 'Topic: "slow"\nOpening: Yo mama is so slow' in user_text(draft)


def test_the_banter_model_judges_the_joke_in_a_verdicts_length(app, feed, bedrock, db):
    joke = "Yo mama is so slow she finished last in a one-woman race"
    drafted(bedrock, joke)
    deliver(app, feed.line(PK, ALICE, "!yomama slow"))

    _, judged = bedrock.calls
    assert judged["modelId"] == app.config.routes["banter"].model_id
    assert "stock character" in judged["system"][0]["text"]
    assert f"Draft reply:\n{joke}" in user_text(judged)
    assert judged["inferenceConfig"]["maxTokens"] == 30
    assert judged["inferenceConfig"]["temperature"] == 0.0
    assert bedrock.guard_calls == []


def test_the_opening_may_run_into_punctuation(app, feed, bedrock, db):
    joke = "Yo mama is so slow, the glacier filed a complaint"
    drafted(bedrock, joke)
    deliver(app, feed.line(PK, ALICE, "!yomama slow"))

    assert [item["text"] for item in outbox(db)] == [joke]


def test_a_bare_yomama_jokes_on_a_static_word(app, feed, bedrock, db):
    word = next(iter(STATIC_JOKES))
    joke = f"Yo mama is so {word} the bus asked her for a transfer"
    drafted(bedrock, joke)
    deliver(app, feed.line(PK, ALICE, "!yomama"))

    assert [item["text"] for item in outbox(db)] == [joke]
    assert f"Opening: Yo mama is so {word}" in user_text(bedrock.calls[0])


@pytest.mark.parametrize(
    "reply",
    [
        "Your mother is so slow she lost to a glacier",
        "yo mama is so slow she lost to a glacier",
        "Yo mama is so slowly paced she lost to a glacier",
        "Yo mama is so slow",
        "SKIP",
        "/me tells a joke",
    ],
)
def test_a_reply_without_the_exact_opening_is_replaced(app, feed, bedrock, db, reply):
    bedrock.text = reply
    deliver(app, feed.line(PK, ALICE, "!yomama slow"))

    assert [item["text"] for item in outbox(db)] == [static_joke("slow")]
    assert len(bedrock.calls) == 1


def test_yomama_lists_sent_and_queued_jokes_as_not_to_repeat(
    app, feed, bedrock, db, clock
):
    sent = "Yo mama is so old her birth certificate is a cave painting"
    own = {"self": True, "activity": "yomama"}
    feed.event(PK, SAY, "camosur!~c@h", 60, {"text": sent, **own})
    feed.line(PK, "camosur!~c@h", "morning all", ago=50, own=True)
    drafted(
        bedrock,
        "Yo mama is so old she babysat the pharaohs",
        "Yo mama is so old her first pet was a trilobite",
    )
    deliver(
        app,
        feed.line(PK, ALICE, "!yomama old", ago=1),
        feed.line(PK, ALICE, "!yomama old", ago=0),
    )

    first, second = (user_text(call) for call in bedrock.calls[::2])
    assert f"- {sent}" in first
    assert "morning all" not in first
    assert "pharaohs" not in first
    assert f"- {sent}" in second
    assert "- Yo mama is so old she babysat the pharaohs" in second


@pytest.mark.parametrize(
    "command",
    ["!yomama dumb like BOB's mom", "!yomama camosur", "!yomama is so Robert"],
)
def test_a_topic_naming_someone_present_is_not_used(
    app, feed, bedrock, db, members, command, caplog
):
    members({"bob": "Bob!~b@h", "robert": ""})
    word = next(iter(STATIC_JOKES))
    joke = f"Yo mama is so {word} the bus asked her for a transfer"
    drafted(bedrock, joke)
    with caplog.at_level("INFO", logger="brain"):
        deliver(app, feed.line(PK, ALICE, command))

    assert [item["text"] for item in outbox(db)] == [joke]
    assert f'Topic: "{word}"' in user_text(bedrock.calls[0])
    assert "yomama_topic_dropped channel=#lobby reason=names_member" in caplog.text


@pytest.mark.parametrize(
    "reply",
    [
        "Yo mama is so slow even BOB's builds finish before her",
        "Yo mama is so slow she makes camosur look quick",
    ],
)
def test_a_joke_naming_someone_present_is_replaced(
    app, feed, bedrock, db, members, reply
):
    members({"bob": "Bob!~b@h"})
    bedrock.text = reply
    deliver(app, feed.line(PK, ALICE, "!yomama slow"))

    assert [item["text"] for item in outbox(db)] == [static_joke("slow")]
    assert len(bedrock.calls) == 1


def test_a_word_that_is_also_a_nick_keeps_the_models_case(app, feed, bedrock, db):
    feed.line(PK, "Car!~c@h", "morning", ago=40)
    feed.line(PK, "YO!~y@h", "morning Car", ago=30)
    joke = "Yo mama is so slow she got lapped by a parked car"
    drafted(bedrock, joke)
    deliver(app, feed.line(PK, ALICE, "!yomama slow"))

    assert [item["text"] for item in outbox(db)] == [joke]


def test_yomama_falls_back_on_model_error_and_budget_cap(
    app, feed, bedrock, db, store, clock
):
    bedrock.error = RuntimeError("model down")
    deliver(app, feed.line(PK, ALICE, "!yomama slow"))
    clock.now += 100
    bedrock.error = None
    store.update_budget_state({"hard_until": "2026-11-21"})
    deliver(app, feed.line(PK, ALICE, "!yomama is so tall", ago=-2))

    assert [item["text"] for item in outbox(db)] == [
        static_joke("slow"),
        static_joke("tall"),
    ]


def test_a_dropped_joke_never_echoes_its_topic(app, feed, bedrock, db):
    drafted(
        bedrock,
        "Yo mama is so zzyzx she sounds like a keyboard smash",
        verdict="DROP: test",
    )
    deliver(app, feed.line(PK, ALICE, "!yomama zzyzx"))

    (item,) = outbox(db)
    assert item["text"] in STATIC_LINES
    assert "zzyzx" not in item["text"]


def test_a_static_joke_is_not_repeated_while_others_are_fresh(app, feed, bedrock, db):
    bedrock.error = RuntimeError("model down")
    deliver(
        app,
        *(feed.line(PK, ALICE, "!yomama", ago=-i) for i in range(MAX_QUEUED)),
    )

    texts = [item["text"] for item in outbox(db)]
    assert len(texts) == len(set(texts)) == MAX_QUEUED
    assert set(texts) <= STATIC_LINES


def test_yomama_queue_cap_drops_excess_and_spaces_the_rest(app, feed, bedrock, db):
    bedrock.error = RuntimeError("model down")
    deliver(
        app,
        *(
            feed.line(PK, ALICE, f"!yomama word{i}", ago=-i)
            for i in range(MAX_QUEUED + 2)
        ),
    )

    assert len(outbox(db)) == MAX_QUEUED
