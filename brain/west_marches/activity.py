"""The West Marches activity: in-channel `!dnd` commands, GM turns, and upkeep."""

import dataclasses
from collections.abc import Callable

from brain import LOG, identity
from brain.activity import CommandSpec
from brain.commands.registry import CommandError, CommandRegistry
from brain.lines import HUMAN_KINDS, sk_of
from brain.store import Store
from brain.turn.marks import mark_answered
from brain.turn.people import resolve
from brain.turn.session import Heard, Session
from brain.west_marches import expedition, gm, guide, post, table, typed
from brain.west_marches.commands import (
    DND_PREFIX,
    DND_REGISTRY,
    GUEST,
    PLAY,
    register_channel_commands,
    run_dnd,
    typed_as,
)
from brain.west_marches.commands import (
    register_owner_commands as register_campaign_owner_commands,
)
from brain.west_marches.store import campaign_store

OPEN_TO_ANYONE = ("help", "status")
WORD_MAX = 30


def _strip_dnd(text: str) -> str:
    return DND_PREFIX.sub("", text.lstrip(), count=1).strip()


def _is_dnd_command(session: Session, heard: Heard, body: str) -> bool:
    if not body:
        return True
    register_channel_commands()
    head = body.split(None, 1)[0].lower()
    in_play = DND_REGISTRY.sections.get(head) == PLAY
    if in_play and not session.app.config.offline:
        return not _for_the_gm(session, heard, body)
    return head == "help" or DND_REGISTRY.has_noun(head)


def _for_the_gm(session: Session, heard: Heard, body: str) -> bool:
    """True when a party member's line opens like a play command but is free text."""
    campaign = campaign_store(session.store).campaign_at(session.pk)
    exp = gm.active(session.store, campaign) if campaign else None
    sender = _sender_handle(session, heard)
    if exp is None or sender not in exp.party:
        return False
    actors = frozenset((sender,))
    board = table.load(
        session.store, campaign, exp, session.app.rng, session.now, actors
    )
    try:
        typed.parse(board, sender, body)
    except (CommandError, typed.WordsError):
        return True
    return False


def _sender_handle(session: Session, heard: Heard) -> str | None:
    if identity.is_owner(
        heard.event["source"], session.owner, account=heard.event.get("account")
    ):
        return session.owner.handle
    if heard.who.confidence == identity.CERTAIN:
        return heard.who.handle
    return None


def _not_a_command(heard: Heard) -> str:
    word = heard.event["text"].split(None, 1)[0]
    if not all("!" <= c <= "~" for c in word):
        return "that is not a command, and no expedition is running"
    return f'"{word[:WORD_MAX]}" is not a command, and no expedition is running'


def _first_per_sender(session: Session, actions: list[Heard]) -> dict[str, Heard]:
    first: dict[str, Heard] = {}
    for h in actions:
        first.setdefault(session.transport.display_name(h.event["source"]), h)
    return first


def _tell_senders(
    session: Session,
    campaign: str,
    actions: list[Heard],
    refusal: Callable[[Heard], str],
    step: int,
) -> int:
    """Each sender's refusal, led by their nick, then the next step for their own state."""
    for nick, h in _first_per_sender(session, actions).items():
        step = post.say(
            session,
            session.target,
            [
                f"{nick}: {refusal(h)}",
                guide.next_step(
                    session.store,
                    campaign,
                    _sender_handle(session, h),
                    session.app.config.offline,
                ),
            ],
            step,
        )
    return step


def _no_expedition(
    session: Session, campaign: str | None, actions: list[Heard], step: int
) -> int:
    if campaign is None:
        return post.say(
            session, session.target, ["no open campaign in this channel"], step
        )
    return _tell_senders(session, campaign, actions, _not_a_command, step)


register_channel_commands()


class WestMarches:
    commands: tuple[CommandSpec, ...] = (
        CommandSpec(
            (DND_REGISTRY.prefix,),
            summary="West Marches D&D table",
            usage=f"{DND_REGISTRY.prefix} <command|action>",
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
            if _is_dnd_command(session, h, body):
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
        body = body or "status"
        head = body.split(None, 1)[0].lower()
        sender = _sender_handle(session, heard)
        if head not in OPEN_TO_ANYONE and sender is None:
            return post.say(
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
            body,
            sender or GUEST,
            channel_pk=session.pk,
            network=session.network,
            rng=app.rng,
        )
        LOG.info(
            "dnd_cmd noun=%s verb=%s result=%s lines=%d",
            result.noun,
            result.verb,
            "ok" if result.ok else "error",
            len(result.lines),
        )
        if result.posts:
            for reply in result.posts:
                step = post.say(session, reply.target, reply.lines, step)
        else:
            step = post.say(session, session.target, result.lines, step)
        if result.ok and result.noun == "expedition" and result.verb == "start":
            # A lock lost in the scene's model call must not replay the start.
            mark_answered(session, sk_of(heard.event))
            campaign = campaign_store(session.store).campaign_at(session.pk)
            exp = gm.active(session.store, campaign) if campaign else None
            if exp is not None:
                step = gm.open_scene(session, exp, step)
        return step

    def _flush_actions(self, session: Session, actions: list[Heard], step: int) -> int:
        if not actions:
            return step
        campaign = campaign_store(session.store).campaign_at(session.pk)
        exp = gm.active(session.store, campaign) if campaign else None
        if exp is None:
            return _no_expedition(session, campaign, actions, step)
        party_actions = [h for h in actions if _sender_handle(session, h) in exp.party]
        outsiders = [h for h in actions if h not in party_actions]
        step = _tell_senders(
            session,
            campaign,
            outsiders,
            lambda _: f"you are not in expedition {exp.id}",
            step,
        )
        if party_actions:
            step = gm.turn(session, party_actions, step)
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
                post.say(
                    session,
                    session.target,
                    [
                        f"Expedition {exp.id} timed out and returned to {town_name}; "
                        f"{typed_as('status')} shows how it went."
                    ],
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

    def forget(self, store: Store, handle: str) -> list[str]:
        """Deletes the player's characters and scrubs the handle; the others play on,
        and a party the handle was alone in goes home first."""
        gs = campaign_store(store)
        lines: list[str] = []
        with store.transaction():
            for campaign in gs.pc_campaigns(handle):
                name = gs.pc(campaign, handle).get("name", handle)
                for exp in gs.expeditions(campaign).values():
                    if exp.status != expedition.DONE and exp.party == (handle,):
                        if exp.status == expedition.ACTIVE:
                            table.bring_home(store, campaign, exp, store.clock())
                        lines.append(
                            f"ended expedition {exp.id} in {campaign}: nobody else was in it"
                        )
                lines.append(f"deleted character {name} in {campaign}")
            gs.forget_player(handle)
        return lines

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


WEST_MARCHES = WestMarches()
