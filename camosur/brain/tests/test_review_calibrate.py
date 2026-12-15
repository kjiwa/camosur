from camosur.brain.review import calibrate
from camosur.brain.review.judge import Verdict
from camosur.brain.review.properties import SAMPLE, TALKED_OVER

YES, NO, UNSURE = (Verdict(v, "r", "") for v in ("yes", "no", "unsure"))


def past(property, agree, disagree, judge_verdict="yes"):
    other = "no" if judge_verdict == "yes" else "yes"
    return [
        {"property": property, "judge_verdict": judge_verdict, "owner_verdict": judge_verdict}
        for _ in range(agree)
    ] + [
        {"property": property, "judge_verdict": judge_verdict, "owner_verdict": other}
        for _ in range(disagree)
    ]  # fmt: skip


def triage(verdicts, answers=(), trust=0.9, checks=3, props=None):
    findings = [{"property": p} for p in props or [TALKED_OVER] * len(verdicts)]
    return calibrate.triage(
        findings, verdicts, list(answers), trust=trust, checks_per_day=checks
    )


def test_a_property_below_twenty_answers_is_not_trusted():
    got = triage([YES], past(TALKED_OVER, 19, 0))

    assert got.statuses == ["check"]
    assert got.agreement[TALKED_OVER].trusted is False
    assert got.agreement[TALKED_OVER].answers == 19


def test_a_property_at_trust_saves_its_yes_verdicts_as_slips():
    got = triage([YES, NO], past(TALKED_OVER, 18, 2))

    assert got.statuses == ["slip", "dropped"]
    assert got.agreement[TALKED_OVER].rate == 0.9
    assert got.agreement[TALKED_OVER].trusted is True


def test_a_property_just_under_trust_asks():
    got = triage([YES], past(TALKED_OVER, 17, 3))

    assert got.statuses == ["check"]


def test_agreement_is_over_the_last_twenty_answers():
    old_misses = past(TALKED_OVER, 0, 10)
    recent = past(TALKED_OVER, 20, 0)

    got = triage([YES], old_misses + recent)

    assert got.agreement[TALKED_OVER].answers == 20
    assert got.statuses == ["slip"]


def test_unsure_verdicts_do_not_train_trust():
    unsure = past(TALKED_OVER, 0, 30, judge_verdict="unsure")

    got = triage([YES], past(TALKED_OVER, 20, 0) + unsure)

    assert got.statuses == ["slip"]


def test_unsure_verdicts_are_checks_even_on_a_trusted_property():
    got = triage([UNSURE], past(TALKED_OVER, 20, 0))

    assert got.statuses == ["check"]


def test_every_tenth_finding_of_a_trusted_property_is_audited_as_a_check():
    got = triage([YES] * 11, past(TALKED_OVER, 20, 0), checks=5)

    assert [i for i, s in enumerate(got.statuses) if s == "check"] == [9]
    assert got.statuses.count("slip") == 10


def test_checks_beyond_the_daily_cap_are_dropped_samples_first():
    props = [SAMPLE, TALKED_OVER, TALKED_OVER, TALKED_OVER]

    got = triage([UNSURE] * 4, checks=2, props=props)

    assert got.statuses == ["dropped", "check", "check", "dropped"]


def test_unjudged_findings_are_dropped_and_counted():
    got = triage([None, NO, YES], checks=0)

    assert got.statuses == ["dropped", "dropped", "dropped"]
    assert got.counts == {"slip": 0, "check": 0, "dropped": 3}


def test_no_answers_means_every_property_asks():
    got = triage([YES, YES])

    assert got.statuses == ["check", "check"]
    assert got.counts == {"slip": 0, "check": 2, "dropped": 0}
