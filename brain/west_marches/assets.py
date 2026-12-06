"""The files under web/, read once from the installed package."""

import re
from functools import cache
from pathlib import Path
from string import Template

ASSETS = Path(__file__).parent / "web"
COLOR_TOKEN = re.compile(r"--sp-([\w-]+): light-dark\((#\w+), (#\w+)\);")


@cache
def text(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


@cache
def template(name: str) -> Template:
    # The file's final newline would otherwise land as a text node inside the page.
    return Template(text(name).rstrip("\n"))


@cache
def palette() -> dict[str, tuple[str, str]]:
    """Each color token of tokens.css as its (light, dark) pair."""
    found = COLOR_TOKEN.findall(text("tokens.css"))
    return {name: (light, dark) for name, light, dark in found}
