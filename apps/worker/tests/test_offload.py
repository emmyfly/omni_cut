import asyncio
import threading
import time

import pytest

from apps.worker.src.media.offload import run_blocking, reset_media_executor


@pytest.fixture(autouse=True)
def _pool():
    reset_media_executor(2)
    yield
    reset_media_executor(None)


@pytest.mark.asyncio
async def test_returns_the_result_and_passes_arguments():
    assert await run_blocking(lambda a, b=0: a + b, 2, b=3) == 5


@pytest.mark.asyncio
async def test_exceptions_propagate_to_the_caller():
    def boom():
        raise ValueError("bad")
    with pytest.raises(ValueError):
        await run_blocking(boom)


@pytest.mark.asyncio
async def test_the_event_loop_keeps_running_during_blocking_work():
    ticks = []

    async def ticker():
        for _ in range(10):
            ticks.append(time.monotonic())
            await asyncio.sleep(0.05)

    await asyncio.gather(ticker(), run_blocking(time.sleep, 0.5))
    gaps = [b - a for a, b in zip(ticks, ticks[1:])]
    assert max(gaps) < 0.25


@pytest.mark.asyncio
async def test_concurrency_is_capped_by_the_pool_size():
    running, peak, lock = 0, 0, threading.Lock()

    def job():
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.2)
        with lock:
            running -= 1

    started = time.monotonic()
    await asyncio.gather(*[run_blocking(job) for _ in range(4)])
    assert peak == 2                      # never more than the pool size
    assert time.monotonic() - started >= 0.35  # four 0.2 s jobs, two at a time
