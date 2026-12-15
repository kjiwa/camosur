"""The owner's answer to a check, from the `review yes` and `review no` commands and from
the review page."""

from camosur.brain.commands.registry import CommandError
from camosur.brain.config import Config
from camosur.brain.review import calibrate
from camosur.brain.review.case import build_case
from camosur.brain.review.properties import LABELS
from camosur.brain.store import Store


def settle(store: Store, config: Config, flag_id: int, verdict: str) -> str:
    """Records `verdict` ("yes" or "no") on the open check `flag_id`, marks the review
    page stale and says how often the judge has agreed with the owner."""
    with store.transaction():
        flag = _open_check(store, flag_id)
        saved = _save(store, flag, verdict)
        agreement = _agreement(store, config, flag, verdict)
        store.update_runtime({"review_stale": True})
    return f"{saved}; {agreement}"


def _save(store: Store, flag: dict, verdict: str) -> str:
    if verdict == "no":
        store.update_flag(flag["id"], {"status": "no"})
        return "not saved"
    name = f"review-{flag['run']}-check-{flag['id']}"
    case_id = store.add_case(name, build_case(flag, name))
    store.update_flag(flag["id"], {"status": calibrate.SLIP, "case": case_id})
    return f"saved as case {case_id}"


def _open_check(store: Store, flag_id: int) -> dict:
    """The unanswered check numbered `flag_id`; a check's number is its flag's id."""
    for flag in store.flags():
        if flag["id"] == flag_id and flag.get("status") == calibrate.CHECK:
            return flag
    raise CommandError(f'no open check {flag_id}; "review" lists the open checks')


def _agreement(store: Store, config: Config, flag: dict, verdict: str) -> str:
    name = flag["property"]
    store.add_answer(name, flag["judge_verdict"], verdict)
    rate = calibrate.agreement(name, store.answers(), config.review.trust)
    return f"{LABELS[name]}: judge agrees {rate.agree}/{rate.answers}"
