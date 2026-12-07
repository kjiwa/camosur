"""Links the brain issues to the status page."""

import hmac
import time

from brain.config import StatusPage
from shared import aws

TOKEN_TTL_SECONDS = 7 * 86400
PAGE_UNAVAILABLE = (
    "page: unavailable; the signing key could not be read, check the status.parameter "
    "SecureString and the brain role's ssm:GetParameter and kms:Decrypt"
)


def issue(key: bytes, now: float, ttl_seconds: int, scope: str = "") -> str:
    """The token the status page checks: "<expiry>.<hex HMAC-SHA256 of the message>".

    The message is "<scope>\\n<expiry>", or just "<expiry>" with an empty scope.
    """
    expiry = str(int(now) + ttl_seconds)
    message = f"{scope}\n{expiry}" if scope else expiry
    return f"{expiry}.{hmac.new(key, message.encode(), 'sha256').hexdigest()}"


class Links:
    def __init__(self, page: StatusPage | None):
        self.page = page

    def status_page(self) -> str | None:
        """The sign-in link, `PAGE_UNAVAILABLE` if the key cannot be read, None without a page."""
        if self.page is None:
            return None
        key = self._key()
        if key is None:
            return PAGE_UNAVAILABLE
        token = issue(key, time.time(), TOKEN_TTL_SECONDS)
        return f"page: {self.page.url}/signin#token={token}"

    def review_page(self, run: str, ttl_seconds: int) -> str | None:
        """The link to a review run's page, `PAGE_UNAVAILABLE` or None as `status_page`."""
        if self.page is None:
            return None
        key = self._key()
        if key is None:
            return PAGE_UNAVAILABLE
        token = issue(key, time.time(), ttl_seconds, scope=f"review/{run}")
        return f"{self.page.url}/review/{run}?t={token}"

    def _key(self) -> bytes | None:
        """The signing key, None if it cannot be read."""
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            value = aws.client("ssm").get_parameter(
                Name=self.page.parameter, WithDecryption=True
            )["Parameter"]["Value"]
        except (BotoCoreError, ClientError):
            return None
        return value.strip().encode()
