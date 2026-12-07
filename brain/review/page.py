"""The review page: one self-contained HTML file built from the last runs' artifacts."""

import base64
import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from brain.lines import epoch_of
from brain.review import assets
from brain.review.calibrate import CHECK, SLIP, agreement
from brain.review.properties import LABELS
from brain.transport import display_name
from brain.web import assets as web
from brain.web.components import card, empty, entries, stat, stats, theme_toggle
from brain.web.components import esc as _e
from brain.web.components import fill as _web_fill

MAX_SLIPS = 20
MAX_MOVES = 10
EXCERPT_BEFORE = 5
EXCERPT_AFTER = 3
SPARK_WIDTH, SPARK_HEIGHT, SPARK_PAD = 120, 32, 3
BAND_HEIGHT = 10
BAND_ROOM = 1.25  # empty track past the larger of the band's top and camosur's share
MARK_WIDTH = 1.5
PER_LINES = "per 100 of my lines"


@dataclass(frozen=True)
class Live:
    """What the brain knows now and the artifacts cannot: its flags, so each finding's
    number and the owner's answer, and the owner's answers the judge is scored on."""

    flags: list[dict]
    answers: list[dict]
    trust: float


@dataclass(frozen=True)
class Line:
    nick: str
    text: str
    flagged: bool


@dataclass(frozen=True)
class Slip:
    run: str
    label: str
    channel: str
    network: str
    when: str
    anchor_sk: str
    lines: tuple
    reason: str


@dataclass(frozen=True)
class Check:
    number: int
    status: str
    slip: Slip


@dataclass(frozen=True)
class Share:
    bot: float
    median: float
    low: float
    high: float
    people: int


@dataclass(frozen=True)
class Channel:
    network: str
    name: str
    bot_lines: int
    slips: int
    checks: int
    share: Share | None


@dataclass(frozen=True)
class Move:
    run: str
    channel: str
    step: int
    reason: str


@dataclass(frozen=True)
class Run:
    run: str
    since: str
    until: str
    channels: tuple
    rates: dict
    slips: tuple
    checks: tuple
    moves: tuple
    agreement: dict | None


def _fill(name: str, /, **values: object) -> str:
    return assets.template(name).substitute(values)


def _quoted(text: object) -> str:
    return _e(f'"{text}"')


def _clock(stamp: str) -> str:
    return f"{stamp[:10]} {stamp[11:16]} UTC"


def _share(raw: dict | None) -> Share | None:
    if not raw:
        return None
    return Share(
        float(raw["bot"]),
        float(raw["median"]),
        float(raw["low"]),
        float(raw["high"]),
        int(raw["people"]),
    )


def _line(event: dict, anchor_sk: str) -> Line:
    return Line(
        display_name(event["source"]), str(event["text"]), event["sk"] == anchor_sk
    )


def _excerpt(finding: dict) -> tuple:
    before = finding["events"][-EXCERPT_BEFORE:]
    after = finding.get("after", ())[:EXCERPT_AFTER]
    return tuple(
        _line(e, finding["anchor_sk"]) for e in (*before, *after) if "text" in e
    )


def _slip(run: str, finding: dict) -> Slip:
    moment = datetime.fromtimestamp(epoch_of(finding["anchor_sk"]), UTC)
    return Slip(
        run,
        LABELS.get(finding["property"], finding["property"]),
        finding["channel"],
        finding["network"],
        f"{moment:%Y-%m-%d %H:%M} UTC",
        finding["anchor_sk"],
        _excerpt(finding),
        str(finding.get("reason", "")),
    )


def _count(findings: list[dict], key: str, status: str) -> int:
    return sum(
        1
        for f in findings
        if f.get("status") == status and f"{f['network']}/{f['channel']}" == key
    )


def _channel(key: str, raw: dict, findings: list[dict]) -> Channel:
    network, _, name = key.partition("/")
    return Channel(
        network,
        name,
        int(raw["bot_lines"]),
        _count(findings, key, SLIP),
        _count(findings, key, "check"),
        _share(raw.get("share")),
    )


def _move(run: str, proposal: dict) -> Move:
    return Move(
        run,
        proposal["channel"],
        int(proposal["step"]),
        str(proposal["reason"]),
    )


def _overlay(run: str, findings: list[dict], live: Live) -> list[dict]:
    """The findings with the status and number the brain gives them now. A check the brain
    never imported has no number and is left out."""
    flags = {
        key: f
        for f in live.flags
        if None not in (key := (f.get("run"), f.get("anchor_sk"), f.get("property")))
    }
    shown = []
    for f in findings:
        flag = flags.get((run, f["anchor_sk"], f["property"]))
        asked = f.get("status") == CHECK
        if asked and flag is None:
            continue
        status = flag["status"] if asked else f.get("status")
        shown.append(
            {**f, "status": status, "asked": asked, "number": flag and flag["id"]}
        )
    return shown


def _agreement(document: dict, live: Live) -> dict | None:
    if not document.get("agreement"):
        return None
    return {
        name: agreement(name, live.answers, live.trust)._asdict()
        for name in document["agreement"]
    }


def _parse(document: dict, live: Live) -> Run:
    run = str(document["run"])
    findings = _overlay(run, list(document.get("findings") or ()), live)
    window = document["window"]
    return Run(
        run,
        str(window["since"]),
        str(window["until"]),
        tuple(_channel(k, v, findings) for k, v in document["channels"].items()),
        {str(k): float(v) for k, v in (document.get("rates") or {}).items()},
        tuple(_slip(run, f) for f in findings if f.get("status") == SLIP),
        tuple(
            Check(f["number"], f["status"], _slip(run, f))
            for f in findings
            if f["asked"]
        ),
        tuple(_move(run, p) for p in document.get("proposals") or ()),
        _agreement(document, live),
    )


def _readable(documents: list[dict], live: Live) -> list[Run]:
    runs = []
    for document in documents:
        try:
            runs.append(_parse(document, live))
        except (KeyError, TypeError, ValueError, AttributeError, IndexError):
            continue
    return runs


def _runs_noun(count: int) -> str:
    return "run" if count == 1 else "runs"


def _pct(value: float) -> str:
    return f"{value:.0%}"


def _scope(run: Run) -> str:
    return f"{run.run}, covering {_clock(run.since)} to {_clock(run.until)}"


def _today_one(channel: Channel, judged: bool) -> str:
    unjudged = "not judged"
    facts = stats(
        stat("My lines in the run window", str(channel.bot_lines)),
        stat(
            "Slips saved in the run window", str(channel.slips) if judged else unjudged
        ),
        stat(
            "Checks still open from this run",
            str(channel.checks) if judged else unjudged,
        ),
    )
    return _fill(
        "today-one.html",
        channel=_e(channel.name),
        network=_e(channel.network),
        stats=facts,
    )


def _today(newest: Run) -> str:
    judged = newest.agreement is not None
    caption = (
        f"Newest run, {_scope(newest)}. Every count is for that window only, "
        "one channel at a time."
    )
    body = f'<p class="caption">{_e(caption)}</p>' + entries(
        [_today_one(c, judged) for c in newest.channels]
    )
    return card("Today", body, "card-wide")


def _trend_names(runs: list[Run]) -> list[str]:
    seen = {name for run in runs for name in run.rates}
    return [name for name in LABELS if name in seen]


def _points(values: list[float]) -> list[tuple[float, float]]:
    top = max(values) or 1.0
    span = SPARK_HEIGHT - 2 * SPARK_PAD
    count = len(values)
    return [
        (
            SPARK_WIDTH * i / (count - 1) if count > 1 else SPARK_WIDTH / 2,
            SPARK_PAD + span * (1 - v / top),
        )
        for i, v in enumerate(values)
    ]


def _marks(values: list[float]) -> str:
    points = _points(values)
    base = SPARK_HEIGHT - SPARK_PAD
    line = f'<line x1="0" y1="{base}" x2="{SPARK_WIDTH}" y2="{base}"/>'
    if len(points) == 1:  # one run: a flat line at its level
        points = [(0.0, points[0][1]), (float(SPARK_WIDTH), points[0][1])]
    joined = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    return f'{line}<polyline points="{joined}"/>'


def _spark(label: str, values: list[float], first: str, last: str) -> str:
    alt = (
        f"{label}: {len(values)} {_runs_noun(len(values))} from {first} to {last}, "
        f"latest {values[-1]:.2f}, highest {max(values):.2f} {PER_LINES}"
    )
    return _fill(
        "spark.html",
        width=SPARK_WIDTH,
        height=SPARK_HEIGHT,
        alt=_e(alt),
        marks=_marks(values),
    )


def _trend_one(name: str, runs: list[Run]) -> str:
    seen = [r for r in runs if name in r.rates]
    values = [r.rates[name] for r in seen]
    caption = (
        f"Moments flagged {PER_LINES} in each run, before the judge rules; "
        f"one point per run, {seen[0].run} to {seen[-1].run}."
    )
    return _fill(
        "trend-one.html",
        label=_e(LABELS[name]),
        stats=stats(stat("Latest run", f"{values[-1]:.2f} {PER_LINES}")),
        spark=_spark(LABELS[name], values, seen[0].run, seen[-1].run),
        caption=_e(caption),
    )


def _cell(run: Run, name: str) -> str:
    return f"<td>{run.rates[name]:.2f}</td>" if name in run.rates else "<td>n/a</td>"


def _trend_table(names: list[str], runs: list[Run]) -> str:
    head = "<th>Run</th>" + "".join(f"<th>{_e(LABELS[n])}</th>" for n in names)
    rows = "".join(
        f'<tr><th scope="row">{_e(r.run)}</th>{"".join(_cell(r, n) for n in names)}</tr>'
        for r in reversed(runs)
    )
    caption = f"Moments flagged {PER_LINES}, newest run first."
    return _fill("trend-table.html", caption=_e(caption), head=head, rows=rows)


def _trend(runs: list[Run]) -> str:
    names = _trend_names(runs)
    if not names:
        return card("Trend", empty("No rates have been measured yet."), "card-wide")
    caption = (
        f"The last {len(runs)} {_runs_noun(len(runs))}, "
        "each rate over that run's own window."
    )
    body = f'<p class="caption">{_e(caption)}</p>'
    body += entries([_trend_one(n, runs) for n in names])
    return card("Trend", body + _trend_table(names, runs), "card-wide")


def _band(share: Share, name: str) -> str:
    top = max(share.high, share.bot, 0.01) * BAND_ROOM
    low, high = share.low / top * 100, share.high / top * 100
    mark = min(max(share.bot / top * 100 - MARK_WIDTH / 2, 0), 100 - MARK_WIDTH)
    alt = (
        f'In "{name}" my share is {_pct(share.bot)}; the typical band runs from '
        f"{_pct(share.low)} to {_pct(share.high)}"
    )
    return _fill(
        "band.html",
        height=BAND_HEIGHT,
        mid=BAND_HEIGHT / 2,
        inner=BAND_HEIGHT - 2,
        low=f"{low:.1f}",
        span=f"{max(high - low, 0.5):.1f}",
        mark=f"{mark:.1f}",
        mark_width=MARK_WIDTH,
        alt=_e(alt),
    )


def _share_one(channel: Channel) -> str:
    share = channel.share
    facts = stats(
        stat("My share of lines, 7 days", _pct(share.bot)),
        stat("A typical person, 7 days", _pct(share.median)),
        stat(
            "Typical band, 7 days",
            f"{_pct(share.low)} to {_pct(share.high)}",
        ),
        stat("People who spoke, 7 days", str(share.people)),
    )
    return _fill(
        "today-one.html",
        channel=_e(channel.name),
        network=_e(channel.network),
        stats=facts + _band(share, channel.name),
    )


def _step(step: int) -> str:
    return "one step down" if step < 0 else "one step up"


def _move_one(move: Move) -> str:
    return _fill(
        "move.html",
        channel=_e(move.channel),
        direction=_step(move.step),
        run=_e(move.run),
        reason=_e(move.reason),
    )


def _moves(runs: list[Run]) -> str:
    moves = [m for r in reversed(runs) for m in r.moves][:MAX_MOVES]
    if not moves:
        return empty("No chattiness moves were proposed in these runs.")
    caption = (
        "Each run proposes at most one step per channel, newest first. The bot applies it "
        "within the owner's bounds, once a day, and skips pinned channels."
    )
    return f'<p class="caption">{_e(caption)}</p>' + entries(
        [_move_one(m) for m in moves]
    )


def _thermostat(runs: list[Run]) -> str:
    newest = runs[-1]
    measured = [c for c in newest.channels if c.share]
    caption = (
        f"Newest run, {_scope(newest)}. Shares are of chat lines in the 7 days before "
        "it. The typical person is the median of the people who spoke; the band is "
        "their middle half, drawn as the outlined box, with my share as the filled mark."
    )
    shares = (
        entries([_share_one(c) for c in measured])
        if measured
        else empty("No channel has a share to compare yet.")
    )
    body = f'<p class="caption">{_e(caption)}</p>{shares}'
    body += '<h3 class="subhead">Proposed moves</h3>' + _moves(runs)
    return card("Thermostat", body, "card-wide")


def _excerpt_line(line: Line) -> str:
    flag = ' <span class="flag-note">(the line flagged)</span>' if line.flagged else ""
    return _fill(
        "excerpt-line.html",
        classes=' class="flagged"' if line.flagged else "",
        nick=_quoted(line.nick),
        text=_quoted(line.text),
        flag=flag,
    )


def _slip_one(slip: Slip) -> str:
    facts = stats(
        stat("Channel", f"{_e(slip.channel)} on {_e(slip.network)}"),
        stat("When", _e(slip.when)),
        stat("Run", _e(slip.run)),
    )
    reason = ""
    if slip.reason:
        reason = f"<p>The judge said: {_e(f'{chr(34)}{slip.reason}{chr(34)}')}</p>"
    return _fill(
        "slip.html",
        label=_e(slip.label),
        stats=facts,
        lines="".join(_excerpt_line(line) for line in slip.lines),
        reason=reason,
    )


def _answer(status: str) -> str:
    return "You said yes: saved as a slip." if status == SLIP else "You said no."


def _check_one(check: Check) -> str:
    open_ = check.status == CHECK
    actions = (
        _fill("check-actions.html", number=check.number)
        if open_
        else _fill("check-answered.html", answer=_e(_answer(check.status)))
    )
    return _fill(
        "check.html",
        number=check.number,
        body=_slip_one(check.slip),
        actions=actions,
    )


def _checks(runs: list[Run]) -> str:
    every = sorted((c for r in runs for c in r.checks), key=lambda c: c.number)
    newest = {c.number for c in runs[-1].checks}
    shown = [c for c in every if c.status == CHECK or c.number in newest]
    waiting = sum(c.status == CHECK for c in shown)
    if not shown:
        body = empty("No checks are waiting.")
    else:
        caption = (
            f"{waiting} of {len(shown)} checks are open, oldest first, from the last "
            f"{len(runs)} {_runs_noun(len(runs))}. Yes saves the moment as a slip; no "
            "dismisses it. Each answer counts on the Judge card."
        )
        body = f'<p class="caption">{_e(caption)}</p>' + entries(
            [_check_one(c) for c in shown]
        )
        if not waiting:
            body += empty("No checks are waiting.")
    run = _e(runs[-1].run)
    return card("Checks", f'<div data-run="{run}">{body}</div>', "card-wide")


def _slips(runs: list[Run]) -> str:
    every = sorted(
        (s for r in runs for s in r.slips),
        key=lambda s: (s.run, s.anchor_sk),
        reverse=True,
    )
    if not every:
        return card(
            "Slips", empty("No slips have been saved in these runs."), "card-wide"
        )
    shown = every[:MAX_SLIPS]
    caption = (
        f"{len(shown)} of {len(every)} slips saved across the last {len(runs)} "
        f"{_runs_noun(len(runs))}, newest first. Times are UTC; the excerpt is the "
        "lines around the flagged one."
    )
    body = f'<p class="caption">{_e(caption)}</p>' + entries(
        [_slip_one(s) for s in shown]
    )
    return card("Slips", body, "card-wide")


def _judge_one(name: str, raw: dict) -> str:
    rate = raw.get("rate")
    facts = stats(
        stat("Owner answers counted", str(raw["answers"])),
        stat("Agreed with the owner", str(raw["agree"])),
        stat("Agreement", "no answers yet" if rate is None else _pct(rate)),
        stat("Saves its own slips", "yes" if raw.get("trusted") else "not yet"),
    )
    return _fill("judge-one.html", label=_e(LABELS.get(name, name)), stats=facts)


def _judge(newest: Run) -> str:
    if not newest.agreement:
        body = empty("The judge did not rule in this run.")
        return card("Judge", body, "card-wide")
    caption = (
        f"As of the newest run, {newest.run}: your latest 20 yes and no answers to "
        "checks for each property, against what the judge ruled."
    )
    body = f'<p class="caption">{_e(caption)}</p>' + entries(
        [_judge_one(n, a) for n, a in newest.agreement.items()]
    )
    return card("Judge", body, "card-wide")


def _models() -> str:
    sentence = "No model replays yet. Each candidate model's score will be listed here."
    return card("Models", empty(sentence), "card-wide")


def _foot(count: int, skipped: int) -> str:
    line = f"Built from {count} {_runs_noun(count)}."
    if skipped:
        verb = "was" if skipped == 1 else "were"
        line += (
            f" {skipped} {_runs_noun(skipped)} could not be read and {verb} skipped."
        )
    return _fill("foot.html", line=_e(line))


def _head(newest: Run | None) -> str:
    meta = (
        f"Newest run: {_scope(newest)}." if newest else "Nothing has been measured yet."
    )
    return _fill("head.html", meta=_e(meta), toggle=theme_toggle())


def _cards(runs: list[Run]) -> str:
    if not runs:
        return card("Today", empty("No review has run yet."), "card-wide")
    return "".join(
        (
            _checks(runs),
            _today(runs[-1]),
            _trend(runs),
            _thermostat(runs),
            _slips(runs),
            _judge(runs[-1]),
            _models(),
        )
    )


def _script_hashes(html: str) -> tuple[str, ...]:
    """The CSP source of each inline script, as the browser hashes its text."""
    return tuple(
        "'sha256-"
        + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        + "'"
        for body in re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
    )


def render_page(
    documents: list[dict], unreadable: int, live: Live
) -> tuple[str, tuple[str, ...]]:
    """The artifacts, newest last, as an HTML5 page with its CSS and JS inlined, and the
    hashes its CSP must allow. `live` overlays what has changed since each run: statuses,
    check numbers and the judge's score. An artifact that cannot be read is left out and
    counted with the `unreadable` earlier ones."""
    runs = _readable(documents, live)
    skipped = unreadable + len(documents) - len(runs)
    theme_light, theme_dark = web.palette()["surface"]
    page = _web_fill(
        "page.html",
        theme_light=theme_light,
        theme_dark=theme_dark,
        title="Camosur review",
        style=web.text("tokens.css") + web.text("base.css") + assets.text("review.css"),
        sprite="",
        head=_head(runs[-1] if runs else None),
        cards=_cards(runs),
        foot=_foot(len(runs), skipped),
        script=web.text("theme.js") + assets.text("answer.js"),
    )
    html = f"{page}\n"
    return html, _script_hashes(html)
