"""The page pieces every surface is built from: page, header, card, stat row, entries,
caption, empty state, retry, code."""

from html import escape

from camosur.brain.web import assets
from camosur.brain.web.protocol import script_source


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


def header(title: str, meta: str) -> str:
    return fill("head.html", title=esc(title), meta=esc(meta), toggle=theme_toggle())


def caption(sentence: str) -> str:
    return fill("caption.html", sentence=esc(sentence))


def retry(href: str) -> str:
    return fill("retry.html", href=esc(href))


def page(
    title: str,
    head: str,
    cards: str,
    *,
    script: str,
    style: str = "",
    sprite: str = "",
    foot: str = "",
) -> str:
    """An HTML5 page with the shared CSS, its own `style` and `script` inlined."""
    theme_light, theme_dark = assets.palette()["surface"]
    document = fill(
        "page.html",
        theme_light=theme_light,
        theme_dark=theme_dark,
        title=esc(title),
        style=assets.text("tokens.css") + assets.text("base.css") + style,
        sprite=sprite,
        head=head,
        cards=cards,
        foot=foot,
        script=script,
    )
    return f"{document}\n"


def inline_source(script: str) -> str:
    """The CSP source of the `script` that `page` inlines."""
    # page.html breaks the line after <script>.
    return script_source(f"\n{script}")
