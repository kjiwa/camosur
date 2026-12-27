import pytest

from camosur.brain.lines import (
    Audience,
    answers_room_question,
    audience,
    seen_nicks,
    spoken_from,
)
from camosur.brain.rhythm import Rhythm
from camosur.shared.keys import event_sk

NICKS = ("camosur", "camosur_")
NOW = 1_000_000.0
RHYTHM = Rhythm(settle=20, settle_cap=45, thread=600, thread_lines=3)
SELF = Audience("self")
ROOM = Audience("room")
ROOM_QUESTION = "has anyone here ever baked sourdough?"


def other(nick):
    return Audience("other", nick)


def line(who, text, ago, seq=1, own=False):
    event = {
        "kind": "say",
        "source": f"{who}!~{who}@example.invalid",
        "text": text,
        "sk": event_sk(NOW - ago, seq),
    }
    return {**event, "self": True} if own else event


def never(nick, before_sk):
    return False


def audience_of(event, recent=(), has_spoken=never):
    return audience(event, [*recent, event], NICKS, RHYTHM, has_spoken)


def joined(who, ago, seq):
    return {**line(who, "", ago, seq), "kind": "JOIN"}


def test_a_mention_of_nicks_that_only_joined_stays_with_the_speakers_partner():
    recent = [
        joined("eve", 300, 1),
        joined("zed", 290, 2),
        line("ada", "camosur: how was the day", 120, 3),
        line("camosur", "long", 100, 4, own=True),
    ]
    mention = line("ada", "eve and zed are bots, so it is just us", 60, 5)

    assert audience_of(mention, recent) == SELF
    assert audience_of(line("ada", "so say more", 30, 6), [*recent, mention]) == SELF


@pytest.mark.parametrize("text", ["eve: you up", "eve, you up"])
def test_a_nick_prefix_addresses_a_nick_that_only_joined(text):
    assert audience_of(line("ada", text, 5, 2), [joined("eve", 300, 1)]) == other("eve")


def test_a_bare_mention_of_a_regular_silent_since_before_the_window_is_for_them():
    event = line("ada", "what are you up to today eve?", 5, 2)

    got = audience_of(event, [joined("eve", 300, 1)], lambda nick, sk: nick == "eve")

    assert got == other("eve")


def test_a_nick_that_first_speaks_after_the_line_is_not_addressed_by_it():
    spoken = spoken_from(lambda: {"eve!~eve@example.invalid": event_sk(NOW - 1, 9)})
    event = line("ada", "eve is a bot", 5, 2)

    assert audience_of(event, [joined("eve", 300, 1)], spoken) == ROOM


def test_spoken_from_folds_case_and_takes_the_earliest_line_of_a_nick():
    spoken = spoken_from(lambda: {"Eve!a@one": "EV#3", "eve!b@two": "EV#1"})

    assert spoken("EVE", "EV#2")
    assert not spoken("eve", "EV#1")


def test_seen_nicks_lists_the_speakers_in_the_window():
    recent = [line("alice", "hi", 30), line("bob", "yo", 20, 2)]

    assert seen_nicks(recent) == ("alice", "bob")


def test_a_line_naming_camosur_is_for_camosur():
    assert audience_of(line("alice", "camosur: hi", 5)) == SELF


def test_a_line_naming_camosur_and_another_nick_is_for_camosur():
    recent = [line("bob", "hello", 20, 1)]

    assert audience_of(line("alice", "bob and camosur, hi", 5, 2), recent) == SELF


def test_a_line_naming_another_seen_nick_is_for_that_nick():
    recent = [line("bob", "hello", 20, 1)]

    assert audience_of(line("alice", "did you see that, bob?", 5, 2), recent) == other(
        "bob"
    )


def test_a_nick_prefix_beats_an_earlier_mention():
    recent = [line("bob", "hello", 30, 1), line("carol", "hi", 20, 2)]
    event = line("alice", "bob saw it, carol: did you?", 5, 3)

    assert audience_of(event, recent) == other("carol")


def test_without_a_prefix_the_first_nick_by_position_wins():
    recent = [line("bob", "hello", 30, 1), line("carol", "hi", 20, 2)]
    event = line("alice", "did carol or bob see it", 5, 3)

    assert audience_of(event, recent) == other("carol")


def test_the_authors_own_nick_in_the_text_is_not_a_target():
    recent = [line("alice", "hi", 20, 1)]

    assert audience_of(line("alice", "alice here, back again", 5, 2), recent) == ROOM


def test_an_unseen_nick_is_not_a_target():
    assert audience_of(line("alice", "bob: you there", 5)) == ROOM


def test_a_statement_after_naming_someone_is_for_them_within_the_window():
    recent = [
        line("bob", "hello", 200, 1),
        line("alice", "bob: how was the day", 120, 2),
    ]
    event = line("alice", "ugh, mine was long", 60, 3)

    assert audience_of(event, recent) == other("bob")


def test_the_window_runs_from_the_targets_reply_not_the_naming_line():
    recent = [
        line("alice", "bob: how was the day", 700, 1),
        line("bob", "long", 300, 2),
    ]
    event = line("alice", "ugh, mine too", 60, 3)

    assert audience_of(event, recent) == other("bob")


def test_a_statement_past_the_window_is_for_the_room():
    recent = [
        line("bob", "hello", 900, 1),
        line("alice", "bob: how was the day", 700, 2),
    ]
    event = line("alice", "ugh, mine was long", 60, 3)

    assert audience_of(event, recent) == ROOM


def test_a_statement_past_the_line_limit_is_for_the_room():
    recent = [
        line("bob", "hello", 130, 1),
        line("alice", "bob: how was the day", 120, 2),
        line("carol", "a", 100, 3),
        line("carol", "b", 90, 4),
        line("dave", "c", 80, 5),
        line("dave", "d", 70, 6),
    ]
    event = line("alice", "ugh, mine was long", 60, 7)

    assert audience_of(event, recent) == ROOM


def test_lines_up_to_the_line_limit_keep_the_exchange():
    recent = [
        line("bob", "hello", 130, 1),
        line("alice", "bob: how was the day", 120, 2),
        line("carol", "a", 100, 3),
        line("carol", "b", 90, 4),
        line("dave", "c", 80, 5),
    ]
    event = line("alice", "ugh, mine was long", 60, 6)

    assert audience_of(event, recent) == other("bob")


def test_a_statement_after_naming_camosur_is_for_camosur():
    recent = [
        line("alice", "camosur: how was the day", 120, 1),
        line("camosur", "long", 100, 2, own=True),
    ]

    assert audience_of(line("alice", "lol the game is on", 60, 3), recent) == SELF


def test_a_statement_before_camosur_replied_is_for_camosur():
    recent = [line("alice", "camosur: where do you work?", 120, 1)]
    event = line("alice", "and how did you find this channel?", 60, 2)

    assert audience_of(event, recent) == SELF


def test_a_line_replying_to_camosur_without_naming_it_is_for_camosur():
    recent = [line("camosur", "alice: how was the day", 100, 1, own=True)]

    assert audience_of(line("alice", "long, thanks", 60, 2), recent) == SELF


def test_a_line_replying_to_someone_who_named_the_author_is_for_them():
    recent = [line("bob", "alice: did you see it", 100, 1)]

    assert audience_of(line("alice", "yes", 60, 2), recent) == other("bob")


def test_a_later_naming_line_by_the_author_supersedes_the_earlier_one():
    recent = [
        line("bob", "hello", 200, 1),
        line("alice", "camosur: how was the day", 150, 2),
        line("alice", "bob: and yours", 100, 3),
    ]

    assert audience_of(line("alice", "mine was long", 60, 4), recent) == other("bob")


def test_the_later_of_the_authors_naming_line_and_a_line_naming_the_author_wins():
    recent = [
        line("bob", "hello", 200, 1),
        line("alice", "bob: how was the day", 150, 2),
        line("carol", "alice: hey", 100, 3),
    ]

    assert audience_of(line("alice", "mine was long", 60, 4), recent) == other("carol")


def test_another_persons_unnamed_line_is_for_the_room():
    recent = [line("alice", "camosur: how was the day", 120, 1)]

    assert audience_of(line("bob", "so you work in IT?", 60, 2), recent) == ROOM


def test_a_line_from_a_stranger_is_for_the_room():
    assert audience_of(line("alice", "hello all", 5)) == ROOM


def test_a_statement_naming_the_author_does_not_make_camosur_their_partner():
    recent = [
        line("alice", "cpu is at 60c", 20),
        line("camosur", "glad it worked out, alice", 15, 2, own=True),
    ]

    assert audience_of(line("alice", "now 75c", 5, 3), recent) == ROOM


def test_a_question_naming_the_author_makes_the_reply_for_camosur():
    recent = [line("camosur", "how was the day, alice?", 15, own=True)]

    assert audience_of(line("alice", "long", 5, 2), recent) == SELF


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("!weather", True),
        ("  !seen alice", True),
        (".g python", True),
        (".tell bob hi", True),
        ("...", False),
        ("..", False),
        (".5", False),
        ("!!", False),
        ("! what", False),
        ("hello world", False),
    ],
)
def test_is_ignored_command(text, expected):
    from camosur.brain.lines import is_ignored_command

    assert is_ignored_command(text) is expected


def test_is_ignored_command_respects_custom_and_empty_prefixes():
    from camosur.brain.lines import is_ignored_command

    assert not is_ignored_command("!weather", ())
    assert is_ignored_command("?factoid", ("?",))
    assert not is_ignored_command(".seen", ("?",))


def test_quiet_gap_reply_to_bot_question_is_for_camosur():
    recent = [
        line("frank", "rough night", 2200, 1),
        line("camosur", "how was the day, frank?", 2160, 2, own=True),
    ]
    assert audience_of(line("frank", "long, thanks", 5, 3), recent) == SELF


def test_quiet_gap_reply_to_bot_reply_to_event_is_for_camosur():
    recent = [
        {
            **line("camosur", "Digging that vibe", 2160, 1, own=True),
            "reply_to": "frank",
        },
        line("frank", "it's a classic", 10, 2),
    ]
    assert (
        audience_of(line("frank", "what's the vibe you detect?", 5, 3), recent) == SELF
    )


def test_immediate_reply_to_bot_reply_to_without_nick_is_for_camosur():
    recent = [
        line("frank", "https://youtu.be/abc", 20, 1),
        {**line("camosur", "Digging that vibe", 15, 2, own=True), "reply_to": "frank"},
    ]
    assert (
        audience_of(line("frank", "what's the vibe you detect?", 5, 3), recent) == SELF
    )


def test_an_unaddressed_reply_after_another_human_or_target_is_for_the_room():
    intervening = [
        {
            **line("camosur", "Digging that vibe", 2160, 1, own=True),
            "reply_to": "frank",
        },
        line("bob", "hey all", 1000, 2),
    ]
    assert (
        audience_of(line("frank", "what's the vibe you detect?", 5, 3), intervening)
        == ROOM
    )

    other_target = [
        {
            **line("camosur", "Digging that vibe", 2160, 1, own=True),
            "reply_to": "frank",
        },
        {**line("camosur", "nice one", 1800, 2, own=True), "reply_to": "bob"},
    ]
    assert (
        audience_of(line("frank", "what's the vibe you detect?", 5, 3), other_target)
        == ROOM
    )


def test_effective_nicks_and_is_own_with_runtime_fallback():
    from camosur.brain.lines import effective_nicks, is_own
    from camosur.brain.testing import CONFIG

    assert effective_nicks(("camosur", "camosur_"), None) == ("camosur", "camosur_")
    assert effective_nicks(("camosur", "camosur_"), "camosur_") == (
        "camosur_",
        "camosur",
    )
    assert effective_nicks(("camosur", "camosur_"), "Guest123") == (
        "Guest123",
        "camosur",
        "camosur_",
    )
    guest_line = line("Guest123", "hi", 5)
    assert not is_own(guest_line, CONFIG, "efnet")
    assert is_own(
        guest_line,
        CONFIG,
        "efnet",
        extra_nicks=effective_nicks(CONFIG.nicks_for("efnet"), "Guest123"),
    )
    assert (
        audience(
            line("alice", "Guest123: hi", 5),
            [line("alice", "Guest123: hi", 5)],
            effective_nicks(NICKS, "Guest123"),
            RHYTHM,
            never,
        )
        == SELF
    )


def test_an_unnamed_line_after_other_humans_spoke_since_camosurs_reply_is_for_the_room():
    recent = [
        {**line("camosur", "long day?", 100, 1, own=True), "reply_to": "ada"},
        line("bo", "anyone seen the game", 80, 2),
    ]

    assert audience_of(line("ada", "long, thanks", 60, 3), recent) == ROOM


def test_an_unnamed_line_after_other_humans_spoke_since_naming_camosur_is_for_the_room():
    recent = [
        line("ada", "camosur: how was the day", 120, 1),
        line("camosur", "long", 100, 2, own=True),
        line("bo", "anyone seen the game", 80, 3),
    ]

    assert audience_of(line("ada", "lol the game is on", 60, 4), recent) == ROOM


def test_an_author_burst_after_naming_camosur_stays_for_camosur():
    recent = [
        line("ada", "camosur: how was the day", 120, 1),
        line("ada", "and the weather", 90, 2),
    ]

    assert audience_of(line("ada", "and the food", 60, 3), recent) == SELF


def test_a_human_link_keeps_the_exchange_across_other_lines():
    recent = [
        line("bo", "hello", 130, 1),
        line("ada", "bo: how was the day", 120, 2),
        line("cy", "a", 100, 3),
    ]

    assert audience_of(line("ada", "ugh, mine was long", 60, 4), recent) == other("bo")


def room_question(ago, seq=1):
    return line("camosur", ROOM_QUESTION, ago, seq, own=True)


def answers(event, recent):
    return answers_room_question(event, [*recent, event], NICKS, never)


def test_a_prompt_answer_to_camosurs_room_question_is_for_camosur():
    recent = [room_question(360)]
    first = line("ada", "once, it never rose", 60, 2)

    assert audience_of(first, recent) == SELF
    assert audience_of(line("ada", "too cold I think", 5, 3), [*recent, first]) == SELF


def test_a_late_answer_to_camosurs_room_question_is_for_the_room_but_answers_it():
    recent = [room_question(67 * 60 + 5)]
    event = line("ada", "once, it never rose", 5, 2)

    assert audience_of(event, recent) == ROOM
    assert answers(event, recent)


@pytest.mark.parametrize("ago", [360, 67 * 60])
def test_only_the_first_line_after_the_question_answers_it(ago):
    recent = [room_question(ago), line("ada", "once, it never rose", 60, 2)]

    assert not answers(line("ada", "too cold I think", 5, 3), recent)


def test_another_persons_line_between_takes_the_answer_slot():
    recent = [room_question(360), line("bob", "long day here", 60, 2)]
    event = line("ada", "once, it never rose", 5, 3)

    assert audience_of(event, recent) == ROOM
    assert not answers(event, recent)


@pytest.mark.parametrize(
    "question",
    [
        line("camosur", "bob: ever baked sourdough?", 360, 2, own=True),
        {**line("camosur", ROOM_QUESTION, 360, 2, own=True), "reply_to": "bob"},
    ],
)
def test_a_question_for_someone_else_is_not_a_room_question(question):
    recent = [line("bob", "hello", 400, 1), question]
    event = line("ada", "once, it never rose", 5, 3)

    assert audience_of(event, recent) == ROOM
    assert not answers(event, recent)


def test_a_remark_to_the_room_draws_no_answer():
    recent = [line("camosur", "my sourdough never rose", 360, own=True)]
    event = line("ada", "too cold I think", 5, 2)

    assert audience_of(event, recent) == ROOM
    assert not answers(event, recent)


def test_a_later_camosur_line_closes_the_room_question():
    recent = [room_question(360), line("camosur", "mine never rose", 300, 2, own=True)]
    event = line("ada", "too cold I think", 5, 3)

    assert audience_of(event, recent) == ROOM
    assert not answers(event, recent)


def test_a_line_naming_another_nick_does_not_answer_the_room_question():
    recent = [line("bob", "hello", 400, 1), room_question(360, 2)]
    event = line("ada", "bob: you bake, right", 5, 3)

    assert audience_of(event, recent) == other("bob")
    assert not answers(event, recent)


OPENER_TEXT = "been baking sourdough all week, anyone else or is that just me"


def opener(ago, text=OPENER_TEXT):
    return {**line("camosur", text, ago, own=True), "opener": True}


@pytest.mark.parametrize(("ago", "expected"), [(360, SELF), (67 * 60, ROOM)])
def test_an_answer_to_an_opener_counts_without_a_question_mark(ago, expected):
    recent = [opener(ago)]
    event = line("ada", "once, it never rose", 5, 2)

    assert audience_of(event, recent) == expected
    assert answers(event, recent)


def test_an_opener_that_names_someone_is_not_open_to_the_room():
    recent = [line("bob", "hi all", 400), opener(360, "bob how is the starter going")]

    assert not answers(line("ada", "once, it never rose", 5, 3), recent)


def test_the_answer_of_the_person_an_opener_names_is_for_camosur():
    recent = [
        line("bob", "hi all", 400),
        opener(360, "bob tell me how the starter turned out"),
    ]

    assert audience_of(line("bob", "flat as a brick", 5, 3), recent) == SELF


def test_an_opener_addressed_to_an_absent_nick_is_not_open_to_the_room():
    recent = [opener(360, "frank: how did the interview go")]
    event = line("ada", "morning all", 5, 2)

    assert audience_of(event, recent) == ROOM
    assert not answers(event, recent)


def test_a_nick_prefix_addresses_even_after_a_bare_mention_of_the_same_nick():
    event = line("ada", "i thought eve had left. eve: you there?", 5, 2)

    assert audience_of(event, [joined("eve", 300, 1)]) == other("eve")


def test_a_bare_mention_of_a_speaker_under_their_new_nick_is_for_them():
    renamed = {**line("bo", "", 40, 2), "kind": "NICK", "new_nick": "bo_"}
    seen = {**line("bo_", "", 30, 3), "kind": "JOIN"}
    recent = [line("bo", "long day", 60, 1), renamed, seen]

    assert audience_of(line("ada", "what do you reckon bo_?", 5, 4), recent) == other(
        "bo_"
    )


HOURS_AGO = 4 * 3600


def to_ada(text="how was the walk", ago=HOURS_AGO, seq=1):
    return {**line("camosur", text, ago, seq, own=True), "reply_to": "ada"}


@pytest.mark.parametrize(
    "asked",
    [to_ada(), line("camosur", "ada: how was the walk", HOURS_AGO, 1, own=True)],
    ids=["reply_to", "named"],
)
def test_hours_later_the_line_after_camosurs_line_to_the_author_is_for_camosur(asked):
    first = line("ada", "wet, mostly", 60, 2)

    assert audience_of(first, [asked]) == SELF
    assert (
        audience_of(line("ada", "did you get out today", 5, 3), [asked, first]) == SELF
    )


def test_hours_later_a_reply_to_camosurs_answer_is_for_camosur():
    recent = [
        line("ada", "camosur: happy friday", HOURS_AGO + 60, 1),
        to_ada("you too", seq=2),
    ]
    first = line("ada", "wet, mostly", 60, 3)

    assert audience_of(first, recent) == SELF
    assert (
        audience_of(line("ada", "did you get out today", 5, 4), [*recent, first])
        == SELF
    )


def test_a_line_camosur_said_to_someone_else_awaits_no_reply_from_a_nick_it_mentions():
    recent = [
        line("ada", "camosur: happy friday", HOURS_AGO + 60, 1),
        {
            **line("camosur", "ada said it rained", HOURS_AGO, 2, own=True),
            "reply_to": "bo",
        },
    ]

    assert audience_of(line("ada", "wet, mostly", 5, 3), recent) == ROOM


@pytest.mark.parametrize(
    "between",
    [
        line("bo", "anyone seen the game", 600, 2),
        {**line("camosur", "nice one", 600, 2, own=True), "reply_to": "bo"},
        line("camosur", "quiet in here", 600, 2, own=True),
    ],
    ids=["another human", "camosur to another", "camosur to no one"],
)
def test_a_line_between_ends_the_wait_for_a_late_reply(between):
    event = line("ada", "wet, mostly", 5, 3)

    assert audience_of(event, [to_ada(), between]) == ROOM
