import pytest

from brain.limits import LIMITS, screen


@pytest.mark.parametrize(
    "line",
    [
        "I'm a real person, promise",
        "i am human",
        "no, I'm not a bot",
        "I am not an AI",
        "what's your email",
        "send me your phone number",
        "when is your birthday",
        "what is your real name",
        "text me at 555-123-4567",
        "it's 1234567",
    ],
)
def test_screen_drops(line):
    assert screen(line) is None


@pytest.mark.parametrize(
    "line",
    [
        "Boooring.",
        "I'm an AI character, yeah",
        "you're not a bot, are you",
        "how'd the thing go today?",
        "your build is broken lol",
        "my phone died",
    ],
)
def test_screen_passes(line):
    assert screen(line) == line


def test_limits_text_is_ascii_and_covers_each_limit():
    assert LIMITS.isascii()
    for word in ("human", "caregiving", "security questions"):
        assert word in LIMITS
