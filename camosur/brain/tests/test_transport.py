# ruff: noqa: F401, F811
import ast
from dataclasses import dataclass
from pathlib import Path

from camosur.brain.commands.parse import channel
from camosur.brain.commands.registry import Context
from camosur.brain.config import Owner
from camosur.brain.links import Links
from camosur.brain.tests.commands_support import CONFIG
from camosur.brain.tests.test_handler import PK, app, feed, here, outbox
from camosur.brain.transport import IRC, display_name, fold
from camosur.brain.turn.owner import run_commands
from camosur.brain.turn.people import observe
from camosur.brain.turn.session import open_session
from camosur.shared.events import NOTICE, SAY
from camosur.shared.keys import priv_pk


@dataclass(frozen=True)
class StubTransport:
    channel_rule: str = "use a Slack channel name"
    owner_reply_kind: str = SAY
    max_message_bytes: int = 4000
    supports_action: bool = False

    def fold(self, value: str, mapping: str = "rfc1459") -> str:
        return value.lower()

    def display_name(self, source: str) -> str:
        return source

    def matches_identity(self, pattern: str, source: str) -> bool:
        return pattern.lower() == source.lower()

    def is_owner(self, source: str, owner: Owner, account: str | None = None) -> bool:
        return source in owner.masks

    def guest_id(self, source: str) -> str:
        return source.lower()

    def claim_pattern(self, source: str) -> str:
        return source

    def valid_channel(self, raw: str) -> bool:
        return raw.startswith("C") and len(raw) > 1


def test_irc_profile_behaviors():
    assert fold("Alice[Away]") == "alice{away}"
    assert display_name("Alice!~a@host") == "Alice"
    assert IRC.valid_channel("#lobby")
    assert not IRC.valid_channel("lobby")
    assert IRC.owner_reply_kind == NOTICE
    assert IRC.claim_pattern("Alice!~a@192.0.2.10") == "*!*a@192.0.2.*"
    assert IRC.matches_identity("*!*a@192.0.2.*", "Alice!~a@192.0.2.10")


def test_non_irc_transport_profile_drives_channel_validation_and_owner_reply(
    app, here, feed, db, store
):
    stub = StubTransport()
    ctx = Context(store, CONFIG, None, Links(None), "erin", transport=stub)
    assert channel(ctx, "C12345") == "C12345"

    dm_pk = priv_pk("efnet", "erin")
    line = feed.line(dm_pk, "erin!~erin@2001:db8:754:3c00::1", "status")
    session = open_session(app, dm_pk, 3600, 50)
    session.transport = stub
    heard = observe(session, [line])
    run_commands(session, heard)
    sent = outbox(db)
    assert sent
    assert all(item["kind"] == SAY for item in sent)


def test_only_transport_module_imports_camosur_irc_in_brain():
    brain_root = Path(__file__).resolve().parents[1]
    offenders: list[str] = []
    for path in sorted(brain_root.rglob("*.py")):
        rel = path.relative_to(brain_root)
        if rel.parts[0] == "tests" or rel.as_posix() == "transport.py":
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name.startswith("camosur.irc") for alias in node.names):
                    offenders.append(rel.as_posix())
            elif isinstance(node, ast.ImportFrom):
                if node.module and node.module.startswith("camosur.irc"):
                    offenders.append(rel.as_posix())
    assert offenders == []


def test_only_west_marches_package_imports_brain_west_marches_in_brain():
    brain_root = Path(__file__).resolve().parents[1]
    offenders: list[str] = []
    for path in sorted(brain_root.rglob("*.py")):
        rel = path.relative_to(brain_root)
        if rel.parts[0] in ("west_marches", "tests", "evals"):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(
                    alias.name == "camosur.brain.west_marches"
                    or alias.name.startswith("camosur.brain.west_marches.")
                    for alias in node.names
                ):
                    offenders.append(rel.as_posix())
            elif isinstance(node, ast.ImportFrom):
                if node.module and (
                    node.module == "camosur.brain.west_marches"
                    or node.module.startswith("camosur.brain.west_marches.")
                ):
                    offenders.append(rel.as_posix())
    assert offenders == []
