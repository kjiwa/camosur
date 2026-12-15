import json
import random

from camosur.brain.review import artifact
from camosur.brain.review.case import build_case
from camosur.brain.review.judge import Verdict
from camosur.brain.review.properties import PROPERTIES, SAMPLE, TALKED_OVER
from camosur.brain.tests.review_support import ADA, BOB, EPOCH, own, say, turn, window
from camosur.shared.keys import iso

SINCE, UNTIL = EPOCH - 86400, EPOCH + 3600


def talked_over_room():
    heard = say(0, ADA, "so then")
    return window(
        [
            say(-700, BOB, "hi"),
            say(-650, BOB, "yo"),
            say(-600, ADA, "earlier"),
            heard,
            own(5, "haha", reply_to="ada"),
            say(12, ADA, "and then"),
        ],
        [turn(3, heard)],
    )


def build(rooms, drops=(), samples=0):
    return artifact.build(
        rooms, drops, run="2027-01-15", since=SINCE, until=UNTIL,
        rng=random.Random(1), samples=samples,
    )  # fmt: skip


def test_the_artifact_has_the_versioned_top_level_shape():
    doc = build([talked_over_room()])

    assert doc["schema"] == 1
    assert doc["run"] == "2027-01-15"
    assert doc["window"] == {"since": iso(SINCE), "until": iso(UNTIL)}
    assert doc["judge"] is None
    assert [(p["network"], p["channel"], p["step"]) for p in doc["proposals"]] == [
        ("efnet", "#lobby", 1)
    ]
    assert len(doc["rubric"]) == 64
    assert json.loads(json.dumps(doc)) == doc


def test_rates_are_hits_per_100_bot_lines_per_channel_and_overall():
    doc = build([talked_over_room()])

    room = doc["channels"]["efnet/#lobby"]
    assert room["bot_lines"] == 1
    assert room["rates"][TALKED_OVER] == 100.0
    assert set(room["rates"]) == set(doc["rates"]) - {"guard_drop"}
    assert doc["rates"][TALKED_OVER] == 100.0
    assert {p.name for p in PROPERTIES} >= set(doc["rates"])


def test_a_finding_also_carries_the_lines_that_followed_its_anchor():
    doc = build([talked_over_room()])

    (finding,) = doc["findings"]
    assert [e["text"] for e in finding["after"]] == ["and then"]
    assert finding["events"][-1]["sk"] == finding["anchor_sk"]


def test_the_same_channel_name_on_two_networks_stays_two_channels():
    other = window(talked_over_room().events, channel="#lobby", network="libera")

    doc = build([talked_over_room(), other])

    assert set(doc["channels"]) == {"efnet/#lobby", "libera/#lobby"}
    assert {f["network"] for f in doc["findings"]} == {"efnet", "libera"}
    assert doc["rates"][TALKED_OVER] == 100.0


def test_a_finding_carries_a_snapshot_that_build_case_reads():
    doc = build([talked_over_room()])

    (finding,) = doc["findings"]
    assert (finding["property"], finding["network"], finding["channel"]) == (
        TALKED_OVER,
        "efnet",
        "#lobby",
    )
    assert finding["events"][-1]["sk"] == finding["anchor_sk"]
    case = build_case(finding, "slug")
    assert case["transcript"][-1]["text"] == "so then"
    assert case["was"] == ["haha"]


def test_findings_before_the_window_are_left_out():
    doc = artifact.build(
        [talked_over_room()], [], run="r", since=EPOCH + 60, until=UNTIL,
        rng=random.Random(1), samples=0,
    )  # fmt: skip

    assert doc["findings"] == []
    assert doc["channels"]["efnet/#lobby"]["bot_lines"] == 0
    assert doc["channels"]["efnet/#lobby"]["rates"][TALKED_OVER] == 0.0


def test_sampled_turns_become_findings_of_their_own():
    heard = say(0, ADA, "so then")
    room = window([heard, own(30, "fine")], [turn(3, heard)])

    doc = build([room], samples=1)

    assert [f["property"] for f in doc["findings"]] == [SAMPLE]


def test_dropped_drafts_become_findings_without_a_channel():
    drop = {"sk": f"DROPPED#{iso(EPOCH + 10)}#a1", "text": "a draft"}

    doc = build([window([])], [drop])

    (finding,) = doc["findings"]
    assert (finding["property"], finding["channel"], finding["draft"]) == (
        "guard_drop",
        "",
        "a draft",
    )
    assert finding["events"] == []
    assert doc["rates"]["guard_drop"] == 0.0


def test_the_share_over_seven_days_is_recorded_per_channel():
    doc = build([talked_over_room()])

    share = doc["channels"]["efnet/#lobby"]["share"]
    assert set(share) == {"bot", "median", "low", "high", "people"}
    assert share["people"] == 2


def judged(verdict, answers=(), checks=3):
    doc = build([talked_over_room()])
    verdicts = [Verdict(verdict, "cut in", doc["findings"][0]["anchor_sk"])]
    return artifact.judged(
        doc, verdicts, model_id="model.j", answers=list(answers),
        trust=0.9, checks_per_day=checks,
    )  # fmt: skip


def trusted_answers():
    return [
        {"property": TALKED_OVER, "judge_verdict": "yes", "owner_verdict": "yes"}
    ] * 20


def test_a_judged_artifact_records_the_model_and_each_findings_ruling():
    doc = judged("yes")

    assert doc["judge"] == "model.j"
    (finding,) = doc["findings"]
    assert (finding["verdict"], finding["reason"], finding["status"]) == (
        "yes",
        "cut in",
        "check",
    )
    assert finding["evidence_sk"] == finding["anchor_sk"]
    assert doc["counts"] == {"slip": 0, "check": 1, "dropped": 0}
    assert doc["agreement"][TALKED_OVER] == {
        "answers": 0,
        "agree": 0,
        "rate": None,
        "trusted": False,
    }
    assert json.loads(json.dumps(doc)) == doc


def test_a_slip_of_a_trusted_property_becomes_a_corpus_case():
    doc = judged("yes", trusted_answers())

    (case,) = doc["cases"]
    assert doc["findings"][0]["status"] == "slip"
    assert doc["findings"][0]["case"] == case["name"]
    assert case["name"] == "review-2027-01-15-1"
    assert case["routes"] == ["banter"]
    assert case["transcript"][-1]["text"] == "so then"
    assert case["was"] == ["haha"]


def test_findings_that_are_not_slips_make_no_case():
    assert judged("no")["cases"] == []
    assert judged("yes")["cases"] == []


def test_findings_the_judge_did_not_see_are_dropped():
    doc = build([talked_over_room()])

    out = artifact.judged(
        doc, [None], model_id="m", answers=[], trust=0.9, checks_per_day=3
    )

    assert out["findings"][0]["status"] == "dropped"
    assert out["findings"][0]["verdict"] is None
