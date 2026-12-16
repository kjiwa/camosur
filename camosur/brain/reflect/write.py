"""Writing a night's result: stats, notes and follow-ups."""

import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from camosur.brain import identity
from camosur.brain.lines import epoch_of, local_time, spoken_from
from camosur.brain.reflect import stats
from camosur.brain.reflect.model import Followup, Night, Revised, Revision, Speaker
from camosur.brain.reflect.revise import MAX_LIFE_TOTAL
from camosur.brain.rhythm import Rhythm, rhythm_of
from camosur.brain.transport import fold as casefold
from camosur.shared.keys import GUEST_PREFIX, PRIV_PREFIX

GUEST_SECONDS = 30 * 86400
FOLLOWUP_GRACE_DAYS = 7
STATS_SOURCE = "stats"
ALL_DUE = "9999-12-31"


def own_style(notes: dict[str, list[dict]]) -> list[dict]:
    return [n for n in notes["style"] if n.get("source") != STATS_SOURCE]


def channel_followups(night: Night, handle: str) -> list[dict]:
    """The person's stored follow-ups raised in the night's channel."""
    return [
        f
        for f in night.app.store.followups(handle, ALL_DUE)
        if f.get("channel") == night.channel
    ]


def untouched(night: Night) -> list[Speaker]:
    """The speakers whose masks, notes and follow-ups are still as the night read them.
    An owner command that ran during the model call wins over the revision, which was
    built from the older snapshot."""
    masks, _ = identity.known_people(night.app, night.network)
    return [s for s in night.speakers if not _touched(night, s, masks)]


def _touched(night: Night, speaker: Speaker, masks: dict[str, list[str]]) -> bool:
    removed = speaker.handle in night.masks and speaker.handle not in masks
    certain = speaker.person.confidence == identity.CERTAIN
    followups = channel_followups(night, speaker.handle) if certain else []
    return (
        removed
        or night.app.store.notes(speaker.handle) != speaker.notes
        or followups != speaker.followups
    )


def write_stats(night: Night) -> dict[str, str | None]:
    """Stores each certain person's daily counts; returns their 14-day summaries."""
    store = night.app.store
    nicks = {
        s.handle: s.person.nick
        for s in night.speakers
        if s.person.confidence == identity.CERTAIN
    }
    bot_nicks = night.nicks
    rhythm = rhythm_of(store.pk_state(night.pk))

    def resolve(prefix: str) -> str | None:
        if "!" not in prefix:
            return None
        handle = night.resolve(prefix).handle
        return handle if handle in nicks else None

    for day, lines in _by_day(night).items():
        for handle in nicks:
            _add_day_stats(night, handle, day, lines, resolve, nicks, bot_nicks, rhythm)
    since = (night.today - timedelta(days=stats.WINDOW_DAYS - 1)).isoformat()
    return {h: stats.summary(store.stats(h, since, pk=night.pk)) for h in nicks}


def _add_day_stats(
    night: Night,
    handle: str,
    day: str,
    lines: list[dict],
    resolve: Callable[[str], str | None],
    nicks: dict[str, str],
    bot_nicks: tuple[str, ...],
    rhythm: Rhythm,
) -> None:
    """Adds `lines` to the stored day. `through` skips lines a failed earlier run counted."""
    store = night.app.store
    stored = store.stats_item(handle, day, night.pk)
    fresh = [e for e in lines if e["sk"] > stored.get("through", "")]
    counts_ = (
        stats.day(
            fresh,
            resolve,
            nicks,
            spoken_from(lambda: store.first_lines(night.pk)),
            bot_nicks=bot_nicks,
            rhythm=rhythm,
        )[handle]
        if fresh
        else None
    )
    if counts_ and counts_["lines"]:
        store.put_stats(
            handle,
            day,
            night.pk,
            {**_merged(stored, counts_), "through": fresh[-1]["sk"]},
        )


def _merged(stored: dict, counts_: stats.Counts) -> stats.Counts:
    merged = {f: int(stored.get(f, 0)) + counts_[f] for f in stats.FIELDS}
    merged["longest_run"] = max(
        int(stored.get("longest_run", 0)), counts_["longest_run"]
    )
    return merged


def _by_day(night: Night) -> dict[str, list[dict]]:
    days = defaultdict(list)
    for event in night.chat_lines or night.lines:
        local = local_time(night.app.config, epoch_of(event["sk"]))
        days[local.date().isoformat()].append(event)
    return days


def write_notes(
    night: Night, revision: Revision, summaries: dict[str, str | None]
) -> None:
    for speaker in night.speakers:
        revised = revision.people.get(speaker.person.nick)
        write_person(night, speaker, revised, summaries.get(speaker.handle))
        if revised and speaker.person.confidence == identity.CERTAIN:
            sync_followups(night, speaker, revised.followups)
    if (
        revision.room_note is not None
        and not night.pk.startswith(PRIV_PREFIX)
        and revision.room_note != night.room_note
    ):
        night.app.store.put_room_note(
            night.pk, revision.room_note, night.today.isoformat()
        )


def write_person(
    night: Night, speaker: Speaker, revised: Revised | None, summary: str | None
) -> None:
    today = night.today.isoformat()
    other_style = [
        n
        for n in _other_channels(speaker.notes["style"], night.channel)
        if not (n.get("source") == STATS_SOURCE and not n.get("channel"))
    ]
    channel_style = _in_channel(own_style(speaker.notes), night.channel)
    life = speaker.notes["life"]
    if revised:
        channel_style = _rebuild(revised.style, channel_style, today, night.channel)
        if speaker.person.confidence == identity.CERTAIN:
            life = _other_channels(life, night.channel) + _rebuild(
                revised.life, _in_channel(life, night.channel), today, night.channel
            )
    if summary:
        channel_style = channel_style + [
            {
                "text": summary,
                "date": today,
                "source": STATS_SOURCE,
                "channel": night.channel,
            }
        ]
    style = other_style + channel_style
    notes = {"life": cap_life(life), "style": style}
    if notes != speaker.notes:
        guest = speaker.handle.startswith(GUEST_PREFIX)
        expires = int(night.app.store.clock()) + GUEST_SECONDS if guest else None
        night.app.store.put_notes(speaker.handle, notes, expires)


def cap_life(notes: list[dict]) -> list[dict]:
    """At most MAX_LIFE_TOTAL notes across channels: the newest by date, in stored order."""
    if len(notes) <= MAX_LIFE_TOTAL:
        return notes
    newest = sorted(range(len(notes)), key=lambda i: (notes[i]["date"], i))
    keep = set(newest[-MAX_LIFE_TOTAL:])
    return [n for i, n in enumerate(notes) if i in keep]


def _in_channel(notes: list[dict], channel: str) -> list[dict]:
    return [n for n in notes if n.get("channel") == channel]


def _other_channels(notes: list[dict], channel: str) -> list[dict]:
    return [n for n in notes if n.get("channel") != channel]


def _rebuild(
    texts: list[str], current: list[dict], today: str, channel: str
) -> list[dict]:
    """Notes for `texts`; an unchanged text keeps its stored date and channel."""
    stored = {casefold(n["text"]): n for n in current}
    return [
        stored.get(casefold(t)) or {"text": t, "date": today, "channel": channel}
        for t in texts
    ]


def sync_followups(night: Night, speaker: Speaker, revised: list[Followup]) -> None:
    store = night.app.store
    wanted = {casefold(f.text) for f in revised}
    stored = {casefold(f["text"]) for f in speaker.followups}
    store.delete_items(
        [
            {"pk": f["pk"], "sk": f["sk"]}
            for f in speaker.followups
            if casefold(f["text"]) not in wanted
        ]
    )
    for followup in revised:
        if casefold(followup.text) not in stored:
            store.put_followup(
                speaker.handle,
                followup.due,
                uuid.uuid4().hex[:8],
                {
                    "text": followup.text,
                    "channel": night.channel,
                    "expires": _expires(night, followup.due),
                },
            )


def _expires(night: Night, due: str) -> int:
    end = date.fromisoformat(due) + timedelta(days=FOLLOWUP_GRACE_DAYS)
    zone = night.app.config.zone
    return int(datetime.combine(end, time(), zone).timestamp())
