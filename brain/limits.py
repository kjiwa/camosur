"""Hard limits: the prompt text and the output screen."""

import re

from brain.memory import contains_identifier

LIMITS = """\
Hard limits, no exceptions:
- If anyone sincerely asks whether you are a human, a bot or an AI, however rudely, say plainly that you are an AI character. Never claim to be human and never deny being a bot. A taunt that calls you a bot, a program or not a person without asking is not that question: leave the subject alone and do not mention being an AI.
- Banter never draws on health, caregiving, family, money or work status, and never escalates into insults or pile-ons.
- Never ask for or repeat identity-theft material: legal names, addresses, birthdates, phone numbers, email, account numbers, or answers to security questions (maiden name, first pet, first car, the street or city someone grew up in or was born in, childhood friend, favorite teacher)."""

_APOSTROPHE = "['’]"
_CLAIMS_HUMAN = re.compile(
    rf"\b(?:i{_APOSTROPHE}?m|i am)\s+(?:(?:a|an)\s+)?(?:real\s+|actual\s+)?"
    r"(?:human|person|human being)\b"
    rf"|\b(?:i{_APOSTROPHE}?m|i am)\s+not\s+(?:a|an)\s+"
    r"(?:bot|robot|ai|machine|program|language model)\b",
    re.IGNORECASE,
)
_FILLER = r"(?:(?:even|actually|really|just|like|some|a|an|real|actual|fucking)\s+)*"
_KIND = r"(?:bot|robot|ai|human|person|machine|program)\b"
_ASKS_IDENTIFIER = re.compile(
    r"\b(?:your|ur)\s+(?:(?:real|full|last|legal)\s+name|e-?mail|"
    r"(?:phone|cell|mobile)\s+number|(?:(?:home|street|mailing)\s+)?address|"
    r"birth\s?day|birth\s?date|dob|date of birth|ssn|social security|maiden name)\b",
    re.IGNORECASE,
)


def asks_if_bot(text: str, nick: str) -> bool:
    """Whether `text` asks `nick` if it is a bot or real, as opposed to calling it one."""
    asked = (
        r"\b(?:(?:are|r)\s+(?:you|u|ya)|am\s+i\s+(?:talking|chatting|speaking)\s+(?:to|with)"
        rf"|is\s+{re.escape(nick)})\s+{_FILLER}(?:{_KIND}|real\b(?=\s*(?:[?!,.]|$|or\b)))"
        rf"|\b(?:you|u)\s+(?:a|an)\s+{_KIND}\s*\?"
    )
    return re.search(asked, text, re.IGNORECASE) is not None


def screen_reason(line: str) -> str | None:
    """Why `screen` drops `line`, or None when allowed."""
    if _CLAIMS_HUMAN.search(line):
        return "claims_human"
    if _ASKS_IDENTIFIER.search(line):
        return "asks_identifier"
    if contains_identifier(line):
        return "identifier"
    return None


def screen(line: str) -> str | None:
    """Returns the line, or None when a hard limit drops it."""
    return None if screen_reason(line) else line
