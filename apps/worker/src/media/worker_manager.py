import os
import time
import glob
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Callable
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_

from apps.api.src.db.models.job import Job
from apps.api.src.db.models.export import Export
try:
    from apps.worker.src.config import worker_settings
    MAX_CONCURRENT_RENDERS = worker_settings.WORKER_CONCURRENCY
except Exception:
    MAX_CONCURRENT_RENDERS = int(os.getenv("WORKER_CONCURRENCY", os.getenv("MAX_CONCURRENT_RENDERS", "2")))

logger = logging.getLogger(__name__)

# Configurable worker concurrency limits (default 2 concurrent render jobs)
_render_semaphore = asyncio.Semaphore(MAX_CONCURRENT_RENDERS)
_active_renders: int = 0


class WorkerConcurrencyManager:
    """
    Coordinates worker queue concurrency, resource saturation limits,
    stale job recovery, and retry policies.
    """

    @classmethod
    def get_max_concurrency(cls) -> int:
        return MAX_CONCURRENT_RENDERS

    @classmethod
    def get_active_renders_count(cls) -> int:
        return _active_renders

    @classmethod
    async def acquire_render_slot(cls):
        global _active_renders
        await _render_semaphore.acquire()
        _active_renders += 1

    @classmethod
    def release_render_slot(cls):
        global _active_renders
        _active_renders = max(0, _active_renders - 1)
        try:
            _render_semaphore.release()
        except ValueError:
            pass

    @classmethod
    def classify_error(cls, exc: Exception) -> Dict[str, Any]:
        """
        Classifies an operational error as transient (recoverable via retry)
        or permanent (invalid user payload/format).
        """
        msg = str(exc).lower()
        transient_signatures = [
            "connection refused", "timeout", "temporarily unavailable",
            "resource deadlock", "network is unreachable", "connection reset",
            "temporary failure", "too many open files", "broken pipe", "reset"
        ]
        is_transient = (
            isinstance(exc, (ConnectionResetError, ConnectionRefusedError, TimeoutError, BrokenPipeError, OSError))
            or any(sig in msg for sig in transient_signatures)
        )
        return {
            "error_type": exc.__class__.__name__,
            "is_transient": is_transient,
            "retry_recommended": is_transient,
            "message": str(exc)[:300]
        }

    @classmethod
    async def execute_with_retry(
        cls,
        func: Callable,
        *args,
        max_retries: int = 3,
        initial_delay: float = 0.5,
        backoff_factor: float = 2.0,
        **kwargs
    ):
        """
        Executes a callable with exponential backoff on transient errors.
        Permanent errors fail fast.
        """
        attempt = 0
        current_delay = initial_delay

        while True:
            attempt += 1
            try:
                return await func(*args, **kwargs)
            except Exception as exc:
                classification = cls.classify_error(exc)
                if not classification["is_transient"] or attempt >= max_retries:
                    logger.error(f"Task failed after {attempt} attempts: {exc}")
                    raise exc

                logger.warning(
                    f"Transient failure (attempt {attempt}/{max_retries}): {exc}. "
                    f"Retrying in {current_delay:.2f}s..."
                )
                await asyncio.sleep(current_delay)
                current_delay *= backoff_factor

    @classmethod
    async def recover_stale_jobs(
        cls,
        db: AsyncSession,
        stale_threshold_seconds: int = 900
    ) -> List[str]:
        """
        Finds jobs stuck in 'processing' status where updated_at exceeds threshold.
        Safely marks them as failed to unblock projects without corrupting state.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_threshold_seconds)
        stmt = select(Job).where(
            Job.status == "processing",
            Job.updated_at < cutoff
        )
        res = await db.execute(stmt)
        stale_jobs = res.scalars().all()
        recovered_ids = []

        for job in stale_jobs:
            job.status = "failed"
            job.error_message = f"Job timed out after exceeding {stale_threshold_seconds}s limit."
            recovered_ids.append(job.id)

            # Also update associated exports if rendering
            if job.task_type == "RENDER":
                e_stmt = select(Export).where(
                    Export.project_id == job.project_id,
                    Export.status == "rendering"
                )
                e_res = await db.execute(e_stmt)
                for exp in e_res.scalars().all():
                    exp.status = "failed"
                    exp.error_message = "Render worker timed out."

        if recovered_ids:
            await db.commit()
            logger.info(f"Recovered {len(recovered_ids)} stale jobs: {recovered_ids}")

        return recovered_ids

    @classmethod
    def cleanup_orphaned_temp_files(
        cls,
        temp_dir: Optional[str] = None,
        max_age_seconds: int = 86400
    ) -> Dict[str, Any]:
        """
        Safely cleans up orphaned temporary upload chunks and rendering output artifacts
        older than max_age_seconds.
        Strictly preserves original user assets in persistent storage.
        """
        import tempfile
        base_temp = temp_dir or tempfile.gettempdir()
        now = time.time()
        deleted_count = 0
        reclaimed_bytes = 0

        # Patterns for temporary chunks and render artifacts
        patterns = [
            os.path.join(base_temp, "omnicut_chunk_uploads", "assembly_*"),
            os.path.join(base_temp, "output_*.mp4"),
            os.path.join(base_temp, "*.mp4.srt")
        ]

        for pat in patterns:
            for file_path in glob.glob(pat):
                try:
                    if os.path.isfile(file_path):
                        mtime = os.path.getmtime(file_path)
                        if now - mtime > max_age_seconds:
                            size = os.path.getsize(file_path)
                            os.remove(file_path)
                            deleted_count += 1
                            reclaimed_bytes += size
                except OSError as e:
                    logger.debug(f"Could not remove temp file {file_path}: {e}")

        return {
            "deleted_files_count": deleted_count,
            "reclaimed_bytes": reclaimed_bytes,
            "reclaimed_mb": round(reclaimed_bytes / (1024 * 1024), 2)
        }

