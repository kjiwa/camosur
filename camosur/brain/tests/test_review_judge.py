import json
from zoneinfo import ZoneInfo

from camosur.brain import llm
from camosur.brain.review import judge
from camosur.brain.review.properties import ABOUT, GUARD_DROP, SAMPLE, TALKED_OVER
from camosur.brain.tests.review_support import ADA, BOB, own, say

ROUTE = object()
PACIFIC = ZoneInfo("America/Los_Angeles")
UTC = ZoneInfo("UTC")
EVENTS = [say(0, ADA, "so then"), own(5, "haha"), say(12, BOB, "and then")]


def finding(property=TALKED_OVER, events=EVENTS[:2]):
    return {
        "property": property,
        "events": list(events),
        "anchor_sk": EVENTS[1]["sk"],
        "after": EVENTS[2:],
    }


def reply(text):
    return llm.Reply(text, 100, 20, "end_turn")


def answer(verdict="yes", reason="cut in", evidence="EV#x"):
    return reply(
        json.dumps(
            {
                "property": TALKED_OVER,
                "verdict": verdict,
                "reason": reason,
                "evidence_sk": evidence,
            }
        )
    )


class Room:
    """A stub model, a clock that only sleep moves, and the calls made."""

    def __init__(self, replies=None):
        self.replies = list(replies or [])
        self.systems, self.times, self.slept, self.now = [], [], [], 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def converse(self, route, system, messages, temperature):
        assert route is ROUTE
        assert temperature == judge.TEMPERATURE
        self.systems.append((system, messages[0]["content"]))
        self.times.append(self.now)
        item = self.replies.pop(0) if self.replies else answer()
        if isinstance(item, Exception):
            raise item
        return item

    def run(self, findings, max_calls=30, per_minute=10):
        return judge.rule_all(
            ROUTE, findings, zone=UTC, max_calls=max_calls, per_minute=per_minute,
            converse=self.converse, sleep=self.sleep, clock=self.clock,
        )  # fmt: skip


def test_each_stretch_of_talk_is_dated_on_the_channels_clock():
    asked, reply_line = own(0, "plans?"), own(1, "work was quiet for a friday")
    asked["sk"] = "EV#2026-12-18T22:08:55.466Z#000001"
    reply_line["sk"] = "EV#2026-12-19T03:35:44.688Z#000002"

    _, messages = judge.prompt(
        SAMPLE, [asked, reply_line], "camosur", reply_line["sk"], PACIFIC
    )

    text = messages[0]["content"]
    assert f"-- Friday December 18 at 14:08 --\n[{asked['sk']}]" in text
    assert f"-- Friday December 18 at 19:35 --\n[{reply_line['sk']}]" in text
    assert "posted Friday December 18 at 19:35." in text


def test_the_prompt_names_the_property_and_shows_the_window_with_keys():
    system, messages = judge.prompt(
        TALKED_OVER, EVENTS, "camosur", EVENTS[1]["sk"], UTC
    )

    assert ABOUT[TALKED_OVER] in system
    assert "ada" in system.lower()
    assert "unsure" in system
    text = messages[0]["content"]
    assert f"[{EVENTS[1]['sk']}] camosur: haha" in text
    assert f"[{EVENTS[0]['sk']}] ada: so then" in text
    assert f"[{EVENTS[2]['sk']}] bob: and then" in text
    assert f"line [{EVENTS[1]['sk']}]" in text


def test_the_system_prompt_keeps_keys_out_of_the_reason():
    system, _ = judge.prompt(TALKED_OVER, EVENTS, "bot", EVENTS[1]["sk"], UTC)
    assert "never quote" in system
    assert "by nick" in system
    assert "clock time" in system
    assert '"evidence_sk": "<the key in brackets' in system


def test_parse_reads_a_plain_json_answer():
    got = judge.parse(answer("no", "fine", "EV#9").text)

    assert got == judge.Verdict("no", "fine", "EV#9")


def test_parse_finds_json_inside_fences_and_prose():
    text = 'Sure.\n```json\n{"verdict": "YES", "reason": "cut in"}\n```'

    assert judge.parse(text) == judge.Verdict("yes", "cut in", "")


def test_parse_treats_anything_unusable_as_unsure():
    for text in (
        "",
        "yes",
        "{broken",
        '{"verdict": "maybe"}',
        '["yes"]',
        '{"verdict": 1}',
    ):
        assert judge.parse(text).verdict == "unsure", text
    assert judge.parse('{"verdict": "yes", "evidence_sk": 4}').evidence_sk == ""


def test_calls_are_capped_and_detector_findings_go_before_samples():
    findings = [
        finding(SAMPLE),
        finding(TALKED_OVER),
        finding(SAMPLE),
        finding(TALKED_OVER),
    ]
    room = Room()

    got = room.run(findings, max_calls=3)

    assert len(room.systems) == 3
    assert [v is not None for v in got] == [True, True, False, True]
    assert ABOUT[SAMPLE] in room.systems[2][0]


def test_a_finding_without_lines_is_not_judged():
    room = Room()

    got = room.run([finding(GUARD_DROP, events=[]), finding()])

    assert got[0] is None
    assert got[1].verdict == "yes"
    assert len(room.systems) == 1


def test_calls_are_spaced_under_the_requests_per_minute():
    room = Room()

    room.run([finding(), finding(), finding()], per_minute=10)

    assert room.times == [0.0, 6.0, 12.0]
    assert room.slept == [6.0, 6.0]


def test_a_busy_model_is_waited_on_and_asked_again():
    room = Room([llm.Busy(), answer("no")])

    (got,) = room.run([finding()])

    assert got.verdict == "no"
    assert room.slept == [judge.BACKOFF_SECONDS]


def test_a_model_that_stays_busy_leaves_the_finding_unjudged():
    room = Room([llm.Busy()] * (judge.RETRIES + 1))

    (got,) = room.run([finding()])

    assert got is None
    assert room.slept == [judge.BACKOFF_SECONDS] * judge.RETRIES


def test_a_model_that_stays_busy_stops_the_run():
    room = Room([llm.Busy()] * (judge.RETRIES + 1))

    got = room.run([finding(), finding()])

    assert got == [None, None]
    assert len(room.systems) == judge.RETRIES + 1


def test_a_denied_model_stops_the_run():
    room = Room([llm.Denied()])

    got = room.run([finding(), finding()])

    assert got == [None, None]
    assert len(room.systems) == 1
