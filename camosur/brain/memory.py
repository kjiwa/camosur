"""Rules for what camosur may remember and raise."""

import re
from collections.abc import Iterable

from camosur.brain.transport import fold as casefold

MAX_NOTE_CHARS = 120
MIN_EVIDENCE_CHARS = 8

# "may" is a modal verb and "march" a verb: neither matches bare; see the May patterns below.
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar\b|(?-i:March)|apr(?:il)?|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_NON_STREET = (
    r"(?!miles?\b|km\b|feet\b|ft\b|yards?\b|meters?\b|hexes?\b"
    r"|days?\b|hours?\b|minutes?\b|weeks?\b|of\b|on\b|the\b|to\b|from\b|down\b|up\b|along\b)"
)

_PATTERNS = (
    r"[\w.+-]+@[\w-]+\.[\w.-]+",
    r"(?<!\d)(?:\+?\d{1,2}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)",
    r"\d{6,}",
    (
        rf"\b\d{{1,6}}\s+(?:{_NON_STREET}[a-z0-9.]+\s+){{1,2}}"
        r"(?:st|street|ave|avenue|rd|road|blvd|boulevard|ln|lane|drive|court|terrace"
        r"|circle|cres|crescent|highway|hwy|parkway)\b"
    ),
    r"\b(?:dob|date of birth|birth\s?date|born on)\b",
    r"\bborn\b[^.]*\b(?:19|20)\d{2}\b",
    r"\b\d{1,2}[/-]\d{1,2}[/-](?:\d{2}|\d{4})\b",
    rf"\b{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b",
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?(?:\s+of)?\s+{_MONTH}\b",
    r"\b(?-i:May|March)\s+\d{1,2}(?:st|nd|rd|th)?\b",
    r"\b(?:born|birthday|bday)\b[^.]{0,20}\b(?:\d{1,2}(?:st|nd|rd|th)?\s+(?:may|march)|(?:may|march)\s+\d{1,2})\b",
    r"\bmaiden name\b",
    r"\bfirst (?:pet|car)\b",
    r"\bchildhood friend\b",
    r"\bfavou?rite teacher\b",
    r"\b(?:street|city|town)\b[^.?!]{0,20}\b(?:grew up|born)\b",
)
_IDENTIFIERS = re.compile("|".join(_PATTERNS), re.IGNORECASE)

_KIN = (
    r"mom|mother|dad|father|parents|wife|husband|spouse|partner|girlfriend|boyfriend"
    r"|kids?|child|children|daughter|son|baby|family|health|money|job|salary|rent"
)
_LIFE_TOPIC = re.compile(
    r"\b(?:illness|surgery|injur\w*|cancer|diagnos\w*|chemo|therapy|pregnan\w*"
    r"|disabilit\w*|caregiv\w*|caring for|divorc\w*|funeral|passed away|grief"
    r"|bereave\w*|death in the family|mortgage|bankrupt\w*|laid off|layoffs?"
    r"|unemployed|job (?:search|hunt)\w*|looking for work|between jobs|medication"
    r"|in the hospital|hospitali[sz]ed|bad knees?|with a cane|flat broke|going broke"
    r"|chronic (?:condition|illness|pain|disease)|student loans?"
    rf"|(?:his|her|my|their)\s+(?:{_KIN}|knees?|doctor)"
    r"|(?:the|a) doctor|doctor'?s (?:appointment|visit)"
    r"|(?:is|was|been|being|got|gets|feels?)\s+(?:really\s+|very\s+)?sick\b(?!\s+of)"
    r"|medical (?:condition|leave|bills?|issues?|problems?|appointments?)"
    r"|(?:has|have|had|got|expecting)\s+(?:a\s+|an\s+|\w+\s+)?"
    r"(?:kids|children|baby|daughter|son|wife|husband|girlfriend|boyfriend)"
    r"|(?:in|deep in|credit card|medical) debt"
    r"|money (?:is tight|trouble|problems|worries)|short on money"
    r"|rent (?:went up|hike|increase)|(?:behind on|late on|afford(?: the)?) rent"
    r"|salary cut"
    r"|(?:about|with|over)\s+(?:(?:his|her|their|my)\s+)?(?:health|finances|money)\b"
    r"|health (?:updates?|issues?|problems?|news|scare|condition)"
    r"|(?:got|get|was|been|being) fired|fired from|lost (?:his|her|my|their) job"
    r"|(?:got|starting|started|landed|has|have)\s+(?:a\s+)?new job)\b",
    re.IGNORECASE,
)

_SPEAKER = re.compile(r"^<[^>\s]+>\s+")


def is_quote(quote: str, lines: Iterable[str]) -> bool:
    """True when `quote` is long enough to be evidence and appears in one of `lines`,
    with or without the `<nick>` a transcript line opens with."""
    folded = casefold(_SPEAKER.sub("", quote.strip()))
    return len(folded) >= MIN_EVIDENCE_CHARS and any(
        folded in casefold(line) for line in lines
    )


def contains_identifier(text: str) -> bool:
    return _IDENTIFIERS.search(text) is not None


def is_life_topic(text: str) -> bool:
    """Health, caregiving, family, money or work status: a life note, never a style note."""
    return _LIFE_TOPIC.search(text) is not None


def usable_notes(
    notes: dict[str, list[dict]], confidence: str, channel: str, is_dm: bool
) -> dict[str, list[dict]]:
    """Channel-scoped style notes always; life notes and moments only for a certain link;
    DMs see all."""

    def visible(kind: str) -> list[dict]:
        return [n for n in notes.get(kind, []) if is_dm or n.get("channel") == channel]

    certain = confidence == "certain"
    return {
        "style": visible("style"),
        "life": visible("life") if certain else [],
        "moments": visible("moments") if certain else [],
    }


def usable_followups(
    items: list[dict], confidence: str, channel: str, is_dm: bool
) -> list[dict]:
    """Follow-ups only for a certain link, in their source channel or a DM."""
    if confidence != "certain":
        return []
    return [f for f in items if is_dm or f["channel"] == channel]


def asked_today(seen: dict, today: str) -> bool:
    return seen.get("asked") == today
