"""Chat, the activity that takes every line: banter in the room and in DMs."""

from datetime import datetime
from typing import TYPE_CHECKING

from camosur.brain.activity import CommandSpec
from camosur.brain.app import App
from camosur.brain.chat import chattiness, presence
from camosur.brain.chat.attendance import advance_presence
from camosur.brain.chat.chattiness import channel_level
from camosur.brain.chat.policy import backlog, respond
from camosur.brain.chat.store import chat_store
from camosur.brain.chat.upkeep import tick
from camosur.brain.config import Config
from camosur.brain.lines import HUMAN_KINDS, is_ignored_command
from camosur.brain.store import Store
from camosur.brain.store.people import APPRAISAL_PREFIX
from camosur.brain.turn.session import Heard, Session, budget_status

if TYPE_CHECKING:
    from camosur.brain.commands.registry import CommandRegistry, Context


def _clock(local: datetime) -> str:
    return f"{local:%Y-%m-%d %H:%M}"


def _time_row(label: str, moment: datetime, caption: str) -> dict:
    return {"label": label, "value": _clock(moment), "caption": caption}


def _stored_row(label: str, stored: str, caption: str) -> dict:
    return _time_row(label, datetime.fromisoformat(stored), caption)


def _single_presence_rows(
    store: Store, config: Config, network: str, local: datetime, zone_name: str | None
) -> list[dict]:
    state = store.presence(network)
    here = presence.is_here(state, local)
    rows = [
        {
            "label": "State",
            "value": "here" if here else "away",
            "caption": f"Whether the bot is in a session now; times on this page are local, {zone_name}",
        }
    ]
    if here:
        rows.append(
            _stored_row("Session ends", state["until"], "When the current session ends")
        )
        if state.get("window_end"):
            rows.append(
                _stored_row(
                    "Window ends",
                    state["window_end"],
                    "When the schedule window closes",
                )
            )
    rested = state.get("rested_until", "")
    if rested and local < datetime.fromisoformat(rested):
        rows.append(
            _stored_row("Resting until", rested, "Earliest a new session can begin")
        )
    upcoming = (
        None if here else chat_store(store).week(config.zone, network).next_start(local)
    )
    if upcoming:
        rows.append(
            _time_row("Next window", upcoming, "When the next schedule window opens")
        )
    return rows


def _network_presence_row(
    store: Store, config: Config, network: str, local: datetime, zone_name: str | None
) -> dict:
    state = store.presence(network)
    here = presence.is_here(state, local)
    parts: list[str] = []
    if here:
        value = f"here until {_clock(datetime.fromisoformat(state['until']))}"
        if state.get("window_end"):
            parts.append(
                f"window ends {_clock(datetime.fromisoformat(state['window_end']))}"
            )
    else:
        value = "away"
        rested = state.get("rested_until", "")
        if rested and local < datetime.fromisoformat(rested):
            parts.append(f"resting until {_clock(datetime.fromisoformat(rested))}")
        upcoming = chat_store(store).week(config.zone, network).next_start(local)
        if upcoming:
            parts.append(f"next window {_clock(upcoming)}")
    parts.append(f"local time, {zone_name}")
    return {"label": network, "value": value, "caption": "; ".join(parts)}


class Chat:
    commands: tuple[CommandSpec, ...] = ()

    def claim(self, session: Session, heard: list[Heard]) -> list[Heard]:
        return [
            h
            for h in heard
            if not (
                h.event["kind"] in HUMAN_KINDS
                and is_ignored_command(h.event.get("text", ""), session.ignore_prefixes)
            )
        ]

    def turn(self, session: Session, heard: list[Heard]) -> None:
        respond(session, heard)

    def holds(self, session: Session) -> bool:
        if session.app.config.offline:
            return False
        return budget_status(session) != "hard" and bool(backlog(session))

    def tick(self, session: Session) -> None:
        tick(session)

    def forget(self, store: Store, handle: str) -> list[str]:
        keys = [
            {"pk": i["pk"], "sk": i["sk"]}
            for i in store.person_items(handle)
            if i["sk"] == "NOTES"
            or i["sk"].startswith(("FOLLOWUP#", "STATS#", APPRAISAL_PREFIX))
        ]
        store.delete_items(keys)
        return []

    def channel_note(self, session: Session) -> str:
        return ""

    def register_owner_commands(self, registry: "CommandRegistry") -> None:
        from camosur.brain.chat.commands import (
            register_owner_commands as register_chat_owner_commands,
        )

        register_chat_owner_commands(registry)

    def pre_tick(self, app: App, pks: list[str]) -> None:
        advance_presence(app, pks, self.holds)

    def status_lines(self, ctx: "Context") -> list[str]:
        from camosur.brain.chat.commands.presence import show

        return show(ctx, None)

    def presence_section(
        self, store: Store, config: Config, now: float, local: datetime
    ) -> dict:
        zone_name = datetime.fromtimestamp(now, config.zone).tzname()
        if len(config.networks) <= 1:
            rows = _single_presence_rows(
                store, config, config.default_network, local, zone_name
            )
        else:
            rows = [
                _network_presence_row(store, config, net, local, zone_name)
                for net in config.networks
            ]
        return {"title": "Presence", "rows": rows}

    def channel_summary(self, item: dict, config: Config | None = None) -> str:
        parts = [f"chattiness {chattiness.label(channel_level(item, config))}"]
        if item.get("pinned"):
            parts.append("pinned")
        if "calendars" in item:
            parts.append(f"calendars {','.join(item['calendars']) or 'none'}")
        if item.get("timezone"):
            parts.append(f"timezone {item['timezone']}")
        return ", ".join(parts)

    def channel_value(self, item: dict, config: Config | None = None) -> str:
        level = min(max(channel_level(item, config), 0), chattiness.MAX)
        return (
            f"chattiness {level} of {chattiness.MAX} ({chattiness.level(level).name})"
        )


CHAT = Chat()
