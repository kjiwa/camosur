"""Token-bucket rate limiting."""

import asyncio
import time


class RateLimiter:
    """Token bucket: a burst of lines, then one per interval."""

    def __init__(self, burst: int, interval: float):
        self.burst = burst
        self.interval = interval
        self.tokens = float(burst)
        self.last = time.monotonic()

    def try_acquire(self) -> bool:
        now = time.monotonic()
        refill = (now - self.last) / self.interval
        self.tokens = min(float(self.burst), self.tokens + refill)
        self.last = now
        if self.tokens < 1:
            return False
        self.tokens -= 1
        return True

    async def acquire(self) -> None:
        while not self.try_acquire():
            await asyncio.sleep(self.interval * (1 - self.tokens))
