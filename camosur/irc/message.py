"""IRC protocol helpers: parsing, building, case mapping, CTCP, nick choice."""

from collections.abc import Sequence
from dataclasses import dataclass, field

_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_LOWER = "abcdefghijklmnopqrstuvwxyz"
_CASE_TABLES = {
    "ascii": str.maketrans(_UPPER, _LOWER),
    "strict-rfc1459": str.maketrans(_UPPER + "[]\\", _LOWER + "{}|"),
    "rfc1459": str.maketrans(_UPPER + "[]\\~", _LOWER + "{}|^"),
}
_FORBIDDEN = "\r\n\0"
_UNSAFE_TEXT = _FORBIDDEN + "\x01"
_TAG_UNESCAPE = {":": ";", "s": " ", "\\": "\\", "r": "\r", "n": "\n"}


def nick_of(source: str) -> str:
    """The nick of nick!user@host; text without a "!" is returned whole."""
    return source.split("!", 1)[0]


@dataclass(frozen=True)
class Message:
    command: str
    params: tuple[str, ...] = ()
    prefix: str = ""
    tags: dict[str, str] = field(default_factory=dict)

    @property
    def nick(self) -> str:
        return nick_of(self.prefix).split("@", 1)[0]

    @property
    def has_host(self) -> bool:
        return "!" in self.prefix

    @property
    def account(self) -> str:
        value = self.tags.get("account", "")
        return "" if value == "*" else value


def _unescape_tag_value(value: str) -> str:
    if "\\" not in value:
        return value
    out: list[str] = []
    i = 0
    length = len(value)
    while i < length:
        ch = value[i]
        if ch == "\\":
            i += 1
            if i < length:
                out.append(_TAG_UNESCAPE.get(value[i], value[i]))
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _parse_tags(raw: str) -> dict[str, str]:
    tags: dict[str, str] = {}
    for entry in raw.split(";"):
        if not entry:
            continue
        key, sep, value = entry.partition("=")
        if key:
            tags[key] = _unescape_tag_value(value) if sep else ""
    return tags


def parse(line: str) -> Message:
    line = line.rstrip("\r\n")
    tags: dict[str, str] = {}
    if line.startswith("@"):
        raw_tags, _, rest = line[1:].partition(" ")
        tags = _parse_tags(raw_tags)
        line = rest.lstrip(" ")
    prefix = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
        line = line.lstrip(" ")
    head, has_trailing, trailing = line.partition(" :")
    words = head.split()
    if not words:
        return Message("", tags=tags)
    params = [*words[1:], trailing] if has_trailing else words[1:]
    return Message(words[0].upper(), tuple(params), prefix, tags=tags)


def build(command: str, *params: str) -> str:
    """Raises ValueError for anything that could smuggle a second command."""
    if not command or " " in command or command.startswith(":"):
        raise ValueError("invalid IRC command")
    for param in (command, *params):
        if any(ch in param for ch in _FORBIDDEN):
            raise ValueError("control character in IRC parameter")
    for param in params[:-1]:
        if not param or " " in param or param.startswith(":"):
            raise ValueError("only the last IRC parameter may be free text")
    if not params:
        return command
    *middle, last = params
    if not last or " " in last or last.startswith(":"):
        last = ":" + last
    return " ".join([command, *middle, last])


def casefold(text: str, mapping: str = "rfc1459") -> str:
    return text.translate(_CASE_TABLES.get(mapping, _CASE_TABLES["rfc1459"]))


def ctcp(text: str) -> tuple[str, str] | None:
    """Returns (COMMAND, argument) for a CTCP payload, else None."""
    if len(text) < 2 or not text.startswith("\x01"):
        return None
    command, _, argument = text[1:].removesuffix("\x01").partition(" ")
    return command.upper(), argument


def clean(text: str) -> str:
    """Drops characters that end a line or start CTCP."""
    return "".join(ch for ch in text if ch not in _UNSAFE_TEXT)


def split(text: str, max_bytes: int = 400) -> list[str]:
    """Breaks text into chunks of at most max_bytes UTF-8 bytes, at spaces."""
    chunks = []
    text = text.strip()
    while len(text.encode()) > max_bytes:
        cut = _fit(text, max_bytes)
        space = text.rfind(" ", 1, cut + 1)
        if space > 0:
            cut = space
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        chunks.append(text)
    return chunks


def _fit(text: str, max_bytes: int) -> int:
    size = 0
    for index, ch in enumerate(text):
        size += len(ch.encode())
        if size > max_bytes:
            return index
    return len(text)


def next_nick(
    nicks: Sequence[str],
    tried: set[str],
    nicklen: int | None = None,
    *,
    casemapping: str = "rfc1459",
) -> str | None:
    """First configured nick not yet tried, then nicks[0] with a numeric suffix."""
    for nick in nicks:
        candidate = nick if nicklen is None else nick[:nicklen]
        if casefold(candidate, casemapping) not in tried:
            return candidate
    base = nicks[0] if nicklen is None else nicks[0][: max(0, nicklen - 2)]
    for number in range(1, 100):
        candidate = f"{base}{number:02d}"
        if casefold(candidate, casemapping) not in tried:
            return candidate
    return None
