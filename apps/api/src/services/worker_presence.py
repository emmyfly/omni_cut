"""
Is a background worker actually listening on a queue right now?

Handing a task to the broker succeeds even when no worker is running, and then the job waits forever:
uploads sat on "processing" and AI video on "QUEUED" while the only worker (run on a laptop) was off.
So before queueing, the API asks the workers which queues they consume. If nobody answers for a queue,
the caller does the work itself (ingest, analyze, render) or refuses honestly (AI video).

The question costs up to PROBE_TIMEOUT seconds, so answers are cached briefly. A "no worker" answer is
cached for less time than a "yes", so a worker that has just been started is noticed quickly.
"""
import asyncio
import logging
import time
from typing import Dict, Set, Tuple

logger = logging.getLogger(__name__)

PROBE_TIMEOUT = 1.0
TTL_PRESENT = 30.0
TTL_ABSENT = 10.0

_cache: Dict[str, Tuple[float, bool]] = {}


def _queues_with_workers() -> Set[str]:
    """Names of all queues some live worker consumes. Blocking; any failure means 'none'."""
    from apps.worker.src.celery_app import celery_app
    try:
        replies = celery_app.control.inspect(timeout=PROBE_TIMEOUT).active_queues() or {}
    except Exception as ex:
        logger.warning(f"Could not ask the broker which workers are running ({type(ex).__name__}: {ex})")
        return set()
    return {q.get("name") for queues in replies.values() for q in (queues or []) if q.get("name")}


async def _probe(queue: str) -> bool:
    return queue in await asyncio.to_thread(_queues_with_workers)


async def worker_available(queue: str) -> bool:
    now = time.monotonic()
    hit = _cache.get(queue)
    if hit and now < hit[0]:
        return hit[1]
    present = await _probe(queue)
    _cache[queue] = (now + (TTL_PRESENT if present else TTL_ABSENT), present)
    if not present:
        logger.warning(f"No background worker is consuming queue '{queue}'")
    return present


def reset_worker_presence_cache() -> None:
    _cache.clear()
