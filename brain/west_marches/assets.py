"""The files under web/, read once from the installed package."""

from functools import cache
from pathlib import Path
from string import Template

ASSETS = Path(__file__).parent / "web"


@cache
def text(name: str) -> str:
    return (ASSETS / name).read_text(encoding="utf-8")


@cache
def template(name: str) -> Template:
    # The file's final newline would otherwise land as a text node inside the page.
    return Template(text(name).rstrip("\n"))
