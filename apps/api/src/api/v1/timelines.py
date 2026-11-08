import uuid
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.db.models.asset import Asset
from apps.api.src.schemas.timeline import (
    TimelineResponse, 
    TimelineUpdateRequest,
    TrimClipRequest,
    MuteRequest,
    CanvasUpdateRequest
)
from packages.timeline_spec.src.timeline_schema import TimelineData, AspectRatio
from apps.api.src.core.security import get_current_user

router = APIRouter(prefix="/timelines", tags=["Timelines"])


def calculate_timeline_duration(tracks_data: dict) -> float:
    max_duration = 0.0
    tracks = tracks_data.get("tracks", [])
    for track in tracks:
        for clip in track.get("clips", []):
            clip_end = float(clip.get("timeline_out", 0.0))
            if clip_end > max_duration:
                max_duration = clip_end
        for cue in track.get("cues", []):
            cue_end = float(cue.get("end", 0.0))
            if cue_end > max_duration:
                max_duration = cue_end
    return round(max_duration, 3)


@router.get("/by-project/{project_id}", response_model=TimelineResponse)
async def get_active_timeline(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == project_id, (Project.user_id == current_user.id) | (Project.user_id.is_(None)))
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    if project.active_timeline_id:
        t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
        t_result = await db.execute(t_stmt)
        timeline = t_result.scalar_one_or_none()
        if timeline:
            return timeline

    # Fallback to latest timeline by version
    latest_stmt = (
        select(Timeline)
        .where(Timeline.project_id == project.id)
        .order_by(desc(Timeline.version))
    )
    latest_result = await db.execute(latest_stmt)
    timeline = latest_result.scalars().first()
    if not timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No timeline found for this project")
    return timeline


@router.post("/by-project/{project_id}", response_model=TimelineResponse)
async def save_timeline_version(
    project_id: str,
    payload: TimelineUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == project_id, (Project.user_id == current_user.id) | (Project.user_id.is_(None)))
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    # Get latest version number
    v_stmt = (
        select(Timeline.version)
        .where(Timeline.project_id == project.id)
        .order_by(desc(Timeline.version))
    )
    v_result = await db.execute(v_stmt)
    last_version = v_result.scalars().first() or 0

    # Optimistic concurrency check: prevent silent overwrite of newer edits
    if payload.expected_version is not None and last_version != payload.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Timeline version conflict: Expected version {payload.expected_version}, but latest version is {last_version}. Please refresh to merge latest changes."
        )

    next_version = last_version + 1

    tracks_dict = payload.tracks_data.model_dump()
    duration = calculate_timeline_duration(tracks_dict)
    tracks_dict["duration_seconds"] = duration

    new_timeline_id = str(uuid.uuid4())
    timeline = Timeline(
        id=new_timeline_id,
        project_id=project.id,
        version=next_version,
        tracks_data=tracks_dict,
        duration_seconds=duration,
        change_summary=payload.change_summary or f"Version {next_version}"
    )

    db.add(timeline)
    project.active_timeline_id = new_timeline_id
    await db.commit()
    await db.refresh(timeline)
    return timeline


@router.get("/history/{project_id}", response_model=List[TimelineResponse])
async def get_timeline_history(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = (
        select(Timeline)
        .join(Project, Timeline.project_id == Project.id)
        .where(Timeline.project_id == project_id, (Project.user_id == current_user.id) | (Project.user_id.is_(None)))
        .order_by(desc(Timeline.version))
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/by-project/{project_id}/trim", response_model=TimelineResponse)
async def trim_clip(
    project_id: str,
    payload: TrimClipRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == project_id, (Project.user_id == current_user.id) | (Project.user_id.is_(None)))
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found or unauthorized")

    if payload.source_in < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="source_in cannot be negative")
    if payload.source_out <= payload.source_in:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="source_out must be greater than source_in")

    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    active_timeline = t_res.scalar_one_or_none()
    if not active_timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active timeline not found")

    tl_data = TimelineData(**active_timeline.tracks_data)
    target_clip = None
    for track in tl_data.tracks:
        for clip in track.clips:
            if clip.id == payload.clip_id:
                target_clip = clip
                break
        if target_clip:
            break

    if not target_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip not found on timeline")

    # Verify bounds with source asset if known
    a_stmt = select(Asset).where(Asset.id == target_clip.asset_id)
    a_res = await db.execute(a_stmt)
    asset = a_res.scalar_one_or_none()
    if asset and asset.duration_seconds and payload.source_out > (asset.duration_seconds + 0.05):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"source_out ({payload.source_out}s) exceeds source asset duration ({asset.duration_seconds}s)"
        )

    new_duration = (payload.source_out - payload.source_in) / target_clip.speed
    target_clip.source_in = payload.source_in
    target_clip.source_out = payload.source_out
    if payload.timeline_in is not None:
        target_clip.timeline_in = payload.timeline_in
        target_clip.timeline_out = payload.timeline_in + new_duration if payload.timeline_out is None else payload.timeline_out
    else:
        target_clip.timeline_out = target_clip.timeline_in + new_duration

    v_stmt = select(Timeline.version).where(Timeline.project_id == project.id).order_by(desc(Timeline.version))
    v_res = await db.execute(v_stmt)
    next_version = (v_res.scalars().first() or 0) + 1

    tracks_dict = tl_data.model_dump()
    duration = calculate_timeline_duration(tracks_dict)
    tracks_dict["duration_seconds"] = duration

    new_timeline_id = str(uuid.uuid4())
    new_tl = Timeline(
        id=new_timeline_id,
        project_id=project.id,
        version=next_version,
        tracks_data=tracks_dict,
        duration_seconds=duration,
        change_summary=f"Trim clip {target_clip.name or target_clip.id} to [{payload.source_in:.2f}s - {payload.source_out:.2f}s]"
    )
    db.add(new_tl)
    project.active_timeline_id = new_timeline_id
    await db.commit()
    await db.refresh(new_tl)
    return new_tl


@router.post("/by-project/{project_id}/mute", response_model=TimelineResponse)
async def toggle_mute(
    project_id: str,
    payload: MuteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == project_id, (Project.user_id == current_user.id) | (Project.user_id.is_(None)))
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found or unauthorized")

    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    active_timeline = t_res.scalar_one_or_none()
    if not active_timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active timeline not found")

    tl_data = TimelineData(**active_timeline.tracks_data)
    summary = "Updated audio settings"

    if payload.track_id:
        track = next((t for t in tl_data.tracks if t.id == payload.track_id), None)
        if not track:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Track not found")
        track.muted = payload.muted if payload.muted is not None else not track.muted
        summary = f"{'Muted' if track.muted else 'Unmuted'} track {track.name}"

    if payload.clip_id:
        found_clip = None
        for t in tl_data.tracks:
            for c in t.clips:
                if c.id == payload.clip_id:
                    found_clip = c
                    break
            if found_clip:
                break
        if not found_clip:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip not found")
        if payload.volume is not None:
            found_clip.volume = max(0.0, min(4.0, payload.volume))
            summary = f"Set clip {found_clip.name or found_clip.id} volume to {found_clip.volume:.1f}"
        elif payload.muted is not None:
            found_clip.volume = 0.0 if payload.muted else 1.0
            summary = f"{'Muted' if payload.muted else 'Unmuted'} clip {found_clip.name or found_clip.id}"

    v_stmt = select(Timeline.version).where(Timeline.project_id == project.id).order_by(desc(Timeline.version))
    v_res = await db.execute(v_stmt)
    next_version = (v_res.scalars().first() or 0) + 1

    tracks_dict = tl_data.model_dump()
    duration = calculate_timeline_duration(tracks_dict)
    tracks_dict["duration_seconds"] = duration

    new_timeline_id = str(uuid.uuid4())
    new_tl = Timeline(
        id=new_timeline_id,
        project_id=project.id,
        version=next_version,
        tracks_data=tracks_dict,
        duration_seconds=duration,
        change_summary=summary
    )
    db.add(new_tl)
    project.active_timeline_id = new_timeline_id
    await db.commit()
    await db.refresh(new_tl)
    return new_tl


@router.post("/by-project/{project_id}/canvas", response_model=TimelineResponse)
async def update_canvas(
    project_id: str,
    payload: CanvasUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == project_id, (Project.user_id == current_user.id) | (Project.user_id.is_(None)))
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found or unauthorized")

    valid_aspects = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350)}
    if payload.aspect_ratio not in valid_aspects:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported aspect ratio: {payload.aspect_ratio}")

    def_w, def_h = valid_aspects[payload.aspect_ratio]
    w = payload.width or def_w
    h = payload.height or def_h

    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    active_timeline = t_res.scalar_one_or_none()
    if not active_timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active timeline not found")

    tl_data = TimelineData(**active_timeline.tracks_data)
    tl_data.canvas.aspect_ratio = AspectRatio(payload.aspect_ratio)
    tl_data.canvas.width = w
    tl_data.canvas.height = h

    # Also update project attributes
    project.aspect_ratio = payload.aspect_ratio
    project.target_width = w
    project.target_height = h

    v_stmt = select(Timeline.version).where(Timeline.project_id == project.id).order_by(desc(Timeline.version))
    v_res = await db.execute(v_stmt)
    next_version = (v_res.scalars().first() or 0) + 1

    tracks_dict = tl_data.model_dump()
    duration = calculate_timeline_duration(tracks_dict)
    tracks_dict["duration_seconds"] = duration

    new_timeline_id = str(uuid.uuid4())
    new_tl = Timeline(
        id=new_timeline_id,
        project_id=project.id,
        version=next_version,
        tracks_data=tracks_dict,
        duration_seconds=duration,
        change_summary=f"Changed canvas to {payload.aspect_ratio} ({w}x{h})"
    )
    db.add(new_tl)
    project.active_timeline_id = new_timeline_id
    await db.commit()
    await db.refresh(new_tl)
    return new_tl

