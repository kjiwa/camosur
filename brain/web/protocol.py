"""What every server of the owner's pages agrees on: object keys, the answer a review page
posts and the response headers. Standard library only, so an AWS Lambda can import it."""

import base64
import hashlib
import json
import re

RUN = r"(\d{4}-\d{2}-\d{2}T\d{4}Z)"
REVIEW_PATH = re.compile(rf"/review/{RUN}")
ANSWER_PATH = re.compile(rf"/review/{RUN}/answer")

STATUS_OBJECT = "status/sections.json"
SECTIONS = ("presence", "release", "spend", "channels", "activity")
REVIEW_PREFIX = "review/"
REPORT = "report.html"
ANSWERS_PREFIX = f"{REVIEW_PREFIX}answers/"

VERDICTS = ("yes", "no")
MAX_ANSWER_BYTES = 256

STATUS_EXPIRED = "This link is not valid or has expired. Message the bot with: status"
REVIEW_EXPIRED = "This link is not valid or has expired. Message the bot with: review"

# For a page whose URL or cookie holds a token.
PRIVATE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}
PRIVATE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
PUBLIC_HEADERS = {
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
    ),
}
# CSP hash sources; anything else in a report's metadata is ignored.
SCRIPT_HASHES = re.compile(
    r"'sha256-[A-Za-z0-9+/]{43}='( 'sha256-[A-Za-z0-9+/]{43}=')*"
)


def report_key(run: str) -> str:
    return f"{REVIEW_PREFIX}{run}/{REPORT}"


def answer_key(check: int) -> str:
    return f"{ANSWERS_PREFIX}{check}.json"


def script_source(script: str) -> str:
    """The CSP source of an inline script, as the browser hashes its text."""
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    return f"'sha256-{digest}'"


def private_headers(script_hashes: str = "") -> dict[str, str]:
    """The headers of a private page. `script_hashes`, space separated, are the inline
    scripts it may run and let fetch from this origin."""
    csp = PRIVATE_CSP
    if SCRIPT_HASHES.fullmatch(script_hashes):
        csp += f"; script-src {script_hashes}; connect-src 'self'"
    return {**PRIVATE_HEADERS, "Content-Security-Policy": csp}


def answer_of(parsed: object) -> tuple[int, str] | None:
    """The check number and verdict of a parsed answer, None when it holds neither."""
    if not isinstance(parsed, dict):
        return None
    check, verdict = parsed.get("check"), parsed.get("verdict")
    if type(check) is not int or check < 1 or verdict not in VERDICTS:
        return None
    return check, verdict


def answer_object(body: bytes, run: str) -> tuple[str, bytes] | None:
    """The key and body to store for the answer posted from `run`'s page, None when the
    posted body is not one."""
    try:
        found = answer_of(json.loads(body))
    except (ValueError, RecursionError):
        return None
    if found is None:
        return None
    check, verdict = found
    stored = {"check": check, "verdict": verdict, "run": run}
    return answer_key(check), json.dumps(stored).encode()


def unavailable_section(name: str) -> dict:
    return {
        "title": name.title(),
        "rows": [
            {
                "label": "Status",
                "value": "unavailable",
                "caption": "The brain has not published this section, or it cannot be read",
            }
        ],
    }


def published_sections(published: dict) -> dict[str, dict]:
    """Every section in page order, the missing ones marked unavailable."""
    return {name: published.get(name) or unavailable_section(name) for name in SECTIONS}
