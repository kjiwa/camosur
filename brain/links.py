"""Links the brain issues to the status page."""

import hmac
import time

try:
    import boto3
except ImportError:
    boto3 = None

from brain.config import StatusPage

TOKEN_TTL_SECONDS = 7 * 86400
PAGE_UNAVAILABLE = (
    "page: unavailable; the signing key could not be read, check the status.parameter "
    "SecureString and the brain role's ssm:GetParameter and kms:Decrypt"
)


def issue(key: bytes, now: float, ttl_seconds: int) -> str:
    """The sign-in token the status page checks: "<expiry>.<hex HMAC-SHA256 of the expiry>"."""
    expiry = str(int(now) + ttl_seconds)
    return f"{expiry}.{hmac.new(key, expiry.encode(), 'sha256').hexdigest()}"


class Links:
    def __init__(self, page: StatusPage | None):
        self.page = page

    def status_page(self) -> str | None:
        """The sign-in link, `PAGE_UNAVAILABLE` if the key cannot be read, None without a page."""
        if self.page is None:
            return None
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            parameter = boto3.client("ssm").get_parameter(
                Name=self.page.parameter, WithDecryption=True
            )["Parameter"]["Value"]
        except (BotoCoreError, ClientError):
            return PAGE_UNAVAILABLE
        token = issue(parameter.strip().encode(), time.time(), TOKEN_TTL_SECONDS)
        return f"page: {self.page.url}/signin#token={token}"
