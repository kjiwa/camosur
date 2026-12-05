"""Owner DM commands and one-time claim bootstrap."""

import dataclasses
import re

from brain import LOG, commands, identity, outbox
from brain.lines import sk_of
from brain.outbox import COMMAND_STEP
from brain.turn.marks import mark_answered
from brain.turn.session import Heard, Session
from shared.events import SAY

CLAIM_FAIL_COOLDOWN = 60.0
HANDLE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
_claim_failures: dict[tuple[str, str], float] = {}


def reset_claim_limits() -> None:
    """Clears failed claim rate-limit state (for tests)."""
    _claim_failures.clear()


def run_commands(session: Session, heard: list[Heard]) -> tuple[list[Heard], str]:
    """Runs owner-mask DM lines as commands; ignores non-owner DMs.

    Private messages (DM pks) are strictly owner-only (plus the one-time `claim`
    bootstrap when unowned). Non-owner DM lines are marked answered and never reach
    chat or reflection.
    """
    if not session.is_dm:
        return heard, ""
    answered = session.answered
    steps = 0
    for h in heard:
        sk = sk_of(h.event)
        if sk <= answered:
            continue
        if _is_claim(session, h):
            steps = _run_claim(session, h, steps)
        elif _is_owner_command(session, h):
            steps = run_command(session, h, steps)
        mark_answered(session, sk)
    return [], ""


def _is_claim(session: Session, heard: Heard) -> bool:
    if heard.event["kind"] != SAY:
        return False
    if (
        session.owner.masks
        or session.owner.accounts
        or not session.runtime.get("claim_hash")
    ):
        return False
    parts = heard.event["text"].strip().split(None, 1)
    return bool(parts) and parts[0].lower() == "claim"


def _run_claim(session: Session, heard: Heard, steps: int) -> int:
    source = heard.event["source"]
    nick = session.transport.display_name(source)
    parts = heard.event["text"].strip().split(None, 1)
    code = parts[1].strip() if len(parts) > 1 else ""
    if identity.verify_claim_code(code, session.runtime["claim_hash"]):
        raw_handle = nick.lower()
        handle = raw_handle if HANDLE_RE.fullmatch(raw_handle) else "owner"
        acct = str(heard.event.get("account") or "").strip()
        if acct and acct != "*":
            auth_updates: dict = {"owner_accounts": [acct]}
            scope = f"account {acct}"
        else:
            mask = identity.claim_mask(source)
            auth_updates = {"owner_masks": [mask]}
            scope = mask
        session.store.update_auth(session.network, auth_updates)
        session.store.update_runtime({"owner_handle": handle}, remove=("claim_hash",))
        session.runtime = session.store.runtime()
        session.auth = session.store.auth(session.network)
        reply = (
            f'claimed owner as {session.owner.handle} ({scope}); "help" lists commands'
        )
        LOG.info("owner claimed handle=%s", session.owner.handle)
    else:
        key = (session.network, session.transport.fold(nick))
        last_fail = _claim_failures.get(key)
        if last_fail is not None and session.now - last_fail < CLAIM_FAIL_COOLDOWN:
            LOG.info("owner claim result=rate_limited")
            return steps
        _claim_failures[key] = session.now
        reply = "invalid claim code"
        LOG.info("owner claim result=invalid")
    session.store.put_outbox(
        outbox.items(
            session.network,
            nick,
            [outbox.Line(session.transport.owner_reply_kind, reply)],
            [COMMAND_STEP * steps],
            session.now,
        )
    )
    return steps + 1


def _is_owner_command(session: Session, heard: Heard) -> bool:
    return heard.event["kind"] == SAY and identity.is_owner(
        heard.event["source"],
        session.owner,
        account=heard.event.get("account"),
    )


def run_command(session: Session, heard: Heard, steps: int) -> int:
    """Queues the reply as NOTICEs, one per line, ordered after `steps` earlier lines."""
    app = session.app
    owner = session.owner
    config = dataclasses.replace(app.config, owner_handle=owner.handle)
    event = heard.event
    aware = session.local.replace(tzinfo=app.config.zone)
    nick = session.transport.display_name(event["source"])
    result = commands.run(
        session.store,
        config,
        aware,
        event["text"],
        owner.handle,
        network=session.network,
    )
    LOG.info(
        "owner noun=%s verb=%s result=%s lines=%d",
        result.noun,
        result.verb,
        "ok" if result.ok else "error",
        len(result.lines),
    )
    lines = [
        outbox.Line(session.transport.owner_reply_kind, text) for text in result.lines
    ]
    times = [COMMAND_STEP * (steps + i) for i in range(len(lines))]
    session.store.put_outbox(
        outbox.items(session.network, nick, lines, times, session.now)
    )
    for post in result.posts:
        post_lines = [outbox.Line(SAY, text) for text in post.lines]
        post_times = outbox.delays("", post_lines, app.rng, outbox.CHAT_PACE)
        session.store.put_outbox(
            outbox.items(
                post.network or session.network,
                post.target,
                post_lines,
                post_times,
                session.now,
                activity=post.activity,
            )
        )
    return steps + len(lines)
