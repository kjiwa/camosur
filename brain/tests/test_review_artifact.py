import json
import random

from brain.review import artifact
from brain.review.case import build_case
from brain.review.properties import PROPERTIES, SAMPLE, TALKED_OVER
from brain.tests.review_support import ADA, EPOCH, own, say, turn, window
from shared.keys import iso

SINCE, UNTIL = EPOCH - 86400, EPOCH + 3600


def talked_over_room():
    heard = say(0, ADA, "so then")
    return window(
        [say(-600, ADA, "earlier"), heard, own(5, "haha"), say(12, ADA, "and then")],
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
    assert doc["proposals"] == []
    assert len(doc["rubric"]) == 64
    assert json.loads(json.dumps(doc)) == doc


def test_rates_are_hits_per_100_bot_lines_per_channel_and_overall():
    doc = build([talked_over_room()])

    room = doc["channels"]["#lobby"]
    assert room["bot_lines"] == 1
    assert room["rates"][TALKED_OVER] == 100.0
    assert set(room["rates"]) == set(doc["rates"]) - {"guard_drop"}
    assert doc["rates"][TALKED_OVER] == 100.0
    assert {p.name for p in PROPERTIES} >= set(doc["rates"])


def test_a_finding_carries_a_snapshot_that_build_case_reads():
    doc = build([talked_over_room()])

    (finding,) = doc["findings"]
    assert (finding["property"], finding["channel"]) == (TALKED_OVER, "#lobby")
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
    assert doc["channels"]["#lobby"]["bot_lines"] == 0
    assert doc["channels"]["#lobby"]["rates"][TALKED_OVER] == 0.0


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

    share = doc["channels"]["#lobby"]["share"]
    assert set(share) == {"bot", "median", "low", "high", "people"}
    assert share["people"] == 1
