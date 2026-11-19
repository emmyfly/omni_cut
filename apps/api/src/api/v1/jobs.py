from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job
from apps.api.src.schemas.job import JobResponse
from apps.api.src.core.security import get_current_user, is_admin

router = APIRouter(prefix="/jobs", tags=["Jobs & Processing"])


async def _user_owns_job(db: AsyncSession, job: Job, user: User) -> bool:
    """
    Ownership is derived from the job's project. Library-level jobs (no project,
    e.g. ingest of an unattached asset) are resolved through the asset recorded
    in result_data. Jobs whose owner cannot be determined are visible to admins only.
    """
    if job.project_id:
        stmt = select(Project.id).where(Project.id == job.project_id, Project.user_id == user.id)
        return (await db.execute(stmt)).scalar_one_or_none() is not None

    asset_id = (job.result_data or {}).get("asset_id") if isinstance(job.result_data, dict) else None
    if asset_id:
        stmt = select(Asset.id).where(Asset.id == asset_id, Asset.user_id == user.id)
        return (await db.execute(stmt)).scalar_one_or_none() is not None
    return False


@router.get("/{job_id}", response_model=JobResponse)
async def get_job_status(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    job = (await db.execute(select(Job).where(Job.id == job_id))).scalar_one_or_none()
    if not job or not (is_admin(current_user) or await _user_owns_job(db, job, current_user)):
        # Same response for missing and foreign jobs so ids can't be probed.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job
