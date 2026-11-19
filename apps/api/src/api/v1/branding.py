import logging
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.brand import BrandProfile
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.schemas.brand import (
    CreateBrandProfileRequest,
    UpdateBrandProfileRequest,
    BrandProfileResponse
)
from apps.api.src.core.security import get_current_user, get_optional_user
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, CaptionStyle, TrackType, Clip, Transition, TransitionType
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/branding", tags=["Brand Profiles & Creator Identity"])


async def validate_user_asset(db: AsyncSession, asset_id: Optional[str], user_id: str, field_name: str):
    if not asset_id:
        return
    stmt = select(Asset).where(Asset.id == asset_id, Asset.user_id == user_id)
    res = await db.execute(stmt)
    asset = res.scalar_one_or_none()
    if not asset:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} asset '{asset_id}' not found or unauthorized."
        )


@router.get("", response_model=List[BrandProfileResponse])
async def list_brand_profiles(
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Retrieves all reusable brand profiles owned by the authenticated user.
    """
    if not current_user:
        return []
    try:
        stmt = select(BrandProfile).where(BrandProfile.user_id == current_user.id).order_by(desc(BrandProfile.created_at))
        res = await db.execute(stmt)
        profiles = res.scalars().all()
        return [BrandProfileResponse.model_validate(p) for p in profiles]
    except Exception:
        logger.exception("Could not list brand profiles for user %s", current_user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not load your brand profiles right now. Please try again.",
        )


@router.post("", response_model=BrandProfileResponse, status_code=status.HTTP_201_CREATED)
async def create_brand_profile(
    payload: CreateBrandProfileRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Creates a new reusable brand profile (brand colors, fonts, logo, intro/outro).
    """
    await validate_user_asset(db, payload.logo_asset_id, current_user.id, "logo_asset_id")
    await validate_user_asset(db, payload.intro_asset_id, current_user.id, "intro_asset_id")
    await validate_user_asset(db, payload.outro_asset_id, current_user.id, "outro_asset_id")

    profile = BrandProfile(
        user_id=current_user.id,
        brand_name=payload.brand_name,
        logo_asset_id=payload.logo_asset_id,
        primary_color=payload.primary_color,
        secondary_color=payload.secondary_color,
        accent_color=payload.accent_color,
        font_family=payload.font_family,
        intro_asset_id=payload.intro_asset_id,
        outro_asset_id=payload.outro_asset_id
    )
    db.add(profile)
    await db.commit()
    await db.refresh(profile)
    return BrandProfileResponse.model_validate(profile)


@router.get("/{profile_id}", response_model=BrandProfileResponse)
async def get_brand_profile(
    profile_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Retrieves a single brand profile.
    """
    stmt = select(BrandProfile).where(BrandProfile.id == profile_id, BrandProfile.user_id == current_user.id)
    profile = (await db.execute(stmt)).scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brand profile not found")
    return BrandProfileResponse.model_validate(profile)


@router.put("/{profile_id}", response_model=BrandProfileResponse)
async def update_brand_profile(
    profile_id: str,
    payload: UpdateBrandProfileRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Updates an existing brand profile.
    """
    stmt = select(BrandProfile).where(BrandProfile.id == profile_id, BrandProfile.user_id == current_user.id)
    profile = (await db.execute(stmt)).scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brand profile not found")

    if payload.logo_asset_id is not None:
        await validate_user_asset(db, payload.logo_asset_id, current_user.id, "logo_asset_id")
        profile.logo_asset_id = payload.logo_asset_id
    if payload.intro_asset_id is not None:
        await validate_user_asset(db, payload.intro_asset_id, current_user.id, "intro_asset_id")
        profile.intro_asset_id = payload.intro_asset_id
    if payload.outro_asset_id is not None:
        await validate_user_asset(db, payload.outro_asset_id, current_user.id, "outro_asset_id")
        profile.outro_asset_id = payload.outro_asset_id

    if payload.brand_name is not None:
        profile.brand_name = payload.brand_name
    if payload.primary_color is not None:
        profile.primary_color = payload.primary_color
    if payload.secondary_color is not None:
        profile.secondary_color = payload.secondary_color
    if payload.accent_color is not None:
        profile.accent_color = payload.accent_color
    if payload.font_family is not None:
        profile.font_family = payload.font_family

    await db.commit()
    await db.refresh(profile)
    return BrandProfileResponse.model_validate(profile)


@router.delete("/{profile_id}")
async def delete_brand_profile(
    profile_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Deletes a brand profile.
    """
    stmt = select(BrandProfile).where(BrandProfile.id == profile_id, BrandProfile.user_id == current_user.id)
    profile = (await db.execute(stmt)).scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brand profile not found")

    await db.delete(profile)
    await db.commit()
    return {"status": "deleted", "profile_id": profile_id}


@router.post("/{profile_id}/apply-to-project/{project_id}")
async def apply_brand_to_project(
    profile_id: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Applies brand identity (colors, fonts, logo, intro/outro) to an existing project timeline.
    Non-destructively creates a new version of the timeline.
    """
    b_stmt = select(BrandProfile).where(BrandProfile.id == profile_id, BrandProfile.user_id == current_user.id)
    profile = (await db.execute(b_stmt)).scalar_one_or_none()
    if not profile:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Brand profile not found")

    p_stmt = select(Project).where(Project.id == project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active timeline not found")

    parsed_tl = TimelineData(**current_timeline.tracks_data)

    # 1. Update caption colors and fonts
    for track in parsed_tl.tracks:
        if track.cues:
            for cue in track.cues:
                curr_style = cue.style or CaptionStyle()
                s_dict = curr_style.model_dump()
                s_dict["font_family"] = profile.font_family
                s_dict["color"] = profile.primary_color
                s_dict["highlight_color"] = profile.accent_color
                cue.style = CaptionStyle(**s_dict)

    # 2. Add Intro clip if set and not already present
    if profile.intro_asset_id:
        v_track = next((t for t in parsed_tl.tracks if t.type == TrackType.VIDEO), None)
        if v_track and not any(c.asset_id == profile.intro_asset_id for c in v_track.clips):
            intro_dur = 3.0
            for t in parsed_tl.tracks:
                for c in t.clips:
                    c.timeline_in += intro_dur
                    c.timeline_out += intro_dur
                for cue in (t.cues or []):
                    cue.start += intro_dur
                    cue.end += intro_dur
            v_track.clips.insert(0, Clip(
                id=f"clip_brand_intro_{uuid.uuid4().hex[:6]}",
                asset_id=profile.intro_asset_id,
                timeline_in=0.0,
                timeline_out=intro_dur,
                source_in=0.0,
                source_out=intro_dur,
                speed=1.0,
                volume=1.0
            ))

    # 3. Add Outro clip if set and not already present
    if profile.outro_asset_id:
        v_track = next((t for t in parsed_tl.tracks if t.type == TrackType.VIDEO), None)
        if v_track and not any(c.asset_id == profile.outro_asset_id for c in v_track.clips):
            curr_max = max((c.timeline_out for t in parsed_tl.tracks for c in t.clips), default=10.0)
            outro_dur = 3.0
            v_track.clips.append(Clip(
                id=f"clip_brand_outro_{uuid.uuid4().hex[:6]}",
                asset_id=profile.outro_asset_id,
                timeline_in=curr_max,
                timeline_out=curr_max + outro_dur,
                source_in=0.0,
                source_out=outro_dur,
                speed=1.0,
                volume=1.0
            ))

    # Recalculate duration
    max_d = max(
        max((c.timeline_out for t in parsed_tl.tracks for c in t.clips), default=0.0),
        max((cue.end for t in parsed_tl.tracks for cue in (t.cues or [])), default=0.0)
    )
    parsed_tl.duration_seconds = max(1.0, round(max_d, 2))

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Applied brand profile '{profile.brand_name}'"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "applied",
        "brand_name": profile.brand_name,
        "timeline_id": new_tl_id,
        "version": next_version,
        "new_duration": parsed_tl.duration_seconds
    }

