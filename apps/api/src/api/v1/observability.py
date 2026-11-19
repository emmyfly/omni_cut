import os
import shutil
import logging
from typing import Dict, Any, List
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.job import Job
from apps.api.src.core.security import get_current_user, require_admin
from apps.worker.src.media.worker_manager import WorkerConcurrencyManager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/observability", tags=["Observability & System Reliability"])


@router.get("/metrics")
async def get_system_metrics(
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_admin)
):
    """
    Returns real operational metrics: system resources, job queue depths,
    active render tasks, and worker concurrency limits. Admin only: it exposes
    host capacity and job counts across all users.
    """
    # 1. Host Resources
    cpu_count = os.cpu_count() or 1
    disk_usage = shutil.disk_usage("/")
    disk_total_gb = round(disk_usage.total / (1024 ** 3), 2)
    disk_free_gb = round(disk_usage.free / (1024 ** 3), 2)
    disk_used_pct = round((disk_usage.used / disk_usage.total) * 100, 1)

    # Memory via /proc/meminfo if available
    mem_total_mb = 0.0
    mem_avail_mb = 0.0
    try:
        with open("/proc/meminfo", "r") as f:
            lines = f.readlines()
            for line in lines:
                if line.startswith("MemTotal:"):
                    mem_total_mb = round(int(line.split()[1]) / 1024, 1)
                elif line.startswith("MemAvailable:"):
                    mem_avail_mb = round(int(line.split()[1]) / 1024, 1)
    except Exception:
        pass

    # 2. Database Job Queue Metrics
    status_stmt = select(Job.status, func.count(Job.id)).group_by(Job.status)
    status_res = await db.execute(status_stmt)
    status_counts = dict(status_res.all())

    queued_count = status_counts.get("queued", 0)
    processing_count = status_counts.get("processing", 0)
    completed_count = status_counts.get("completed", 0)
    failed_count = status_counts.get("failed", 0)
    cancelled_count = status_counts.get("cancelled", 0)
    total_jobs = sum(status_counts.values())

    error_rate = 0.0
    if total_jobs > 0:
        error_rate = round((failed_count / total_jobs) * 100, 2)

    return {
        "status": "operational",
        "system_resources": {
            "cpu_cores": cpu_count,
            "memory_total_mb": mem_total_mb,
            "memory_available_mb": mem_avail_mb,
            "disk_total_gb": disk_total_gb,
            "disk_free_gb": disk_free_gb,
            "disk_used_percent": disk_used_pct
        },
        "worker_fleet": {
            "max_concurrent_renders": WorkerConcurrencyManager.get_max_concurrency(),
            "active_renders": WorkerConcurrencyManager.get_active_renders_count(),
            "concurrency_headroom": max(0, WorkerConcurrencyManager.get_max_concurrency() - WorkerConcurrencyManager.get_active_renders_count())
        },
        "queue_metrics": {
            "total_jobs": total_jobs,
            "queued": queued_count,
            "processing": processing_count,
            "completed": completed_count,
            "failed": failed_count,
            "cancelled": cancelled_count,
            "error_rate_percent": error_rate
        }
    }


@router.post("/recover-stale-jobs")
async def recover_stale_jobs(
    timeout_seconds: int = Query(900, ge=60, description="Jobs processing longer than this are considered timed out"),
    db: AsyncSession = Depends(get_db),
    admin_user: User = Depends(require_admin)
):
    """
    Detects and transitions stale processing jobs to failed state, unblocking project queues.
    """
    recovered_ids = await WorkerConcurrencyManager.recover_stale_jobs(db, timeout_seconds)
    return {
        "status": "success",
        "recovered_count": len(recovered_ids),
        "recovered_job_ids": recovered_ids
    }


@router.post("/cleanup-temp")
async def cleanup_temporary_files(
    max_age_seconds: int = Query(86400, ge=300, description="Delete temporary files older than this (default 24h)"),
    admin_user: User = Depends(require_admin)
):
    """
    Safely purges orphaned chunk assemblies and temp render files older than threshold.
    Original media assets are never touched.
    """
    cleanup_res = WorkerConcurrencyManager.cleanup_orphaned_temp_files(max_age_seconds=max_age_seconds)
    return {
        "status": "success",
        **cleanup_res
    }

