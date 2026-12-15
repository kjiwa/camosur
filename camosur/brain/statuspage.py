"""The status page's five sections, built from the store and published as JSON.

Sections carry counts, states and times only: never message text, nicks, masks or
person keys.
"""

import re
from collections import Counter
from datetime import datetime

from camosur.brain import activities, budget
from camosur.brain.config import Config
from camosur.brain.lines import HUMAN_KINDS, epoch_of, local_time
from camosur.brain.store import Store
from camosur.brain.store.channels import RECENT_EVENTS
from camosur.brain.transport import fold as casefold
from camosur.shared.keys import chan_pk, iso

ACTIVITY_DAYS = 7
WAITING = "waiting for its owner"
_OPENER_OF = {")": "(", "]": "["}
_ADDRESS = re.compile(
    r"\S*@\S+|\b(?:\d{1,3}\.){3}\d{1,3}\b|\b[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}\b",
    re.IGNORECASE,
)


def build(
    store: Store, config: Config, now: float, started: float | None = None
) -> dict[str, dict]:
    local = local_time(config, now)
    return {
        "presence": presence(store, config, now, local),
        "release": release(config, now if started is None else started),
        "spend": spend(store, config, local),
        "channels": channels(store, config),
        "activity": activity(store, config, now),
    }


def release(config: Config, started: float) -> dict:
    return {
        "title": "Release",
        "rows": [
            {
                "label": "Version",
                "value": config.version,
                "caption": "Installed camosur package",
            },
            _time_row(
                "Running since",
                local_time(config, started),
                "When the brain process started",
            ),
        ],
    }


def document(sections: dict[str, dict], config: Config, now: float) -> dict:
    """The published JSON: `sections` with an Updated row on presence."""
    updated = _time_row(
        "Updated", local_time(config, now), "When these figures last changed"
    )
    presence = sections["presence"]
    stamped = {**presence, "rows": [*presence["rows"], updated]}
    return {"as_of": iso(now), "sections": {**sections, "presence": stamped}}


def _clock(local: datetime) -> str:
    return f"{local:%Y-%m-%d %H:%M}"


def _time_row(label: str, moment: datetime, caption: str) -> dict:
    return {"label": label, "value": _clock(moment), "caption": caption}


def _stored_row(label: str, stored: str, caption: str) -> dict:
    return _time_row(label, datetime.fromisoformat(stored), caption)


def presence(store: Store, config: Config, now: float, local: datetime) -> dict:
    section = {"title": "Presence", "rows": []}
    for act in activities.activities():
        hook = getattr(act, "presence_section", None)
        if hook:
            section = hook(store, config, now, local)
            break
    links = [_link_row(store, config, name) for name in config.networks]
    rows = [*section["rows"], *(row for row in links if row)]
    return {**section, "rows": rows}


def _closing_reason(error: str) -> str:
    """The last bracketed group of a `Closing Link:` line, else the whole error."""
    text = error.strip()
    opener = _OPENER_OF.get(text[-1:])
    if not text.lower().startswith("closing link:") or opener is None:
        return error
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        depth += (text[index] == text[-1]) - (text[index] == opener)
        if depth == 0:
            return text[index + 1 : -1]
    return error


def _public_reason(error: str) -> str:
    """The error as published: the closing reason with masks and addresses removed."""
    return _ADDRESS.sub("(address)", _closing_reason(error))


def _link_row(store: Store, config: Config, network: str) -> dict | None:
    link = store.link(network)
    if not link:
        return None
    label = f"{network} link" if len(config.networks) > 1 else "Link"
    caption = f"Connection to the {network} server"
    if link["connected"]:
        return {"label": label, "value": "connected", "caption": caption}
    since = _clock(
        local_time(config, datetime.fromisoformat(link["since"]).timestamp())
    )
    if link["error"]:
        caption += f'; last error: "{_public_reason(link["error"])}"'
    return {
        "label": label,
        "value": f"disconnected since {since}",
        "caption": caption,
    }


def _share(spent: float, cap: float) -> str:
    return f" ({spent / cap:.0%})" if cap else ""


def spend(store: Store, config: Config, local: datetime) -> dict:
    caps = config.budget
    day_usd, month_usd = store.spend(local.date().isoformat(), f"{local:%Y-%m}")
    return {
        "title": "Spend",
        "rows": [
            {
                "label": "Today",
                "value": f"${day_usd:.4f} of ${caps.usd_per_day:.2f}{_share(day_usd, caps.usd_per_day)}",
                "caption": "Model spend since local midnight against the daily cap",
            },
            {
                "label": "Month",
                "value": f"${month_usd:.4f} of ${caps.usd_per_month:.2f}{_share(month_usd, caps.usd_per_month)}",
                "caption": "Model spend this calendar month against the monthly cap",
            },
            {
                "label": "State",
                "value": budget.status(store, local, caps),
                "caption": "; ".join(
                    f"{name}: {meaning}"
                    for name, meaning in budget.STATE_MEANINGS.items()
                ),
            },
        ],
    }


def _newest(events: list[dict], self_line: bool, config: Config) -> str:
    """The local time of the newest line, `events` newest first."""
    for event in events:
        if event["kind"] in HUMAN_KINDS and bool(event.get("self")) == self_line:
            return _clock(local_time(config, epoch_of(event["sk"])))
    return "none recent"


def _channel_value(item: dict, config: Config | None = None) -> str:
    for act in activities.activities():
        hook = getattr(act, "channel_value", None)
        if hook:
            return hook(item, config)
    return ""


def _status_summaries(item: dict) -> list[str]:
    parts = []
    for activity in activities.activities():
        hook = getattr(activity, "status_summary", None)
        if hook and (summary := hook(item)):
            parts.append(summary)
    return parts


def _channel_row(
    store: Store, config: Config, item: dict, multi: bool, waiting: frozenset[str]
) -> dict:
    pk = chan_pk(item["network"], casefold(item["name"]))
    events = store.recent_events(pk, "")[::-1]
    label = f"{item['network']} / {item['name']}" if multi else item["name"]
    details = [WAITING] if casefold(item["name"]) in waiting else []
    details.extend(_status_summaries(item))
    details.extend(
        [
            f"last heard {_newest(events, False, config)}",
            f"last said {_newest(events, True, config)}",
            f"line times are local, within the newest {RECENT_EVENTS} events",
        ]
    )
    return {
        "label": label,
        "value": _channel_value(item, config),
        "caption": "; ".join(details),
    }


def channels(store: Store, config: Config) -> dict:
    joined = sorted(
        store.joined_items(config.networks),
        key=lambda i: (i["network"], casefold(i["name"])),
    )
    multi = len(config.networks) > 1
    waiting = {name: store.waiting(name) for name in config.networks}
    rows = [
        _channel_row(store, config, item, multi, waiting[item["network"]])
        for item in joined
    ]
    return {"title": "Channels", "rows": rows}


def activity(store: Store, config: Config, now: float) -> dict:
    since = iso(now - ACTIVITY_DAYS * 86400)
    commands = Counter(store.ctcp_commands(since, config.networks))
    window = f"in the last {ACTIVITY_DAYS} days"
    rows = [
        {
            "label": "CTCP requests",
            "value": str(commands.total()),
            "caption": f"Requests from other clients {window}",
        }
    ]
    for command, count in sorted(commands.items(), key=lambda c: (-c[1], c[0])):
        rows.append(
            {
                "label": f"CTCP {command}",
                "value": str(count),
                "caption": f"Requests of this kind {window}",
            }
        )
    rows.append(
        {
            "label": "Dropped drafts",
            "value": str(store.dropped_count(since)),
            "caption": f"Replies the guard dropped {window}; none were sent",
        }
    )
    return {"title": "Activity", "rows": rows}
