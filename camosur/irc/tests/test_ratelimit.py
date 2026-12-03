import asyncio

from camosur.irc import RateLimiter


def test_rate_limiter_allows_burst_then_paces():
    async def body():
        limiter = RateLimiter(burst=2, interval=0.05)
        start = asyncio.get_running_loop().time()
        for _ in range(3):
            await limiter.acquire()
        return asyncio.get_running_loop().time() - start

    assert asyncio.run(body()) >= 0.04
