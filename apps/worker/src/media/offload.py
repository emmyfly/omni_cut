"""
Runs blocking media work (FFmpeg, ffprobe) off the asyncio event loop.

A dedicated, small thread pool is used instead of asyncio.to_thread's shared default pool for two reasons:
long FFmpeg jobs must not starve the short storage calls that also run on threads, and the pool size caps
how many FFmpeg processes run at once on small hosts (extra work queues instead of thrashing the CPU).
"""
import asyncio
import functools
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional, TypeVar

T = TypeVar("T")

_executor: Optional[ThreadPoolExecutor] = None
_lock = threading.Lock()


def _configured_workers() -> int:
    try:
        return max(1, int(os.getenv("MEDIA_WORKER_THREADS", "2")))
    except ValueError:
        return 2


def reset_media_executor(max_workers: Optional[int] = None) -> None:
    """Replaces the pool (tests, or after changing MEDIA_WORKER_THREADS). Running jobs finish normally."""
    global _executor
    with _lock:
        old, _executor = _executor, ThreadPoolExecutor(
            max_workers=max_workers or _configured_workers(), thread_name_prefix="media"
        ) if max_workers else None
    if old is not None:
        old.shutdown(wait=False)


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=_configured_workers(), thread_name_prefix="media")
        return _executor


async def run_blocking(fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Runs a blocking function on the media thread pool and awaits its result without blocking the loop."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_get_executor(), functools.partial(fn, *args, **kwargs))
