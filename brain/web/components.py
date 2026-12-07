"""The page pieces every surface is built from: card, stat row, entries, empty state, code."""

from html import escape

from brain.web import assets


def fill(name: str, /, **values: object) -> str:
    return assets.template(name).substitute(values)


def esc(text: object) -> str:
    return escape(str(text))


def code(command: str) -> str:
    return fill("code.html", command=esc(command))


def empty(sentence: str) -> str:
    return fill("empty.html", sentence=esc(sentence))


def stat(label: str, value: str, wide: bool = False) -> str:
    name = "stat-wide.html" if wide else "stat.html"
    return fill(name, label=esc(label), value=value)


def stats(*items: str) -> str:
    return fill("stats.html", items="".join(items))


def entry(item: str) -> str:
    return fill("entry.html", item=item)


def entries(items: list[str]) -> str:
    return fill("entries.html", rows="".join(entry(item) for item in items))


def card(title: str, body: str, classes: str = "") -> str:
    slug = "card-" + title.lower().replace(" ", "-")
    return fill(
        "card.html", classes=classes, slug=esc(slug), title=esc(title), body=body
    )


def theme_toggle() -> str:
    return fill("theme-toggle.html")
