"""The files of a web directory, read once from the installed package."""

import re
from functools import cache
from pathlib import Path
from string import Template

COLOR_TOKEN = re.compile(r"--sp-([\w-]+): light-dark\((#\w+), (#\w+)\);")


class Folder:
    # Folders live for the process, so caching on self leaks nothing.
    def __init__(self, path: Path) -> None:
        self.path = path

    @cache  # noqa: B019
    def text(self, name: str) -> str:
        return (self.path / name).read_text(encoding="utf-8")

    @cache  # noqa: B019
    def template(self, name: str) -> Template:
        # The file's final newline would otherwise land as a text node inside the page.
        return Template(self.text(name).rstrip("\n"))


SHARED = Folder(Path(__file__).parent / "files")
ASSETS = SHARED.path
text = SHARED.text
template = SHARED.template


@cache
def palette() -> dict[str, tuple[str, str]]:
    """Each color token of tokens.css as its (light, dark) pair."""
    found = COLOR_TOKEN.findall(text("tokens.css"))
    return {name: (light, dark) for name, light, dark in found}
