"""Links the brain issues to the owner's pages, and the token they carry. Importing it
needs the standard library only, so an AWS Lambda can verify a token."""

import hmac
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from camosur.shared import aws

if TYPE_CHECKING:
    from camosur.brain.config import Pages

TOKEN_TTL_SECONDS = 7 * 86400
PAGE_NOT_SERVED = (
    "page: unavailable; the pages server could not listen on {listen}, set [pages] "
    "listen and restart"
)
PAGE_UNAVAILABLE = (
    "page: unavailable; the signing key could not be read, check the [pages] key "
    "SecureString and the brain role's ssm:GetParameter and kms:Decrypt"
)


def issue(key: bytes, now: float, ttl_seconds: int, scope: str = "") -> str:
    """A token, "<expiry>.<hex HMAC-SHA256 of the message>".

    The message is "<scope>\\n<expiry>", or just "<expiry>" with an empty scope, so an
    unscoped token never opens a scope.
    """
    expiry = str(int(now) + ttl_seconds)
    return f"{expiry}.{_sign(key, expiry, scope)}"


def valid(key: bytes, token: str, now: float, scope: str = "") -> bool:
    expiry, _, signature = token.partition(".")
    # isascii first: str.isdigit() is true for characters int() rejects, and
    # compare_digest raises on a non-ASCII str.
    if not (expiry.isascii() and expiry.isdigit() and signature.isascii()):
        return False
    return (
        hmac.compare_digest(signature, _sign(key, expiry, scope)) and int(expiry) > now
    )


def review_scope(run: str) -> str:
    return f"review/{run}"


def _sign(key: bytes, expiry: str, scope: str) -> str:
    message = f"{scope}\n{expiry}" if scope else expiry
    return hmac.new(key, message.encode(), "sha256").hexdigest()


def ssm_key(parameter: str, region: str = "") -> bytes | None:
    """The signing key in an SSM SecureString, None if it cannot be read."""
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        client = aws.client("ssm", region_name=region or None)
        value = client.get_parameter(Name=parameter, WithDecryption=True)
    except (BotoCoreError, ClientError):
        return None
    return value["Parameter"]["Value"].strip().encode()


def signing_key(
    pages: "Pages", region: str, local_key: Callable[[], bytes]
) -> bytes | None:
    """The key of `[pages] key` when set, else the database's own."""
    return ssm_key(pages.parameter, region) if pages.parameter else local_key()


class Links:
    def __init__(
        self,
        pages: "Pages",
        region: str = "",
        local_key: Callable[[], bytes] | None = None,
        down: bool = False,
    ):
        """`local_key` signs links the local pages server checks; None when there is no
        such server. `down` says that server could not listen."""
        self.pages = pages
        self.region = region
        self.local_key = local_key
        self.down = down

    def status_page(self) -> str | None:
        """The sign-in link, `PAGE_NOT_SERVED` or `PAGE_UNAVAILABLE` if there is none to
        give, None without a page."""
        if not self._served():
            return None
        if self.down:
            return PAGE_NOT_SERVED.format(listen=self.pages.listen)
        key = self._key()
        if key is None:
            return PAGE_UNAVAILABLE
        token = issue(key, time.time(), TOKEN_TTL_SECONDS)
        return f"page: {self.pages.url}/signin#token={token}"

    def review_page(self, run: str, ttl_seconds: int) -> str | None:
        """The link to a review run's page, or what `status_page` gives instead."""
        if not self._served():
            return None
        if self.down:
            return PAGE_NOT_SERVED.format(listen=self.pages.listen)
        key = self._key()
        if key is None:
            return PAGE_UNAVAILABLE
        token = issue(key, time.time(), ttl_seconds, scope=review_scope(run))
        return f"{self.pages.url}/review/{run}?t={token}"

    def _served(self) -> bool:
        return bool(self.pages.url and (self.pages.parameter or self.local_key))

    def _key(self) -> bytes | None:
        return signing_key(self.pages, self.region, self.local_key)
