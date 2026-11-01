from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.job import Job
from apps.api.src.schemas.job import JobResponse
from apps.api.src.core.security import get_current_user

router = APIRouter(prefix="/jobs", tags=["Jobs & Processing"])


@router.get("/{job_id}", response_model=JobResponse)
async def get_job_status(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = (
        select(Job)
        .join(Project, Job.project_id == Project.id)
        .where(Job.id == job_id, Project.user_id == current_user.id)
    )
    result = await db.execute(stmt)
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job

