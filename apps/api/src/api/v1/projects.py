import uuid
import logging
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.schemas.project import ProjectCreate, ProjectUpdate, ProjectResponse
from apps.api.src.core.security import get_current_user, get_optional_user
from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.get("", response_model=List[ProjectResponse])
async def list_projects(
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    if not current_user:
        if settings.REQUIRE_AUTH:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not validate credentials")
        return []
    try:
        stmt = (
            select(Project)
            .where(Project.user_id == current_user.id)
            .order_by(desc(Project.created_at))
        )
        result = await db.execute(stmt)
        return result.scalars().all()
    except Exception:
        # Never answer with an empty list here: that is indistinguishable from "you have no projects".
        logger.exception("Could not list projects for user %s", current_user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not load your projects right now. Please try again.",
        )


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    project_in: ProjectCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    project_id = str(uuid.uuid4())
    timeline_id = str(uuid.uuid4())
    
    # Calculate dimensions based on aspect ratio
    width, height = project_in.target_width, project_in.target_height
    if project_in.aspect_ratio == "9:16":
        width, height = 1080, 1920
    elif project_in.aspect_ratio == "1:1":
        width, height = 1080, 1080
    elif project_in.aspect_ratio == "4:5":
        width, height = 1080, 1350

    initial_tracks_data = {
        "version": 1,
        "canvas": {
            "width": width,
            "height": height,
            "fps": project_in.target_fps,
            "aspect_ratio": project_in.aspect_ratio
        },
        "duration_seconds": 0.0,
        "tracks": [
            {
                "id": "trk_video_1",
                "name": "Video Track 1",
                "type": "video",
                "muted": False,
                "locked": False,
                "order": 0,
                "clips": []
            },
            {
                "id": "trk_audio_1",
                "name": "Audio Track 1",
                "type": "audio",
                "muted": False,
                "locked": False,
                "order": 1,
                "clips": []
            },
            {
                "id": "trk_caption_1",
                "name": "Captions",
                "type": "caption",
                "muted": False,
                "locked": False,
                "order": 2,
                "clips": [],
                "cues": []
            }
        ]
    }

    initial_timeline = Timeline(
        id=timeline_id,
        project_id=project_id,
        version=1,
        tracks_data=initial_tracks_data,
        duration_seconds=0.0,
        change_summary="Initial project creation"
    )

    project = Project(
        id=project_id,
        user_id=current_user.id,
        title=project_in.title,
        description=project_in.description,
        target_width=width,
        target_height=height,
        target_fps=project_in.target_fps,
        aspect_ratio=project_in.aspect_ratio,
        active_timeline_id=timeline_id
    )

    db.add(project)
    db.add(initial_timeline)
    await db.commit()
    await db.refresh(project)
    return project


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == project_id, Project.user_id == current_user.id)
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: str,
    project_update: ProjectUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == project_id, Project.user_id == current_user.id)
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    
    update_data = project_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(project, field, value)
        
    await db.commit()
    await db.refresh(project)
    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == project_id, Project.user_id == current_user.id)
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    
    await db.delete(project)
    await db.commit()
    return None

