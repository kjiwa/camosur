import pytest

from camosur.brain.memory import (
    asked_today,
    contains_identifier,
    is_life_topic,
    is_quote,
    usable_followups,
    usable_notes,
)


@pytest.mark.parametrize(
    "text",
    [
        "mail me at bob@example.com",
        "call 555-123-4567",
        "it is (555) 123 4567",
        "account 1234567",
        "he lives at 123 Maple Street",
        "my dob is whenever",
        "born on a tuesday",
        "born in march 1980",
        "birthday 04/12/1980",
        "her maiden name is smith",
        "my first car was a civic",
        "the street I grew up on was quiet",
        "the city he was born in is huge",
        "my childhood friend moved",
        "favorite teacher was mr k",
        "turned up on 12 Mar",
        "it is March 12",
        "the 12th of March",
        "birthday's 12 Mar",
        "bday is 5 may",
        "born 12 may",
        "May 5",
        "sept 30th",
        "she lives at 12 Oak Drive",
        "40 Elm Court",
        "3 Birch Lane",
        "9 Lake Terrace",
        "21 Sunset Crescent",
        "March 5",
        "born on march 5",
    ],
)
def test_identifiers_detected(text):
    assert contains_identifier(text)


@pytest.mark.parametrize(
    "text",
    [
        "nephew started violin",
        "has 2 cats and a dog",
        "got the build working at 3pm",
        "ran 5 miles on 2 days",
        "likes FreeBSD and Bluey",
        "ask how the drop-off is going",
        "meet at 12 o'clock",
        "stuck on a level 12 dungeon",
        "the march on friday",
        "march on",
        "we may 5 times try",
        "we may try again in may",
        "got 3 in first place",
        "12 on the way",
        "march 2 hexes",
        "3 miles of road",
        "2 days on the road",
        "march 15 paces",
    ],
)
def test_ordinary_notes_pass(text):
    assert not contains_identifier(text)


NOTES = {
    "life": [
        {"text": "plays bass", "channel": "##lobby"},
        {"text": "moved", "channel": "##other"},
    ],
    "style": [{"text": "long solo runs", "channel": "##other"}],
}


def test_certain_link_gets_life_and_style_notes_from_source_channel_only():
    got = usable_notes(NOTES, "certain", "##lobby", is_dm=False)
    assert [n["text"] for n in got["life"]] == ["plays bass"]
    assert got["style"] == []


def test_dm_allows_every_life_and_style_note():
    got = usable_notes(NOTES, "certain", "", is_dm=True)
    assert len(got["life"]) == 2
    assert [n["text"] for n in got["style"]] == ["long solo runs"]


@pytest.mark.parametrize("confidence", ["probable", "none"])
def test_uncertain_link_gets_style_only(confidence):
    got = usable_notes(NOTES, confidence, "##lobby", is_dm=True)
    assert got["life"] == []
    assert len(got["style"]) == 1


FOLLOWUPS = [
    {"text": "ask about the move", "channel": "##a"},
    {"text": "ask about the exam", "channel": "##b"},
]


def test_followups_come_from_the_source_channel_only():
    got = usable_followups(FOLLOWUPS, "certain", "##a", is_dm=False)
    assert [f["text"] for f in got] == ["ask about the move"]


def test_dm_allows_every_followup():
    assert len(usable_followups(FOLLOWUPS, "certain", "", is_dm=True)) == 2


@pytest.mark.parametrize("confidence", ["probable", "none"])
def test_uncertain_link_gets_no_followups(confidence):
    assert usable_followups(FOLLOWUPS, confidence, "##a", is_dm=True) == []


def test_asked_today():
    assert asked_today({"asked": "2026-11-20"}, "2026-11-20")
    assert not asked_today({"asked": "2026-11-19"}, "2026-11-20")
    assert not asked_today({}, "2026-11-20")


@pytest.mark.parametrize(
    "text",
    [
        "recovering from wrist surgery",
        "caring for his mom",
        "has three children",
        "laid off last month",
        "looking for work",
        "rent went up",
        "has a chronic condition",
        "got a new job",
        "his son is sick",
        "my kids start school",
        "her health is poor",
        "has cancer",
        "in the hospital",
        "lost his job",
        "walks with a cane",
        "behind on rent",
        "money is tight",
        "his partner left him",
        "shares personal updates about health",
        "posts health updates",
    ],
)
def test_life_topics_detected(text):
    assert is_life_topic(text)


@pytest.mark.parametrize(
    "text",
    [
        "long solo runs",
        "answers about 1 in 5 mentions",
        "likes FreeBSD and Bluey",
        "terse, lowercase, rarely uses punctuation",
        "kidding around a lot",
        "plays a ranger",
        "broke the build",
        "partner libraries",
        "rent a VPS",
        "son of a gun",
        "pain in the neck to set up",
        "sugar cane",
        "family-friendly games",
        "money-saving tips",
        "health check endpoints",
        "kids toys API",
    ],
)
def test_style_texts_are_not_life_topics(text):
    assert not is_life_topic(text)


MOMENTS = {
    "moments": [
        {"text": "called every tea soup, as a bit", "channel": "##lobby"},
        {"text": "counted pigeons together", "channel": "##other"},
    ]
}


def test_certain_link_gets_moments_from_source_channel_only():
    got = usable_notes(MOMENTS, "certain", "##lobby", is_dm=False)
    assert [m["text"] for m in got["moments"]] == ["called every tea soup, as a bit"]


def test_dm_allows_every_moment():
    got = usable_notes(MOMENTS, "certain", "", is_dm=True)
    assert got["moments"] == MOMENTS["moments"]


@pytest.mark.parametrize("confidence", ["probable", "none"])
def test_uncertain_link_gets_no_moments(confidence):
    assert usable_notes(MOMENTS, confidence, "##lobby", is_dm=True)["moments"] == []


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("she plays the cello", True),
        ("<robin> she plays the cello", True),
        ("<robin> she plays the oboe", False),
        ("<robin> cello", False),
    ],
)
def test_a_quote_may_open_with_the_speaker_as_the_transcript_shows_it(quote, expected):
    assert is_quote(quote, ["my sister, she plays the cello now"]) is expected
