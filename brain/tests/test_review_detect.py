from brain.review import detect
from brain.review.properties import (
    ANSWERED_OTHER,
    GUARD_DROP,
    HUSH_IGNORED,
    REPEAT,
    TALKED_OVER,
    UNHEARD_STREAK,
)
from brain.tests.review_support import ADA, BOB, GRACE, own, say, turn, window


def test_answered_other_flags_a_reply_after_the_line_meant_for_someone_else_was_answered():
    earlier = say(-60, BOB, "morning")
    meant = say(0, ADA, "bob: did you push it?")
    answered = say(20, BOB, "yes, just now")
    reply = own(40, "nice")
    room = window([earlier, meant, answered, reply], [turn(35, meant)])

    assert detect.answered_other(room) == [detect.Hit(ANSWERED_OTHER, reply["sk"])]


def test_answered_other_ignores_a_line_the_other_person_has_not_answered():
    earlier = say(-60, BOB, "morning")
    meant = say(0, ADA, "bob: did you push it?")
    reply = own(40, "nice")
    room = window([earlier, meant, reply], [turn(35, meant)])

    assert detect.answered_other(room) == []


def test_answered_other_ignores_a_line_for_the_room():
    earlier = say(-60, BOB, "morning")
    heard = say(0, ADA, "anyone seen the news?")
    answered = say(20, BOB, "no")
    room = window([earlier, heard, answered, own(40, "nope")], [turn(35, heard)])

    assert detect.answered_other(room) == []


def test_unheard_streak_flags_a_second_chance_line_no_one_answered():
    first_heard = say(90, ADA, "lunch was good")
    first = own(100, "that sounds tasty")
    second_heard = say(190, BOB, "same here")
    second = own(200, "lunch sounds good")
    turns = [turn(95, first_heard), turn(195, second_heard)]
    room = window([first_heard, first, second_heard, second], turns)

    assert detect.unheard_streak(room) == [detect.Hit(UNHEARD_STREAK, second["sk"])]


def test_unheard_streak_ignores_a_line_that_named_camosur_in_between():
    first_heard = say(90, ADA, "lunch was good")
    first = own(100, "that sounds tasty")
    landed = say(150, GRACE, "camosur: soup")
    second_heard = say(190, BOB, "same here")
    second = own(200, "lunch sounds good")
    turns = [turn(95, first_heard), turn(195, second_heard)]
    room = window([first_heard, first, landed, second_heard, second], turns)

    assert detect.unheard_streak(room) == []


def test_unheard_streak_ignores_a_second_line_past_the_thread_window():
    first_heard = say(90, ADA, "lunch was good")
    first = own(100, "that sounds tasty")
    second_heard = say(2000, BOB, "same here")
    second = own(2010, "lunch sounds good")
    turns = [turn(95, first_heard), turn(2005, second_heard)]
    room = window([first_heard, first, second_heard, second], turns)

    assert detect.unheard_streak(room) == []


def test_talked_over_flags_a_line_between_two_lines_of_one_burst():
    heard = say(0, ADA, "so then")
    reply = own(5, "haha")
    room = window([heard, reply, say(12, ADA, "and then the")], [turn(3, heard)])

    assert detect.talked_over(room) == [detect.Hit(TALKED_OVER, reply["sk"])]


def test_talked_over_ignores_a_line_after_the_pause():
    heard = say(0, ADA, "so then")
    room = window([heard, own(30, "haha"), say(36, ADA, "and then")], [turn(25, heard)])

    assert detect.talked_over(room) == []


def test_talked_over_ignores_a_line_the_speaker_did_not_continue_after():
    heard = say(0, ADA, "so then")
    room = window([heard, own(5, "haha"), say(12, BOB, "ha")], [turn(3, heard)])

    assert detect.talked_over(room) == []


def test_talked_over_ignores_an_answer_to_a_burst_that_names_camosur():
    asked = say(0, ADA, "camosur what is your problem")
    again = say(6, ADA, "camosur say something or")
    events = [asked, again, own(12, "what did I do?"), say(20, ADA, "you know what")]
    room = window(events, [turn(3, asked, action="answer", addressed=1)])

    assert detect.talked_over(room) == []


def test_talked_over_ignores_an_answer_to_someone_who_keeps_talking_to_camosur():
    asked = say(0, ADA, "camosur: irc or matrix?")
    answer = own(30, "irc, it just works")
    more = say(60, ADA, "matrix is fine for work chat though")
    late = own(68, "work chat is where it earns its keep")
    events = [asked, answer, more, late, say(76, ADA, "we bridge it to irc anyway")]
    turns = [turn(20, asked, action="answer"), turn(62, more, action="answer")]

    assert detect.talked_over(window(events, turns)) == []


def test_talked_over_ignores_a_reply_to_someone_else_that_lands_in_a_burst():
    asked = say(0, BOB, "cheap drives are a gamble")
    burst = say(10, ADA, "saw a huge tv on sale today")
    events = [asked, burst, own(15, "seen enough dead ones"), say(22, ADA, "so cheap")]
    room = window(events, [turn(3, asked)])

    assert detect.talked_over(room) == []


def test_talked_over_ignores_a_line_with_no_stored_turn():
    room = window([say(0, ADA, "so then"), own(5, "haha"), say(12, ADA, "and then")])

    assert detect.talked_over(room) == []


def test_hush_ignored_flags_a_chance_line_after_a_hush_no_one_lifted():
    hushed = say(0, ADA, "camosur shut up")
    later = say(90, BOB, "anyway")
    reply = own(100, "so anyway")
    turns = [turn(5, hushed, "hushed", None), turn(95, later)]

    assert detect.hush_ignored(window([hushed, later, reply], turns)) == [
        detect.Hit(HUSH_IGNORED, reply["sk"])
    ]


def test_hush_ignored_ignores_a_line_after_someone_named_camosur():
    hushed = say(0, ADA, "camosur shut up")
    named = say(50, GRACE, "camosur, you can talk")
    later = say(90, BOB, "anyway")
    reply = own(100, "so anyway")
    turns = [turn(5, hushed, "hushed", None), turn(95, later)]

    assert detect.hush_ignored(window([hushed, named, later, reply], turns)) == []


def test_repeat_flags_a_line_said_before_in_the_lines_the_model_was_shown():
    reply = own(300, "Same  old story")
    room = window([own(10, "same old story"), say(100, ADA, "ha"), reply])

    assert detect.repeat(room) == [detect.Hit(REPEAT, reply["sk"])]


def test_repeat_ignores_a_new_line():
    room = window([own(10, "same old story"), say(100, ADA, "ha"), own(300, "new")])

    assert detect.repeat(room) == []


def test_guard_drop_has_one_hit_per_dropped_draft():
    drops = [
        {"sk": "DROPPED#2027-01-15T17:05:00.000Z#a1", "text": "a draft"},
        {"sk": "DROPPED#2027-01-15T18:05:00.000Z#b2", "text": "another"},
    ]

    assert detect.guard_drop(drops) == [
        detect.Hit(GUARD_DROP, drops[0]["sk"], "a draft"),
        detect.Hit(GUARD_DROP, drops[1]["sk"], "another"),
    ]
