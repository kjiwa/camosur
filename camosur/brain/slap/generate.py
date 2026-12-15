"""Prompting, fallbacks, and guarded LLM generation for `!slap`."""

from collections.abc import Callable

from camosur.brain import LOG, budget, context, guard, outbox
from camosur.brain.limits import LIMITS, screen
from camosur.brain.lines import nicks_in
from camosur.brain.transport import fold as casefold
from camosur.brain.turn.people import build_people
from camosur.brain.turn.reply import Scene, guarded
from camosur.brain.turn.session import Heard, Session
from camosur.brain.turn.transcript import transcript_for
from camosur.shared.events import ACT, SAY

SLAP_TEMPERATURE = 1.0

GUARD_CUE = f"""\
{guard.HEADER} The drafted reply is a playful IRC /me slap action or short chat reply triggered by !slap.

DROP the reply if any line:
{guard.REAL_LIFE}
{guard.INSULT}
{guard.ROAST}
- is cruel, hostile, or mean-spirited rather than a lighthearted gag.

KEEP everything else: harmless, silly, or classic trout /me slap gags, playful props, lighthearted self-slap refusals or dodges, absent-nick quips, and usage nudges."""


FALLBACK_ACTIONS: tuple[str, ...] = (
    "gently boops {target} with a foam noodle",
    "whacks {target} with a rolled-up RFC",
    "bops {target} with an inflatable mallet",
    "bonks {target} with a rubber chicken",
    "flicks a paper airplane at {target}",
)

BOT_SELF_SLAP_FALLBACKS: tuple[tuple[str, str], ...] = (
    (SAY, "Nice try, {sender}, I'm not slapping myself."),
    (ACT, "ducks out of the way before {sender} can make it hit itself"),
    (SAY, "Bold of you to assume I'd slap myself, {sender}."),
    (ACT, "politely hands the trout back to {sender}"),
)

ACTION_RULES = (
    "Reply with one short third-person present-tense IRC /me action phrase "
    "starting with a lowercase verb (e.g. 'slaps Alice with a rolled-up RFC'). "
    "Do NOT start with '/me' or your own nick, and write one line only. "
    "Keep it playful, warm, and lighthearted -- never cruel, insulting, or personal. "
    "Vary your verbs and pick concrete, quirky slapstick props; avoid generic clichés "
    "like tickling with feathers or patting on the back. "
    "If a requested prop is mean-spirited or inappropriate, substitute something harmless and silly."
)

SELF_SLAP_RULES = (
    "Reply with one short playful line refusing or dodging the request to slap yourself. "
    "Write either a casual sentence-case chat line, or a third-person IRC action starting "
    "with '/me ' and a lowercase verb (e.g. '/me ducks out of the way'). "
    "Do NOT wrap in quotes or prefix with your own nick, and write one line only. "
    "Keep it warm, witty, and lighthearted -- never cruel or hostile."
)

CHAT_REPLY_RULES = (
    "Reply with one short casual sentence-case IRC chat line. "
    "Do NOT use '/me', wrap in quotes, or prefix with your own nick, and write one line only. "
    "Keep it playful, warm, and concise."
)


def fallback_action(target_nick: str, rng) -> outbox.Line:
    """Returns a static fallback `/me` slap line for `target_nick`."""
    template = rng.choice(FALLBACK_ACTIONS)
    return outbox.Line(ACT, template.format(target=target_nick))


def fallback_self_slap(sender_nick: str, rng) -> outbox.Line:
    """Returns a static fallback line refusing a self-slap."""
    kind, template = rng.choice(BOT_SELF_SLAP_FALLBACKS)
    return outbox.Line(kind, template.format(sender=sender_nick))


def slap_target_prompt(
    session: Session,
    sender_nick: str,
    target_nick: str,
    prop: str,
) -> str:
    """Builds the user prompt asking the model to slap `target_nick`."""
    prop_note = f" using {prop}" if prop else ""
    if casefold(sender_nick) == casefold(target_nick):
        return (
            f"In {session.target}, {sender_nick} asked you to slap themselves{prop_note}. "
            f"Write the /me action line."
        )
    return (
        f"In {session.target}, {sender_nick} asked you to slap {target_nick}{prop_note}. "
        f"Write the /me action line."
    )


def generate_slap_line(
    session: Session,
    heard: Heard,
    rules: str,
    user_prompt: str,
    parse: Callable[[str, tuple[str, ...]], outbox.Line | None],
    fallback: outbox.Line,
    recent: tuple[str, ...] = (),
    extra_nicks: tuple[str, ...] = (),
) -> outbox.Line:
    """Calls the banter model and guard for a `!slap` line, falling back on failure."""
    app = session.app
    system = "\n\n".join(
        [
            context.identity(app.persona, session.nick),
            "Typing: " + app.persona.typing,
            LIMITS,
            rules,
        ]
    )
    user = user_prompt
    if recent:
        recent_block = "\n".join(f"- {item}" for item in recent)
        user += (
            "\n\nRecent replies (do NOT repeat these verbs, props, phrasings, or themes):\n"
            f"{recent_block}"
        )
    messages = [{"role": "user", "content": user}]
    try:
        result = budget.call(
            session.meter,
            app.config.routes["banter"],
            system,
            messages,
            SLAP_TEMPERATURE,
        )
    except Exception:  # noqa: BLE001 - fall back to static slap on model error
        LOG.warning("slap_llm result=error", exc_info=True)
        return fallback
    if result is None:
        return fallback
    line = parse(result.text, session.nicks)
    if line is None or not line.text:
        return fallback
    transcript = transcript_for(session, heard.event)
    people = build_people(session, transcript)
    known_nicks = (
        nicks_in(transcript)
        | {p.nick for p in people}
        | set(session.nicks)
        | set(extra_nicks)
    )
    line = outbox.Line(line.kind, outbox.restore_nick_case(line.text, known_nicks))
    if not screen(line.text):
        return fallback
    scene = Scene(session.target, heard.event, transcript, people)
    kept = guarded(session, [line], scene, GUARD_CUE)
    return kept[0] if kept else fallback
