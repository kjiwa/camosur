"""One call a night imagines what happened in the persona's life lately."""

from collections.abc import Collection
from datetime import date

from camosur.brain import biography, budget, context, llm
from camosur.brain.app import App
from camosur.brain.lines import local_time
from camosur.brain.reflect import LOG, log_drop, write
from camosur.brain.reflect.revise import parse_object, sanitize_note
from camosur.brain.timers import reflection_slot

ROUTE = "reflection"
MAX_NEW = 2  # the cap on new follow-ups in reflect/revise.py

PROMPT = """\
You keep the everyday life of {nick}, a chat persona, moving. Given who {nick} is and what {nick} has already told people, give at most two small things that happened to {nick} in the last day or are going on these days, fitting the persona and contradicting none of it. Ordinary: an errand, a meal, something that broke, the weather getting in the way. A hard day is allowed. Each is one line under 120 characters, third person without a subject ("repainted the shed door"), naming no real person and no date. Nothing about chatting online, or about being an AI, a bot or a program. Most nights nothing worth telling happened: return an empty list.

Reply with JSON only: {"lately": ["..."]}"""


def imagine(app: App) -> None:
    """Keeps the night's `lately` facts once. A failure is logged and fails nothing else."""
    try:
        detail = _night(app)
    except Exception as error:  # noqa: BLE001 - the night's reflection stands without it
        LOG.error("lately error=%s", type(error).__name__)
        return
    if detail:
        LOG.info("lately %s", detail)


def _night(app: App) -> str | None:
    """What to log, or None when the night is already done."""
    if app.config.offline:
        return "skipped=offline"
    store = app.store
    local = local_time(app.config, store.clock())
    at = app.config.reflection.at_time
    night = reflection_slot(local.replace(tzinfo=None), at=at).date().isoformat()
    if store.runtime().get("lately_night") == night:
        return None
    read = store.facts()
    result = _ask(app, read, local.date())
    if result is None:
        return "skipped=budget"
    data = parse_object(result.text)
    if data is None:
        return "parse=error"
    proposals = _screened(data.get("lately"), _room_nicks(app))
    with store.transaction():
        if store.runtime().get("lately_night") == night:
            return None
        admission, _ = write.admit_facts(store, read, proposals, local.date(), "")
        store.update_runtime({"lately_night": night})
    return f"kept={len(admission.add)}"


def _ask(app: App, facts: list[biography.Fact], today: date) -> llm.Reply | None:
    store = app.store
    local = local_time(app.config, store.clock())
    meter = budget.Meter(store, local, app.config.budget, app.spend_today)
    system, messages = _prompt(app, facts, today)
    return budget.call(
        meter, app.config.routes[ROUTE], system, messages, llm.TEMPERATURE
    )


def _prompt(
    app: App, facts: list[biography.Fact], today: date
) -> tuple[str, list[dict]]:
    persona = app.persona
    about, lately = biography.usable(facts, today.isoformat())
    told = [f"- {f.kind}, {f.said}: {f.text}" for f in (*about, *lately)]
    sections = [
        f"Today is {today:%A}, {today.isoformat()}.",
        "Background:\n" + persona.background,
        "Interests:\n" + "\n".join(f"- {i}" for i in persona.interests),
        *(["Already told:\n" + "\n".join(told)] if told else []),
    ]
    return context.named(PROMPT, persona.name), [
        {"role": "user", "content": "\n\n".join(sections)}
    ]


def _room_nicks(app: App) -> set[str]:
    store = app.store
    pks = store.channel_pks(app.config.networks)
    return {nick for pk in pks for nick in store.members(pk)} - {app.persona.name}


def _screened(items, room_nicks: Collection[str]) -> tuple[biography.Proposal, ...]:
    kept: list[biography.Proposal] = []
    for item in items if isinstance(items, list) else []:
        reason = _reason(item, room_nicks, len(kept))
        if reason:
            log_drop("fact", reason)
        else:
            kept.append(_proposal(item))
    return tuple(kept)


def _proposal(text: str) -> biography.Proposal:
    return biography.Proposal(biography.LATELY, sanitize_note(text), biography.LIVED)


def _reason(item, room_nicks: Collection[str], kept: int) -> str | None:
    if not isinstance(item, str):
        return "invalid"
    reason = biography.screen(_proposal(item), (), room_nicks)
    return reason or ("cap" if kept >= MAX_NEW else None)
