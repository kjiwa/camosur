"""The files under web/, read once from the installed package."""

from pathlib import Path

from camosur.brain.web.assets import Folder

WEB = Folder(Path(__file__).parent / "web")
ASSETS = WEB.path
text = WEB.text
template = WEB.template
