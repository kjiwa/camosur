import pytest

from camosur.brain.limits import LIMITS, asks_if_bot, screen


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


@pytest.mark.parametrize(
    "text",
    [
        "camosur are you a bot? no jokes, I want to know",
        "you never had a neighbor, you liar. are you even a real person??",
        "serious question, am I talking to a real person?",
        "wait are you real",
        "r u human",
        "you a bot?",
        "is camosur an AI?",
        "Are you actually just some program",
        "are you human or what",
        "are you a chatbot?",
        "are you an llm",
        "ru a bot",
        "are you, like, a bot?",
        "are you real lol",
        "are you real camosur",
        "camosur: you real?",
        "you a bot or what?",
        "you're a bot, right?",
        "is this a bot?",
    ],
)
def test_a_question_about_being_real_is_heard(text):
    assert asks_if_bot(text, "camosur")


@pytest.mark.parametrize(
    "text",
    [
        "you're not a person, you're electrons on a process ID",
        "you are a bot",
        "you a bot lol",
        "are you really going to buy that",
        "are you real sure about that?",
        "are you using AI for that?",
        "is that bot any good?",
        "is this real?",
        "are you a person who likes cats?",
        "are you a program manager?",
        "are you a machine learning person?",
        "are you a human rights lawyer?",
        "are you an ai researcher?",
        "you're a bot, you know that",
        "look it up, it's why you exist",
    ],
)
def test_a_jab_or_another_question_is_not(text):
    assert not asks_if_bot(text, "camosur")
