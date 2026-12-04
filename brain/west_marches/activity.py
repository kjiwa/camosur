"""The West Marches activity: in-channel `!dnd` commands, GM turns, and upkeep."""

import dataclasses
import re

from brain import LOG, identity, outbox
from brain.activity import CommandSpec
from brain.commands.registry import CommandRegistry
from brain.lines import HUMAN_KINDS, sk_of
from brain.store import Store
from brain.turn.marks import mark_answered
from brain.turn.people import resolve
from brain.turn.session import Heard, Session
from brain.west_marches import ACTIVITY, expedition, gm, guide, table
from brain.west_marches.commands import (
    DND_REGISTRY,
    register_channel_commands,
    run_dnd,
)
from brain.west_marches.commands import (
    register_owner_commands as register_campaign_owner_commands,
)
from brain.west_marches.store import campaign_store
from shared.events import NOTICE, SAY

COMMAND_STEP = 0.1
DND_PREFIX = re.compile(r"^!dnd(?:\s+|$)", re.IGNORECASE)


def _strip_dnd(text: str) -> str:
    return DND_PREFIX.sub("", text.lstrip(), count=1).strip()


def _is_dnd_command(body: str) -> bool:
    if not body:
        return True
    register_channel_commands()
    head = body.split(None, 1)[0].lower()
    return head == "help" or DND_REGISTRY.has_noun(head)


def _sender_handle(session: Session, heard: Heard) -> str | None:
    if identity.is_owner(
        heard.event["source"], session.owner, account=heard.event.get("account")
    ):
        return session.owner.handle
    if heard.who.confidence == identity.CERTAIN:
        return heard.who.handle
    return None


def _queue_lines(
    session: Session,
    target: str,
    lines: list[str],
    step: int = 0,
    kind: str = SAY,
) -> int:
    if not lines:
        return step
    out = [outbox.Line(kind, text) for text in lines]
    times = [COMMAND_STEP * (step + i) for i in range(len(out))]
    session.store.put_outbox(
        outbox.items(
            session.network, target, out, times, session.now, activity=ACTIVITY
        )
    )
    return step + len(out)


register_channel_commands()


class WestMarches:
    commands: tuple[CommandSpec, ...] = (
        CommandSpec(
            ("!dnd",),
            summary="West Marches D&D table",
            usage="!dnd <command|action>",
            registry=DND_REGISTRY,
        ),
    )

    def claim(self, session: Session, heard: list[Heard]) -> list[Heard]:
        if session.is_dm:
            return []
        return [
            h
            for h in heard
            if h.event["kind"] in HUMAN_KINDS
            and DND_PREFIX.match(h.event.get("text", "").lstrip())
        ]

    def turn(self, session: Session, heard: list[Heard]) -> None:
        if not heard:
            return
        actions: list[Heard] = []
        step = 0
        for h in heard:
            body = _strip_dnd(h.event.get("text", ""))
            if _is_dnd_command(body):
                step = self._flush_actions(session, actions, step)
                if actions:
                    mark_answered(session, sk_of(actions[-1].event))
                    actions = []
                step = self._run_command(session, h, body, step)
                mark_answered(session, sk_of(h.event))
            else:
                actions.append(Heard({**h.event, "text": body}, h.who))
        if actions:
            self._flush_actions(session, actions, step)
            mark_answered(session, sk_of(actions[-1].event))

    def _run_command(self, session: Session, heard: Heard, body: str, step: int) -> int:
        app = session.app
        owner = session.owner
        head = body.split(None, 1)[0].lower() if body else "help"
        sender = _sender_handle(session, heard)
        if head != "help" and sender is None:
            return _queue_lines(
                session,
                session.target,
                [
                    "ask the owner to register your IRC hostmask (person add / mask add) first"
                ],
                step,
            )
        config = dataclasses.replace(app.config, owner_handle=owner.handle)
        aware = session.local.replace(tzinfo=app.config.zone)
        result = run_dnd(
            session.store,
            config,
            aware,
            body or "help",
            sender or "guest",
            channel_pk=session.pk,
            network=session.network,
        )
        LOG.info(
            "dnd_cmd noun=%s verb=%s result=%s lines=%d",
            result.noun,
            result.verb,
            "ok" if result.ok else "error",
            len(result.lines),
        )
        if result.posts:
            for post in result.posts:
                step = _queue_lines(session, post.target, post.lines, step)
        elif head == "help":
            nick = session.transport.display_name(heard.event["source"])
            step = _queue_lines(session, nick, result.lines, step, kind=NOTICE)
        else:
            step = _queue_lines(session, session.target, result.lines, step)
        if result.ok and result.noun == "expedition" and result.verb == "start":
            campaign = campaign_store(session.store).campaign_at(session.pk)
            exp = gm.active(session.store, campaign) if campaign else None
            if exp is not None:
                gm.open_scene(session, exp)
        return step

    def _flush_actions(self, session: Session, actions: list[Heard], step: int) -> int:
        if not actions:
            return step
        campaign = campaign_store(session.store).campaign_at(session.pk)
        exp = gm.active(session.store, campaign) if campaign else None
        if exp is None:
            return _queue_lines(
                session,
                session.target,
                ['no active expedition; "!dnd help" lists commands'],
                step,
            )
        party_actions: list[Heard] = []
        rejected = False
        for h in actions:
            sender = _sender_handle(session, h)
            if sender in exp.party:
                party_actions.append(h)
            elif not rejected:
                rejected = True
                step = _queue_lines(
                    session,
                    session.target,
                    [f"you are not in expedition {exp.id}"],
                    step,
                )
        if party_actions:
            gm.turn(session, party_actions)
        return step

    def holds(self, session: Session) -> bool:
        campaign = campaign_store(session.store).campaign_at(session.pk)
        return campaign is not None and gm.active(session.store, campaign) is not None

    def tick(self, session: Session) -> None:
        gs = campaign_store(session.store)
        campaign = gs.campaign_at(session.pk)
        if campaign is None:
            return
        town_name = gs.campaign(campaign).get("town", "town")
        for exp in gs.expeditions(campaign).values():
            if expedition.timed_out(exp, session.now):
                table.bring_home(
                    session.store, campaign, exp, session.now, author=session.nick
                )
                _queue_lines(
                    session,
                    session.target,
                    [f"Expedition {exp.id} timed out and returned to {town_name}."],
                    0,
                )
        self._play_unanswered(session)

    def _play_unanswered(self, session: Session) -> None:
        heard = [
            Heard(e, resolve(session, e["source"], account=e.get("account")))
            for e in session.recent
            if e["kind"] in HUMAN_KINDS
            and not e.get("self")
            and sk_of(e) > session.answered
            and DND_PREFIX.match(e.get("text", "").lstrip())
        ]
        if heard:
            self.turn(session, heard)

    def forget(self, store: Store, handle: str) -> None:
        """Deletes the player's characters and scrubs the handle; the others play on,
        and a party the handle was alone in goes home first."""
        gs = campaign_store(store)
        with store.transaction():
            for campaign in gs.pc_campaigns(handle):
                for exp in gs.expeditions(campaign).values():
                    if exp.status == expedition.ACTIVE and exp.party == (handle,):
                        table.bring_home(store, campaign, exp, store.clock())
            gs.forget_player(handle)

    def channel_note(self, session: Session) -> str:
        if session.is_dm:
            return ""
        gs = campaign_store(session.store)
        campaign = gs.campaign_at(session.pk)
        if not campaign or gm.active(session.store, campaign) is not None:
            return ""
        meta = gs.campaign(campaign)
        return guide.table_note(campaign, meta.get("town", "town"), session.nick)

    def register_owner_commands(self, registry: CommandRegistry) -> None:
        register_campaign_owner_commands(registry)

    def channel_summary(
        self, item: dict, config: dataclasses.InitVar | object = None
    ) -> str:
        return f"campaign {item['campaign']}" if item.get("campaign") else "no campaign"

    def status_summary(self, item: dict) -> str:
        return f"campaign {item.get('campaign') or 'none'}"

    def publish_maps(self, app, state: dict[str, str]) -> None:
        from brain.west_marches import maps

        maps.publish_all(app, state)


def _party_action_lines(session: Session, heard: list[Heard]) -> list[Heard]:
    """Unanswered `!dnd <action>` lines from certain identities in the active party."""
    campaign = campaign_store(session.store).campaign_at(session.pk)
    exp = gm.active(session.store, campaign) if campaign else None
    if exp is None:
        return []
    actions = []
    for h in heard:
        body = _strip_dnd(h.event.get("text", ""))
        if _is_dnd_command(body):
            continue
        if h.who.confidence == identity.CERTAIN and h.who.handle in exp.party:
            actions.append(Heard({**h.event, "text": body}, h.who))
    return actions


WEST_MARCHES = WestMarches()
