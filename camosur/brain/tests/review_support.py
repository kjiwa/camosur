from camosur.brain.review.detect import Window
from camosur.brain.rhythm import Rhythm
from camosur.shared.keys import event_sk, iso

EPOCH = 1_800_000_000.0
CHANNEL = "CHAN#efnet##lobby"
BOT = "camosur"
ADA = "ada!a@host"
BOB = "bob!b@host"
GRACE = "grace!g@host"
CHANCE_ACTIONS = ("other", "engaged", "unprompted")
RHYTHM = Rhythm(settle=20, settle_cap=45, thread=840, thread_lines=14)


def say(at, source, text, **fields):
    return {
        "pk": CHANNEL,
        "sk": event_sk(EPOCH + at, int(at * 10)),
        "kind": "say",
        "source": source,
        "text": text,
        **fields,
    }


def own(at, text, **fields):
    return say(at, f"{BOT}!c@host", text, self=True, **fields)


def turn(at, anchor, action="unprompted", said=1, **fields):
    """A stored turn made `at` seconds in, that heard up to the event `anchor`."""
    return {
        "pk": CHANNEL,
        "sk": f"TURN#{iso(EPOCH + at)}",
        "kind": "channel",
        "heard": 1,
        "addressed": 0,
        "others": 0,
        "action": action,
        **({} if said is None else {"said": said}),
        "anchor_sk": anchor["sk"],
        **({"chance": 0.3} if action in CHANCE_ACTIONS else {}),
        **fields,
    }


def window(events, turns=(), channel="#lobby", network="efnet"):
    return Window(
        network,
        channel,
        list(events),
        list(turns),
        (BOT,),
        RHYTHM,
        lambda nick, sk: False,
    )


def finding(property, status, at, channel="#lobby", **fields):
    """A judged finding `at` seconds in, as the artifact writes it."""
    sk = event_sk(EPOCH + at, int(at * 10))
    return {
        "property": property,
        "network": "efnet",
        "channel": channel,
        "anchor_sk": sk,
        "note": "about",
        "events": [say(at - 5, ADA, "so then"), own(at, "haha")],
        "after": [],
        "verdict": "yes" if status == "slip" else "unsure",
        "reason": "r",
        "evidence_sk": sk,
        "status": status,
        **fields,
    }


def document(findings, run="2026-12-14", bot_lines=None, **fields):
    """A judged artifact of `findings`; each slip finding gets a named case."""
    cases = []
    for item in findings:
        if item["status"] == "slip":
            item["case"] = f"review-{run}-{len(cases) + 1}"
            cases.append({"name": item["case"], "transcript": [], "routes": ["banter"]})
    return {
        "schema": 1,
        "run": run,
        "window": {"since": "2026-12-13T12:00:00.000Z", "until": "2026-12-14T12:00:00.000Z"},
        "channels": {"efnet/#lobby": {"bot_lines": 41 if bot_lines is None else bot_lines}},
        "findings": findings,
        "cases": cases,
        **fields,
    }  # fmt: skip
