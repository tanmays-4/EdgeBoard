import pytest

from app.data.http import RateLimited, SlidingWindowLimiter


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept: list[float] = []

    def __call__(self):
        return self.t

    async def sleep(self, s):
        self.slept.append(s)
        self.t += s


async def test_window_allows_n_then_waits_until_oldest_expires():
    c = FakeClock()
    lim = SlidingWindowLimiter(2, max_wait=120, clock=c, sleep=c.sleep)
    await lim.acquire()
    c.t = 10
    await lim.acquire()
    c.t = 20
    await lim.acquire()  # window full: must wait until t=60 when the first call ages out
    assert c.slept == [pytest.approx(40.0)]


async def test_long_wait_raises_instead_of_blocking():
    c = FakeClock()
    lim = SlidingWindowLimiter(1, max_wait=5, clock=c, sleep=c.sleep)
    await lim.acquire()
    with pytest.raises(RateLimited):
        await lim.acquire()


async def test_slots_free_up_after_a_minute():
    c = FakeClock()
    lim = SlidingWindowLimiter(1, max_wait=0, clock=c, sleep=c.sleep)
    await lim.acquire()
    c.t = 61
    await lim.acquire()
    assert c.slept == []
