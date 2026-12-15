"""The pages the local server renders itself: sign-in, status and the one-sentence pages.
Each comes back as (html, the CSP source of its script)."""

from camosur.brain.web import assets, protocol
from camosur.brain.web.components import (
    caption,
    card,
    empty,
    entries,
    esc,
    header,
    inline_source,
    page,
    retry,
    stat,
    stats,
)

TITLE = "camosur status"
COOKIE = "camosur-token"
NOT_PUBLISHED = "The bot has not published a status yet. Reload in a minute."
UNREADABLE = "The status could not be read."
EMPTY_SECTIONS = {"channels": "No channels joined yet."}
NOTHING = "Nothing to report yet."

Page = tuple[str, str]


def _page(title: str, meta: str, cards: str, *scripts: str) -> Page:
    script = "".join(assets.text(name) for name in ("theme.js", *scripts))
    html = page(title, header(title, meta), cards, script=script)
    return html, inline_source(script)


def message_page(title: str, sentence: str) -> Page:
    return _page("camosur", title, card(title, empty(sentence), "card-wide"))


def signin_page() -> Page:
    body = card("Sign in", empty("Signing in."), "card-wide")
    return _page("camosur", "Sign in", body, "signin.js")


def _row(row: dict) -> str:
    value = stats(stat(row["label"], esc(row["value"])))
    return value + caption(row["caption"])


def _section(name: str, section: dict) -> str:
    rows = [_row(row) for row in section["rows"]]
    body = entries(rows) if rows else empty(EMPTY_SECTIONS.get(name, NOTHING))
    return card(section["title"], body)


def _status(cards: str) -> Page:
    return _page(TITLE, "What the bot last reported. Reload for newer figures.", cards)


def status_page(sections: dict | None) -> Page:
    """The published `sections`, None before the first publish."""
    if sections is None:
        return _status(card("Status", empty(NOT_PUBLISHED), "card-wide"))
    shown = protocol.published_sections(sections)
    return _status("".join(_section(*item) for item in shown.items()))


def unreadable_page() -> Page:
    body = empty(UNREADABLE) + retry("/status")
    return _status(card("Status", body, "card-wide"))
