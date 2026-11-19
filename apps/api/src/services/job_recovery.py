"""
Fails jobs that can no longer finish, together with what they leave behind, so users are never stuck behind them.

A job is stuck when its worker died, the server restarted while it ran inline, or nothing ever picked it up.
Until now nothing noticed: the job stayed "processing" forever, its asset stayed "processing", and a stuck
render blocked re-exporting that timeline ("an identical render job is already in progress").

How staleness is judged: a job's updated_at moves whenever it reports progress, so silence for longer than the
limit for its kind means it is dead. The limits sit above the FFmpeg time limits in media/process_runner.py so
a healthy long job is never killed.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import List, Mapping, Optional, Union

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.export import Export
from apps.api.src.db.models.job import Job

logger = logging.getLogger(__name__)

# Seconds without any update before a "processing" job is considered dead, by kind.
STALE_PROCESSING_SECONDS = {"INGEST": 3000, "ANALYZE": 2400, "RENDER": 1800}
DEFAULT_STALE_PROCESSING_SECONDS = 2400
# Seconds a job may wait in the queue before we assume no worker will take it.
STALE_QUEUED_SECONDS = 1800

# Where a job runs, recorded in result_data["runner"] when it is dispatched. Only "inline" jobs (inside the API
# process) are orphaned by an API restart; "celery" jobs live in a separate worker and are left to the reaper.
RUNNER_INLINE = "inline"
RUNNER_CELERY = "celery"

MSG_STALLED = "The job timed out without making progress and was cancelled. Please try again."
MSG_NOT_PICKED_UP = "No worker picked up this job. Please try again."
MSG_RESTART = "The server restarted while this job was running. Please try again."
MSG_ASSET = "Processing was interrupted. Please upload the file again."


def mark_runner(job, runner: str) -> None:
    """Records where the job runs. Merges into result_data so existing keys (asset_id, export_id) survive."""
    job.result_data = {**(getattr(job, "result_data", None) or {}), "runner": runner}


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


async def _fail_job(db: AsyncSession, job: Job, message: str, export_cutoff: Optional[datetime]) -> None:
    job.status = "failed"
    job.error_message = message
    job.result_data = {**(job.result_data or {}), "stage": "Failed"}
    data = job.result_data

    # An ingest job that died leaves its asset "processing" forever; let the user re-upload.
    asset_id = data.get("asset_id")
    if job.task_type == "INGEST" and asset_id:
        asset = (await db.execute(select(Asset).where(Asset.id == asset_id))).scalar_one_or_none()
        if asset and asset.status == "processing":
            asset.status = "failed"
            asset.error_message = MSG_ASSET

    if job.task_type == "RENDER":
        export_id = data.get("export_id")
        if export_id:
            exports = (await db.execute(select(Export).where(Export.id == export_id))).scalars().all()
        else:
            # Older jobs do not record their export: fall back to the project's unfinished exports, but only
            # the stale ones, so a concurrent live render is not touched.
            exports = (await db.execute(
                select(Export).where(Export.project_id == job.project_id, Export.status.in_(["queued", "rendering"]))
            )).scalars().all()
            if export_cutoff is not None:
                exports = [e for e in exports if _aware(e.updated_at) < export_cutoff]
        for export in exports:
            if export.status in ("queued", "rendering"):
                export.status = "failed"
                export.error_message = message


async def recover_stuck_jobs(
    db: AsyncSession,
    *,
    now: Optional[datetime] = None,
    processing_seconds: Union[None, int, Mapping[str, int]] = None,
    queued_seconds: Optional[int] = STALE_QUEUED_SECONDS,
) -> List[str]:
    """
    Fails processing jobs silent for longer than their limit and queued jobs nobody picked up.
    processing_seconds: None = per-kind limits, an int = one limit for all kinds.
    queued_seconds: None = leave queued jobs alone.
    Returns the ids of the jobs it failed.
    """
    now = now or datetime.now(timezone.utc)
    jobs = (await db.execute(select(Job).where(Job.status.in_(["processing", "queued"])))).scalars().all()

    recovered: List[str] = []
    for job in jobs:
        if job.status == "processing":
            if isinstance(processing_seconds, int):
                limit = processing_seconds
            else:
                limits = processing_seconds or STALE_PROCESSING_SECONDS
                limit = limits.get(job.task_type, DEFAULT_STALE_PROCESSING_SECONDS)
            message = MSG_STALLED
        else:
            if queued_seconds is None:
                continue
            limit, message = queued_seconds, MSG_NOT_PICKED_UP

        cutoff = now - timedelta(seconds=limit)
        if _aware(job.updated_at) < cutoff:
            await _fail_job(db, job, message, export_cutoff=cutoff)
            recovered.append(job.id)

    if recovered:
        await db.commit()
        logger.warning(f"Failed {len(recovered)} stuck job(s): {recovered}")
    return recovered


async def recover_jobs_after_restart(db: AsyncSession) -> List[str]:
    """
    Fails the unfinished jobs that were running inside the API process. A restart kills those, so anything
    still "queued" or "processing" with runner == "inline" at startup was orphaned by it. Jobs handed to a
    Celery worker are not touched (they may still be running there). Assumes a single API instance.
    """
    candidates = (await db.execute(select(Job).where(Job.status.in_(["processing", "queued"])))).scalars().all()
    jobs = [j for j in candidates if (j.result_data or {}).get("runner") == RUNNER_INLINE]
    for job in jobs:
        await _fail_job(db, job, MSG_RESTART, export_cutoff=None)
    if jobs:
        await db.commit()
        logger.warning(f"Failed {len(jobs)} job(s) orphaned by a server restart")
    return [j.id for j in jobs]


async def run_job_reaper(stop: asyncio.Event, *, interval_seconds: float = 60.0) -> None:
    """Background loop: recovers stuck jobs every interval until `stop` is set. A failed pass never ends it."""
    from apps.api.src.db.session import AsyncSessionLocal

    while not stop.is_set():
        try:
            async with AsyncSessionLocal() as db:
                await recover_stuck_jobs(db)
        except Exception as ex:
            logger.error(f"Job recovery pass failed ({type(ex).__name__}): {ex}")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            pass
