import uuid
import logging
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.template import VideoTemplate
from apps.api.src.db.models.brand import BrandProfile
from apps.api.src.schemas.template import (
    CreateTemplateRequest,
    TemplateResponse,
    InstantiateTemplateRequest,
    InstantiateTemplateResponse
)
from apps.api.src.core.security import get_current_user, get_optional_user
from apps.worker.src.media.template_engine import TemplateEngine, BUILT_IN_TEMPLATES
from packages.timeline_spec.src.timeline_schema import TimelineData

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/templates", tags=["Templates & Creator Workflows"])


@router.get("", response_model=List[TemplateResponse])
async def list_templates(
    category: Optional[str] = Query(None, description="Filter by category"),
    aspect_ratio: Optional[str] = Query(None, description="Filter by aspect ratio"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Lists all available templates: both built-in system templates
    and custom templates saved by the authenticated user.
    """
    results: List[TemplateResponse] = []

    # 1. Collect built-in system templates
    for t in BUILT_IN_TEMPLATES:
        if category and t["category"].lower() != category.lower():
            continue
        if aspect_ratio and t["recommended_aspect_ratio"] != aspect_ratio:
            continue

        results.append(TemplateResponse(
            id=t["id"],
            title=t["title"],
            category=t["category"],
            description=t.get("description"),
            thumbnail_url=t.get("thumbnail_url"),
            recommended_aspect_ratio=t["recommended_aspect_ratio"],
            recommended_duration_seconds=t["recommended_duration_seconds"],
            tags=t.get("tags", []),
            placeholders=t.get("placeholders", []),
            tracks_template=t.get("tracks_template", {}),
            is_system=True,
            brand_overrides_supported=t.get("brand_overrides_supported", True),
            user_id=None
        ))

    # 2. Collect user-saved custom templates
    try:
        if current_user:
            stmt = select(VideoTemplate).where(
                (VideoTemplate.user_id == current_user.id) | (VideoTemplate.is_system == True)
            ).order_by(desc(VideoTemplate.created_at))
        else:
            stmt = select(VideoTemplate).where(
                VideoTemplate.is_system == True
            ).order_by(desc(VideoTemplate.created_at))

        if category:
            stmt = stmt.where(VideoTemplate.category == category)
        if aspect_ratio:
            stmt = stmt.where(VideoTemplate.recommended_aspect_ratio == aspect_ratio)

        db_res = await db.execute(stmt)
        custom_templates = db_res.scalars().all()

        for ct in custom_templates:
            results.append(TemplateResponse(
                id=ct.id,
                title=ct.title,
                category=ct.category,
                description=ct.description,
                thumbnail_url=ct.thumbnail_url,
                recommended_aspect_ratio=ct.recommended_aspect_ratio,
                recommended_duration_seconds=ct.recommended_duration_seconds,
                tags=ct.tags or [],
                placeholders=ct.placeholders or [],
                tracks_template=ct.tracks_template or {},
                is_system=ct.is_system,
                brand_overrides_supported=ct.brand_overrides_supported,
                user_id=ct.user_id
            ))
    except Exception as ex:
        logger.warning(f"Could not load custom templates from database: {ex}")

    return results


@router.get("/{template_id}", response_model=TemplateResponse)
async def get_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Retrieves full details and placeholder schema for a template.
    """
    # Check built-in templates
    built_in = TemplateEngine.get_template_by_id(template_id)
    if built_in:
        return TemplateResponse(
            id=built_in["id"],
            title=built_in["title"],
            category=built_in["category"],
            description=built_in.get("description"),
            thumbnail_url=built_in.get("thumbnail_url"),
            recommended_aspect_ratio=built_in["recommended_aspect_ratio"],
            recommended_duration_seconds=built_in["recommended_duration_seconds"],
            tags=built_in.get("tags", []),
            placeholders=built_in.get("placeholders", []),
            tracks_template=built_in.get("tracks_template", {}),
            is_system=True,
            brand_overrides_supported=built_in.get("brand_overrides_supported", True),
            user_id=None
        )

    # Check user templates in database
    if current_user:
        stmt = select(VideoTemplate).where(
            VideoTemplate.id == template_id,
            (VideoTemplate.user_id == current_user.id) | (VideoTemplate.is_system == True)
        )
    else:
        stmt = select(VideoTemplate).where(
            VideoTemplate.id == template_id,
            VideoTemplate.is_system == True
        )
    res = await db.execute(stmt)
    tmpl = res.scalar_one_or_none()
    if not tmpl:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found or unauthorized")

    return TemplateResponse.model_validate(tmpl)


@router.post("", response_model=TemplateResponse, status_code=status.HTTP_201_CREATED)
async def create_user_template(
    payload: CreateTemplateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Saves a user-created template, either from an existing project timeline or direct payload.
    """
    tracks_data = payload.tracks_template
    duration = payload.recommended_duration_seconds
    ratio = payload.recommended_aspect_ratio

    if payload.project_id:
        p_stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
        proj = (await db.execute(p_stmt)).scalar_one_or_none()
        if not proj:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source project not found")

        t_stmt = select(Timeline).where(Timeline.id == proj.active_timeline_id)
        timeline = (await db.execute(t_stmt)).scalar_one_or_none()
        if timeline:
            tracks_data = timeline.tracks_data
            duration = timeline.duration_seconds
            ratio = proj.aspect_ratio

    if not tracks_data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="tracks_template or project_id required")

    new_tmpl = VideoTemplate(
        user_id=current_user.id,
        is_system=False,
        category=payload.category,
        title=payload.title,
        description=payload.description,
        recommended_aspect_ratio=ratio,
        recommended_duration_seconds=duration,
        tags=payload.tags,
        placeholders=payload.placeholders,
        tracks_template=tracks_data,
        brand_overrides_supported=True
    )
    db.add(new_tmpl)
    await db.commit()
    await db.refresh(new_tmpl)

    return TemplateResponse.model_validate(new_tmpl)


@router.delete("/{template_id}")
async def delete_user_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Deletes a user-created template. Built-in system templates cannot be deleted.
    """
    stmt = select(VideoTemplate).where(VideoTemplate.id == template_id, VideoTemplate.user_id == current_user.id)
    tmpl = (await db.execute(stmt)).scalar_one_or_none()
    if not tmpl:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Custom template not found or unauthorized")

    if tmpl.is_system:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="System templates cannot be deleted")

    await db.delete(tmpl)
    await db.commit()
    return {"status": "deleted", "template_id": template_id}


@router.post("/{template_id}/instantiate", response_model=InstantiateTemplateResponse)
async def instantiate_template(
    template_id: str,
    payload: InstantiateTemplateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Customizes and instantiates a template into a new executable, non-destructive project.
    Validates user assets and integrates branding profiles if requested.
    """
    # 1. Retrieve template
    built_in = TemplateEngine.get_template_by_id(template_id)
    template_data = built_in

    if not template_data:
        stmt = select(VideoTemplate).where(
            VideoTemplate.id == template_id,
            (VideoTemplate.user_id == current_user.id) | (VideoTemplate.is_system == True)
        )
        db_tmpl = (await db.execute(stmt)).scalar_one_or_none()
        if db_tmpl:
            template_data = {
                "id": db_tmpl.id,
                "title": db_tmpl.title,
                "category": db_tmpl.category,
                "recommended_aspect_ratio": db_tmpl.recommended_aspect_ratio,
                "recommended_duration_seconds": db_tmpl.recommended_duration_seconds,
                "placeholders": db_tmpl.placeholders,
                "tracks_template": db_tmpl.tracks_template
            }

    if not template_data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")

    # 2. Validate all replacement assets belong to user
    payload.media_replacements = {k: v for k, v in payload.media_replacements.items() if v and str(v).strip()}
    asset_ids = list(payload.media_replacements.values())
    asset_durations = {}
    if asset_ids:
        a_stmt = select(Asset).where(
            Asset.id.in_(asset_ids),
            (Asset.user_id == current_user.id) | (Asset.user_id.is_(None))
        )
        user_assets = (await db.execute(a_stmt)).scalars().all()
        found_ids = {a.id for a in user_assets}
        for aid in asset_ids:
            if aid not in found_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Replacement asset '{aid}' not found or does not belong to you."
                )
        for a in user_assets:
            asset_durations[a.id] = a.duration_seconds

    # 3. Retrieve Brand Profile if specified
    brand_dict = None
    applied_brand_name = None
    if payload.brand_profile_id:
        b_stmt = select(BrandProfile).where(
            BrandProfile.id == payload.brand_profile_id,
            BrandProfile.user_id == current_user.id
        )
        bp = (await db.execute(b_stmt)).scalar_one_or_none()
        if bp:
            applied_brand_name = bp.brand_name
            brand_dict = {
                "brand_name": bp.brand_name,
                "primary_color": bp.primary_color,
                "secondary_color": bp.secondary_color,
                "accent_color": bp.accent_color,
                "font_family": bp.font_family,
                "logo_asset_id": bp.logo_asset_id,
                "intro_asset_id": bp.intro_asset_id,
                "outro_asset_id": bp.outro_asset_id
            }
            # Fetch intro/outro duration if set
            extra_ids = [bp.intro_asset_id, bp.outro_asset_id]
            extra_ids = [e for e in extra_ids if e]
            if extra_ids:
                e_stmt = select(Asset).where(Asset.id.in_(extra_ids), Asset.user_id == current_user.id)
                e_assets = (await db.execute(e_stmt)).scalars().all()
                for ea in e_assets:
                    asset_durations[ea.id] = ea.duration_seconds

    # 4. Instantiate Template into TimelineData
    compiled_timeline = TemplateEngine.instantiate_template(
        template_data=template_data,
        media_replacements=payload.media_replacements,
        text_replacements=payload.text_replacements,
        brand_profile=brand_dict,
        aspect_ratio_override=payload.aspect_ratio,
        asset_duration_map=asset_durations
    )

    # 5. Create new Project and active Timeline
    new_proj_id = str(uuid.uuid4())
    new_tl_id = str(uuid.uuid4())
    ratio_val = compiled_timeline.canvas.aspect_ratio.value

    project = Project(
        id=new_proj_id,
        user_id=current_user.id,
        title=payload.project_title,
        description=f"Created from template: {template_data.get('title')}",
        aspect_ratio=ratio_val,
        target_width=compiled_timeline.canvas.width,
        target_height=compiled_timeline.canvas.height,
        target_fps=compiled_timeline.canvas.fps or 30.0,
        active_timeline_id=new_tl_id
    )
    db.add(project)

    timeline_record = Timeline(
        id=new_tl_id,
        project_id=new_proj_id,
        version=1,
        tracks_data=compiled_timeline.model_dump(),
        duration_seconds=compiled_timeline.duration_seconds,
        change_summary=f"Initialized from template '{template_data.get('title')}'"
    )
    db.add(timeline_record)

    # Attach replacement assets to project
    for aid in asset_ids:
        a_stmt = select(Asset).where(
            Asset.id == aid,
            (Asset.user_id == current_user.id) | (Asset.user_id.is_(None))
        )
        a_obj = (await db.execute(a_stmt)).scalar_one_or_none()
        if a_obj:
            a_obj.project_id = new_proj_id

    await db.commit()
    await db.refresh(project)

    return InstantiateTemplateResponse(
        status="created",
        project_id=new_proj_id,
        title=project.title,
        timeline_id=new_tl_id,
        duration_seconds=compiled_timeline.duration_seconds,
        aspect_ratio=ratio_val,
        tracks_count=len(compiled_timeline.tracks),
        applied_branding=applied_brand_name
    )

