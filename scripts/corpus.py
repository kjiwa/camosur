"""Prints reply-gap statistics of the IRC disentanglement corpus, read-only.

Usage: python -m scripts.corpus --dir <existing directory>
Downloads the pinned corpus into --dir on first use. Output is in the README.
"""

import argparse
import math
import re
import sys
import tarfile
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from typing import NamedTuple

from camosur.brain.lines import OTHER, audience
from camosur.brain.rhythm import PRIOR, Rhythm
from camosur.shared.events import SAY
from camosur.shared.keys import event_sk

REPO = "jkkummerfeld/irc-disentanglement"
COMMIT = "82ed04f9627a45d0d6f2ec3c8683c88eb408a0d5"
TARBALL = f"https://codeload.github.com/{REPO}/tar.gz/{COMMIT}"
ATTRIBUTION = "Data: Kummerfeld et al. 2019, CC-BY-4.0"
SPLITS = ("train", "dev", "test")
SUFFIXES = (".raw.txt", ".annotation.txt")
CONTEXT_LINES = 1000
MENTION_WINDOW = 100
EPOCH = 1_600_000_000
# A negative thread window never holds, which leaves the rules that read the text alone.
MENTIONS_ONLY = PRIOR._replace(thread=-1)
PERCENTILES = (50, 75, 90, 99)
GAP_LIMITS = (60, 120, 3600)
DISTANCE_LIMITS = (3, 8, 100)
DAY = 24 * 3600
STAMP = re.compile(r"\[(\d\d):(\d\d)\] ?(.*)")
HUMAN = re.compile(r"<([^>]+)> ?(.*)")
NICK_CHARS = re.compile(r"[\w\[\]\\`^{|}-]+")


class Line(NamedTuple):
    seconds: int
    nick: str | None
    text: str


class Pair(NamedTuple):
    gap: int
    distance: int


class Verdict(NamedTuple):
    gold: str
    predicted: str


class Score(NamedTuple):
    lines: int
    gold: int
    predicted: int
    hits: int

    @property
    def precision(self) -> float:
        return 100 * self.hits / self.predicted if self.predicted else 0.0

    @property
    def recall(self) -> float:
        return 100 * self.hits / self.gold if self.gold else 0.0

    @property
    def room(self) -> float:
        return 100 * (self.lines - self.predicted) / self.lines if self.lines else 0.0


class Measures(NamedTuple):
    pairs: list[Pair]
    named: int
    humans: int
    audience: list[Verdict]
    mentions_only: list[Verdict]


def parse_raw(text: str) -> list[Line]:
    """One Line per raw line, indexed as the annotation is; `nick` is None for system lines."""
    rows = text.split("\n")
    if rows and rows[-1] == "":
        rows.pop()
    lines = []
    day = 0
    previous = 0
    for row in rows:
        stamp = STAMP.fullmatch(row)
        body = row
        if stamp:
            minute = int(stamp[1]) * 3600 + int(stamp[2]) * 60
            if minute < previous % DAY:
                day += 1
            previous = day * DAY + minute
            body = stamp[3]
        human = HUMAN.fullmatch(body)
        lines.append(
            Line(previous, human[1] if human else None, human[2] if human else body)
        )
    return lines


def parse_links(text: str) -> list[tuple[int, int]]:
    """(parent, child) per annotation line; the second index is the later message."""
    links = []
    for row in text.splitlines():
        fields = row.split()
        if len(fields) >= 2:
            links.append((int(fields[0]), int(fields[1])))
    return links


def linked_pairs(lines: list[Line], links: list[tuple[int, int]]) -> list[Pair]:
    """Gap and distance of each link whose child is a human message past the context lines."""
    pairs = []
    for parent, child in links:
        if child < CONTEXT_LINES or child >= len(lines) or parent >= child:
            continue
        if lines[child].nick is None:
            continue
        gap = lines[child].seconds - lines[parent].seconds
        pairs.append(Pair(gap, child - parent))
    return pairs


def mentions(lines: list[Line]) -> tuple[int, int]:
    """(human messages naming a recent speaker, human messages), past the context lines."""
    recent: deque[str] = deque(maxlen=MENTION_WINDOW)
    named = humans = 0
    for index, line in enumerate(lines):
        if line.nick is None:
            continue
        own = line.nick.casefold()
        if index >= CONTEXT_LINES:
            humans += 1
            words = {word.casefold() for word in NICK_CHARS.findall(line.text)}
            named += bool(words & (set(recent) - {own}))
        recent.append(own)
    return named, humans


def event_of(index: int, line: Line) -> dict | None:
    """The line as the brain stores it, or None for a system line; the sequence keeps the
    order of lines that share a minute."""
    if line.nick is None:
        return None
    return {
        "sk": event_sk(EPOCH + line.seconds, index),
        "kind": SAY,
        "source": f"{line.nick}!u@h",
        "text": line.text,
    }


def gold_addressees(
    lines: list[Line], links: list[tuple[int, int]]
) -> list[tuple[int, str]]:
    """(child index, addressee) per link whose child is a human message past the context
    lines: the parent's author, or "" for the room when the line starts a conversation or
    continues its own author's."""
    gold = []
    for parent, child in links:
        if child < CONTEXT_LINES or child >= len(lines) or parent > child:
            continue
        speaker, spoken_to = lines[child].nick, lines[parent].nick
        if speaker is None or spoken_to is None:
            continue
        same = parent == child or speaker.casefold() == spoken_to.casefold()
        gold.append((child, "" if same else spoken_to))
    return gold


def predicted_addressee(events: list[dict | None], index: int, rhythm: Rhythm) -> str:
    """The nick `audience` says line `index` is for, "" for anyone else, judged against
    the previous `MENTION_WINDOW` lines."""
    event = events[index]
    recent = [e for e in events[max(index - MENTION_WINDOW, 0) : index] if e]
    found = audience(event, recent, (), rhythm, lambda nick, sk: False)
    return found.nick if found.kind == OTHER else ""


def judge(
    lines: list[Line], links: list[tuple[int, int]], rhythm: Rhythm
) -> list[Verdict]:
    events = [event_of(index, line) for index, line in enumerate(lines)]
    return [
        Verdict(gold, predicted_addressee(events, child, rhythm))
        for child, gold in gold_addressees(lines, links)
    ]


def score(verdicts: list[Verdict]) -> Score:
    hits = sum(
        1
        for v in verdicts
        if v.predicted and v.predicted.casefold() == v.gold.casefold()
    )
    return Score(
        len(verdicts),
        sum(1 for v in verdicts if v.gold),
        sum(1 for v in verdicts if v.predicted),
        hits,
    )


def percentile(values: list[int], pct: int) -> int:
    """Nearest-rank percentile of non-empty `values`."""
    ordered = sorted(values)
    return ordered[max(math.ceil(pct / 100 * len(ordered)), 1) - 1]


def share_over(values: list[int], limit: int) -> float:
    return 100 * sum(value > limit for value in values) / len(values)


def format_report(pairs: list[Pair], named: int, humans: int) -> str:
    gaps = [pair.gap for pair in pairs]
    distances = [pair.distance for pair in pairs]
    head = "".join(f"{f'p{pct}':>6}" for pct in PERCENTILES)
    rows = [
        f"irc-disentanglement {COMMIT[:7]}",
        ATTRIBUTION,
        f"links used: {len(pairs)}",
        f"{'':14}{head}",
        f"{'gap (s)':14}" + "".join(f"{percentile(gaps, p):6d}" for p in PERCENTILES),
        f"{'distance':14}"
        + "".join(f"{percentile(distances, p):6d}" for p in PERCENTILES),
        "share of links over:",
        *(f"  gap {limit} s: {share_over(gaps, limit):.1f}%" for limit in GAP_LIMITS),
        *(
            f"  distance {limit}: {share_over(distances, limit):.1f}%"
            for limit in DISTANCE_LIMITS
        ),
        f"mention rate: {100 * named / humans:.1f}% of {humans} messages",
    ]
    return "\n".join(rows)


def format_accuracy(audiences: Score, mentions_only: Score) -> str:
    """Predicted `other(nick)` against the parent's author: precision, recall and the share
    of lines predicted for the room."""
    rows = [
        f"addressee accuracy: {audiences.lines} lines,",
        f"{audiences.gold} to a person, {audiences.lines - audiences.gold} to the room",
        f"{'':14}{'prec':>7}{'recall':>8}{'room':>7}",
    ]
    for name, found in (("audience", audiences), ("mentions only", mentions_only)):
        rows.append(
            f"{name:14}{found.precision:6.1f}%{found.recall:7.1f}%{found.room:6.1f}%"
        )
    return "\n".join(rows)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def corpus_files(data: Path) -> list[tuple[Path, Path]]:
    """(raw, annotation) path pairs across the splits."""
    raws = [raw for split in SPLITS for raw in sorted((data / split).glob("*.raw.txt"))]
    return [
        (raw, raw.with_name(raw.name.removesuffix(".raw.txt") + ".annotation.txt"))
        for raw in raws
    ]


def has_data(data: Path) -> bool:
    return all(any((data / split).glob("*.raw.txt")) for split in SPLITS)


def extract(archive: tarfile.TarFile, data: Path) -> None:
    """Writes the split files of the tarball under `data`, nothing else."""
    for member in archive:
        parts = Path(member.name).parts
        wanted = len(parts) == 4 and parts[1] == "data" and parts[2] in SPLITS
        if member.isfile() and wanted and parts[3].endswith(SUFFIXES):
            target = data / parts[2]
            target.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source:
                (target / parts[3]).write_bytes(source.read())


def download(data: Path) -> None:
    with urllib.request.urlopen(TARBALL, timeout=120) as response:
        with tarfile.open(fileobj=response, mode="r|gz") as archive:
            extract(archive, data)


def measure(files: list[tuple[Path, Path]]) -> Measures:
    found = Measures([], 0, 0, [], [])
    for raw, annotation in files:
        lines = parse_raw(read(raw))
        links = parse_links(read(annotation))
        named, humans = mentions(lines)
        found = Measures(
            found.pairs + linked_pairs(lines, links),
            found.named + named,
            found.humans + humans,
            found.audience + judge(lines, links, PRIOR),
            found.mentions_only + judge(lines, links, MENTIONS_ONLY),
        )
    return found


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m scripts.corpus",
        description="Print reply-gap statistics of the IRC disentanglement corpus.",
    )
    ap.add_argument(
        "--dir", required=True, help="existing directory that holds the download"
    )
    return ap


def fail(message: str) -> int:
    print(f"corpus: {message}", file=sys.stderr)
    return 1


def main(argv: list[str]) -> int:
    args = parser().parse_args(argv[1:])
    root = Path(args.dir)
    if not root.is_dir():
        return fail(f"--dir {args.dir!r} is not a directory; create it and rerun")
    data = root / COMMIT
    if not has_data(data):
        try:
            download(data)
        except (OSError, tarfile.TarError) as err:
            return fail(
                f"download of {TARBALL} failed ({err}); check the network and rerun"
            )
    found = measure(corpus_files(data))
    if not found.pairs or not found.humans:
        return fail(
            f"no links found under {data}; delete it and rerun to download again"
        )
    print(format_report(found.pairs, found.named, found.humans))
    print()
    print(format_accuracy(score(found.audience), score(found.mentions_only)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
