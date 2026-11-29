import os
import uuid
import logging
import tempfile
from typing import List, Dict, Any, Optional
from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.db.models.export import Export
from apps.api.src.db.models.job import Job
from apps.api.src.db.models.edit_plan import EditPlan
from apps.api.src.schemas.timeline import TimelineResponse
from apps.api.src.schemas.job import JobResponse
from apps.api.src.schemas.export import (
    SubmitRenderJobRequest,
    SubmitRenderJobResponse,
    ExportResponse
)
from apps.worker.src.tasks.render import run_render_logic, render_timeline_task
from apps.api.src.schemas.edit_plan import (
    GeneratePlanRequest,
    EditPlanResponse,
    EditPlanActionResponse,
    ApplyPlanResponse,
    UpdateCaptionCueRequest,
    SmartRecommendationsResponse,
    AddCaptionCueRequest,
    SplitCaptionCueRequest,
    MergeCaptionCuesRequest,
    UpdateCaptionStyleRequest,
    ImportSubtitlesRequest,
    TranslateSubtitlesRequest,
    UpdateSpeakerLabelRequest
)
from apps.api.src.services.storage_service import get_storage_service
from apps.api.src.core.security import get_current_user
from apps.api.src.core.config import settings
from apps.api.src.core.rate_limit import rate_limit_render, rate_limit_expensive
from apps.api.src.ai.provider_factory import get_ai_provider
from apps.api.src.ai.compiler import EditPlanCompiler

from packages.timeline_spec.src.timeline_schema import TimelineData, CaptionCue, CaptionStyle, TrackType, Track
from apps.worker.src.media.silence_detector import SilenceDetector
from apps.worker.src.media.offload import run_blocking
from apps.worker.src.media.timeline_ops import TimelineOperations
from apps.worker.src.media.caption_generator import CaptionGenerator
from apps.worker.src.media.caption_exporter import CaptionExporter
from apps.worker.src.media.subtitle_parser import SubtitleParser, SubtitleParseError
from apps.worker.src.media.caption_qc import CaptionQualityChecker
from apps.worker.src.media.translation_service import TranslationService, TranslationUnavailable
from apps.worker.src.media.smart_recommender import SmartRecommender
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine
from apps.worker.src.media.noise_reducer import NoiseReducer
from apps.worker.src.media.format_presets import FormatPresetManager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/edits", tags=["Video Editing Operations"])


class SilenceRemovalRequest(BaseModel):
    project_id: str
    asset_id: str
    noise_threshold_db: float = Field(-30.0, ge=-60.0, le=-10.0)
    min_silence_duration: float = Field(0.7, ge=0.2, le=5.0)


class SilenceRemovalResponse(BaseModel):
    timeline: TimelineResponse
    cuts_count: int
    saved_seconds: float
    new_duration: float


class GenerateCaptionsRequest(BaseModel):
    project_id: str
    asset_id: str
    sample_text: Optional[str] = Field(None, max_length=5000)  # the user's own script
    style_preset: Optional[str] = "pop"


class RenderExportRequest(BaseModel):
    project_id: str
    preset: str = "fast"
    crf: int = 22
    audio_bitrate: str = "192k"
    enable_denoise: bool = False


class RenderExportResponse(BaseModel):
    export_id: str
    download_url: str
    file_size_mb: float
    duration_seconds: float
    width: int
    height: int


class NoiseReductionRequest(BaseModel):
    project_id: str
    asset_id: str
    noise_reduction_db: float = Field(12.0, ge=1.0, le=40.0)
    noise_floor_db: float = Field(-50.0, ge=-80.0, le=-20.0)


class NoiseReductionResponse(BaseModel):
    asset_id: str
    processed_storage_key: str
    message: str


class FormatPresetRequest(BaseModel):
    project_id: str
    preset: str = Field(..., description="Target aspect ratio preset (e.g. '9:16', '1:1', '16:9', '4:5')")


class FormatPresetResponse(BaseModel):
    timeline: TimelineResponse
    preset_name: str
    dimensions: str
    aspect_ratio: str


@router.post("/remove-silence", response_model=SilenceRemovalResponse)
async def remove_silence(
    payload: SilenceRemovalRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    # Verify project
    stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
    res = await db.execute(stmt)
    project = res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Verify asset
    a_stmt = select(Asset).where(Asset.id == payload.asset_id, Asset.project_id == project.id)
    a_res = await db.execute(a_stmt)
    asset = a_res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    # Get active timeline
    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    current_timeline = t_res.scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Active timeline not found")

    storage = get_storage_service()

    # Detect silences in media
    with tempfile.TemporaryDirectory() as temp_dir:
        local_media = os.path.join(temp_dir, f"asset_{asset.id}.mp4")
        await storage.download_to_file(asset.storage_key, local_media)

        silences = await run_blocking(
            SilenceDetector.detect_silence,
            local_media,
            noise_threshold_db=payload.noise_threshold_db,
            min_silence_duration=payload.min_silence_duration
        )

    # Apply timeline excision
    parsed_tl = TimelineData(**current_timeline.tracks_data)
    new_tl_data, stats = TimelineOperations.excise_silence_from_timeline(
        timeline=parsed_tl,
        asset_id=asset.id,
        silence_intervals=silences,
        min_silence_threshold=payload.min_silence_duration
    )

    # Save new timeline version
    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=new_tl_data.model_dump(),
        duration_seconds=new_tl_data.duration_seconds,
        change_summary=f"Auto-removed {stats['cuts_count']} silences (saved {stats['saved_seconds']}s)"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return SilenceRemovalResponse(
        timeline=new_timeline,
        cuts_count=stats["cuts_count"],
        saved_seconds=stats["saved_seconds"],
        new_duration=stats["new_duration"]
    )


@router.post("/generate-captions", response_model=TimelineResponse)
async def generate_captions(
    payload: GenerateCaptionsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    # There is no speech recognition yet, so the words must come from the user. Without them we refuse
    # rather than invent captions (the old behaviour put a fixed marketing sentence on every video).
    script = (payload.sample_text or "").strip()
    if not script and not settings.ALLOW_PLACEHOLDER_AI:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=(
                "Automatic captions from speech are not available yet. "
                "Provide your script in 'sample_text' to create evenly timed captions."
            ),
        )

    stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
    res = await db.execute(stmt)
    project = res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    current_timeline = t_res.scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    parsed_tl = TimelineData(**current_timeline.tracks_data)

    # Spread the words evenly over the timeline. This is NOT aligned to the speech.
    total_dur = max(2.0, parsed_tl.duration_seconds)
    sample_phrase = script or "Welcome to OmniCut Studio. The premier African AI video editing suite."
    words = sample_phrase.split()
    word_duration = total_dur / len(words)

    word_items = []
    for idx, w in enumerate(words):
        start = idx * word_duration
        end = start + word_duration * 0.85
        word_items.append({"word": w, "start": start, "end": end})

    cues = CaptionGenerator.group_words_into_cues(
        word_items,
        max_words_per_cue=4,
        style=CaptionStyle(
            font_family="Inter",
            font_size=44,
            color="#FFFFFF",
            highlight_color="#FFD700",
            animation="pop"
        )
    )

    new_tl_data = CaptionGenerator.attach_cues_to_timeline(parsed_tl, cues)

    # Save new timeline version
    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=new_tl_data.model_dump(),
        duration_seconds=new_tl_data.duration_seconds,
        change_summary=(
            f"Generated {len(cues)} caption cues from your script (evenly timed, not aligned to speech)"
            if script else f"Generated {len(cues)} auto-caption cues"
        )
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return new_timeline


@router.post("/render-export", response_model=RenderExportResponse, dependencies=[Depends(rate_limit_render)])
async def render_export(
    payload: RenderExportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
    res = await db.execute(stmt)
    project = res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    current_timeline = t_res.scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    # Fetch all project assets
    a_stmt = select(Asset).where(Asset.project_id == project.id)
    a_res = await db.execute(a_stmt)
    assets = a_res.scalars().all()
    storage = get_storage_service()

    with tempfile.TemporaryDirectory() as temp_dir:
        asset_file_map: Dict[str, str] = {}
        for a in assets:
            local_path = os.path.join(temp_dir, f"asset_{a.id}_{a.file_name}")
            await storage.download_to_file(a.storage_key, local_path)
            asset_file_map[a.id] = local_path

        export_id = str(uuid.uuid4())
        rendered_output_path = os.path.join(temp_dir, f"export_{export_id}.mp4")

        parsed_tl = TimelineData(**current_timeline.tracks_data)
        out_info = await run_blocking(
            FFmpegRenderEngine.render_timeline,
            timeline=parsed_tl,
            asset_file_map=asset_file_map,
            output_file_path=rendered_output_path,
            target_preset=payload.preset,
            target_crf=payload.crf,
            target_audio_bitrate=payload.audio_bitrate,
            enable_denoise=payload.enable_denoise
        )

        export_storage_key = f"projects/{project.id}/exports/export_{export_id}.mp4"
        await storage.save_local_file(export_storage_key, rendered_output_path, content_type="video/mp4")
        file_size_mb = round(os.path.getsize(rendered_output_path) / (1024 * 1024), 2)
        download_url = await storage.get_download_url(export_storage_key)

        export_record = Export(
            id=export_id,
            project_id=project.id,
            timeline_id=current_timeline.id,
            storage_key=export_storage_key,
            width=out_info.get("width", project.target_width),
            height=out_info.get("height", project.target_height),
            duration_seconds=out_info.get("duration", current_timeline.duration_seconds),
            file_size_mb=file_size_mb,
            status="ready"
        )
        db.add(export_record)
        await db.commit()

    return RenderExportResponse(
        export_id=export_id,
        download_url=download_url,
        file_size_mb=file_size_mb,
        duration_seconds=out_info.get("duration", 0.0),
        width=out_info.get("width", project.target_width),
        height=out_info.get("height", project.target_height)
    )


# ── Asynchronous Background Rendering Jobs (Phase 9) ─────────────

@router.post("/render-jobs", response_model=SubmitRenderJobResponse, dependencies=[Depends(rate_limit_render)])
async def submit_render_job(
    payload: SubmitRenderJobRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Initiates an asynchronous background video rendering job for a project timeline.
    Returns immediately with a job ID for progress polling.
    """
    # 1. Verify project ownership
    stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
    project = (await db.execute(stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    timeline_id = payload.timeline_id or project.active_timeline_id
    t_stmt = select(Timeline).where(Timeline.id == timeline_id, Timeline.project_id == project.id)
    timeline_record = (await db.execute(t_stmt)).scalar_one_or_none()
    if not timeline_record:
        raise HTTPException(status_code=404, detail="Timeline not found")
    if payload.target_size_mb:
        # Refuse a size that cannot work now, instead of rendering for minutes and failing later.
        from apps.worker.src.media.size_budget import plan_size_budget, SizeBudgetError
        audio_kbps = int("".join(ch for ch in (payload.audio_bitrate or "128k") if ch.isdigit()) or 128)
        try:
            plan_size_budget(int(payload.target_size_mb * 1_000_000),
                             max(float(timeline_record.duration_seconds or 0), 0.1), audio_kbps)
        except SizeBudgetError as e:
            raise HTTPException(status_code=422, detail=str(e))

    # Without an export worker the render runs on this (small) server: refuse what it cannot finish,
    # and use the light settings below for the rest (see apps/worker/src/media/light_export.py).
    from apps.api.src.services.worker_presence import worker_available
    from apps.worker.src.config import worker_settings
    from apps.worker.src.media import light_export
    worker_up = await worker_available(worker_settings.QUEUE_RENDER)
    if not worker_up and float(timeline_record.duration_seconds or 0) > light_export.MAX_SECONDS:
        raise HTTPException(status_code=503, detail=light_export.too_long_message())

    # Dimensions based on aspect ratio preset
    width = payload.width
    height = payload.height
    if payload.aspect_ratio:
        if payload.aspect_ratio == "9:16":
            width = width or 1080
            height = height or 1920
        elif payload.aspect_ratio == "1:1":
            width = width or 1080
            height = height or 1080
        elif payload.aspect_ratio == "4:5":
            width = width or 1080
            height = height or 1350
        elif payload.aspect_ratio == "16:9":
            width = width or 1920
            height = height or 1080

    low_resource = not worker_up
    if low_resource:
        canvas = (timeline_record.tracks_data or {}).get("canvas") or {}
        w = width or project.target_width or canvas.get("width") or 1920
        h = height or project.target_height or canvas.get("height") or 1080
        width, height = light_export.clamp_dimensions(int(w), int(h))

    # 2b. Deduplication check: Prevent duplicate jobs for identical timeline render
    active_stmt = (
        select(Job, Export)
        .join(Export, Job.project_id == Export.project_id)
        .where(
            Job.project_id == project.id,
            Job.task_type == "RENDER",
            Job.status.in_(["queued", "processing"]),
            Export.timeline_id == timeline_id,
            Export.status.in_(["queued", "rendering"])
        )
    )
    active_res = await db.execute(active_stmt)
    existing_active = active_res.first()
    if existing_active:
        existing_job, existing_export = existing_active
        return SubmitRenderJobResponse(
            job_id=existing_job.id,
            export_id=existing_export.id,
            project_id=project.id,
            status=existing_job.status,
            message="An identical render job is already in progress."
        )

    job_id = str(uuid.uuid4())
    export_id = str(uuid.uuid4())
    export_storage_key = f"projects/{project.id}/exports/export_{export_id}.mp4"

    # Create job & export records
    job = Job(
        id=job_id,
        project_id=project.id,
        task_type="RENDER",
        status="queued",
        progress_percentage=0,
        result_data={"stage": "Queued for background rendering", "export_id": export_id}
    )
    db.add(job)

    export = Export(
        id=export_id,
        project_id=project.id,
        timeline_id=timeline_id,
        storage_key=export_storage_key,
        width=width or project.target_width or 1920,
        height=height or project.target_height or 1080,
        duration_seconds=timeline_record.duration_seconds,
        status="queued"
    )
    db.add(export)
    await db.commit()

    export_settings = {
        "preset": payload.preset,
        "crf": payload.crf,
        "audio_bitrate": payload.audio_bitrate,
        "fps": payload.fps,
        "width": width,
        "height": height,
        "enable_denoise": payload.enable_denoise,
        "selected_caption_track_id": payload.selected_caption_track_id,
        "target_size_mb": payload.target_size_mb,
        "low_resource": low_resource,
    }

    # Dispatch to Celery worker with graceful BackgroundTasks fallback
    from apps.api.src.services.job_recovery import mark_runner, RUNNER_INLINE, RUNNER_CELERY
    try:
        if not worker_up:
            raise RuntimeError("no worker is consuming the render queue")
        render_timeline_task.delay(
            project_id=project.id,
            timeline_id=timeline_id,
            export_id=export_id,
            job_id=job_id,
            export_settings=export_settings
        )
        mark_runner(job, RUNNER_CELERY)
    except Exception as ex:
        logger.warning(f"Task broker unavailable ({type(ex).__name__}); running the render inside the API")
        mark_runner(job, RUNNER_INLINE)
        background_tasks.add_task(
            run_render_logic,
            project_id=project.id,
            timeline_id=timeline_id,
            export_id=export_id,
            job_id=job_id,
            export_settings=export_settings
        )
    await db.commit()

    return SubmitRenderJobResponse(
        job_id=job_id,
        export_id=export_id,
        project_id=project.id,
        status="queued",
        message="Background render job queued successfully",
        notice=(f"The export worker is offline, so this export runs on the shared server at "
                f"{width}x{height}. It may take a few minutes." if low_resource else None),
    )


@router.get("/render-jobs/{job_id}", response_model=JobResponse)
async def get_render_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Retrieves live status, progress percentage, and results for a rendering job.
    """
    stmt = (
        select(Job)
        .join(Project, Job.project_id == Project.id)
        .where(Job.id == job_id, Project.user_id == current_user.id)
    )
    job = (await db.execute(stmt)).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Render job not found")
    return job


@router.post("/render-jobs/{job_id}/cancel")
async def cancel_render_job(
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Safely cancels an in-progress or queued background rendering job.
    """
    stmt = (
        select(Job)
        .join(Project, Job.project_id == Project.id)
        .where(Job.id == job_id, Project.user_id == current_user.id)
    )
    job = (await db.execute(stmt)).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Render job not found")

    if job.status in ["completed", "failed", "cancelled"]:
        return {"job_id": job_id, "status": job.status, "message": f"Job already {job.status}"}

    job.status = "cancelled"
    job.error_message = "Cancelled by user"

    export_id = (job.result_data or {}).get("export_id")
    if export_id:
        # The job records the export it produces: cancel that one only (the project may have others running).
        e_stmt = select(Export).where(Export.id == export_id, Export.status.in_(["queued", "rendering"]))
    else:
        # Jobs created before export_id was recorded: fall back to the project's unfinished exports.
        e_stmt = select(Export).where(Export.project_id == job.project_id, Export.status.in_(["queued", "rendering"]))
    exports = (await db.execute(e_stmt)).scalars().all()
    for exp in exports:
        exp.status = "cancelled"
        exp.error_message = "Cancelled by user"

    await db.commit()
    return {"job_id": job_id, "status": "cancelled", "message": "Render job cancelled successfully"}


@router.get("/exports/{export_id}", response_model=ExportResponse)
async def get_export(
    export_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Retrieves metadata and an authorized download URL for a completed video export.
    Enforces ownership authorization.
    """
    stmt = (
        select(Export)
        .join(Project, Export.project_id == Project.id)
        .where(Export.id == export_id, Project.user_id == current_user.id)
    )
    export = (await db.execute(stmt)).scalar_one_or_none()
    if not export:
        raise HTTPException(status_code=404, detail="Export not found")

    storage = get_storage_service()
    download_url = None
    if export.status == "ready" and export.storage_key:
        download_url = await storage.get_download_url(export.storage_key)

    resp = ExportResponse.model_validate(export)
    resp.download_url = download_url
    return resp


# ── AI Natural Language Edit Plan Endpoints ────────────────────

@router.post("/generate-plan", response_model=EditPlanResponse, dependencies=[Depends(rate_limit_expensive)])
async def generate_edit_plan(
    payload: GeneratePlanRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Analyzes natural-language editing instructions, current timeline state,
    and project assets to compile a structured, non-destructive ProposedEditPlan.
    """
    # 1. Verify project ownership
    stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
    res = await db.execute(stmt)
    project = res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # 2. Retrieve active timeline
    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    current_timeline = t_res.scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Active timeline not found")

    # 3. Retrieve project assets
    a_stmt = select(Asset).where(Asset.project_id == project.id)
    a_res = await db.execute(a_stmt)
    assets_rows = a_res.scalars().all()
    assets_meta = [
        {
            "id": a.id,
            "file_name": a.file_name,
            "duration_seconds": a.duration_seconds,
            "mime_type": a.mime_type
        }
        for a in assets_rows
    ]

    # 4. Handle follow-up revision if parent_plan_id provided
    parsed_tl = TimelineData(**current_timeline.tracks_data)
    project_context = {
        "project_id": project.id,
        "title": project.title,
        "aspect_ratio": project.aspect_ratio,
        "target_width": project.target_width,
        "target_height": project.target_height,
        "target_fps": project.target_fps
    }

    if payload.parent_plan_id:
        p_plan_stmt = select(EditPlan).where(EditPlan.id == payload.parent_plan_id, EditPlan.project_id == project.id)
        p_plan_res = await db.execute(p_plan_stmt)
        parent_plan = p_plan_res.scalar_one_or_none()
        if parent_plan:
            project_context["parent_plan_id"] = parent_plan.id
            project_context["parent_summary"] = parent_plan.summary
            project_context["parent_actions"] = parent_plan.applied_actions
            # Use proposed timeline from parent plan as baseline for progressive refinement
            if parent_plan.proposed_timeline_snapshot:
                parsed_tl = TimelineData(**parent_plan.proposed_timeline_snapshot)

    # 5. Generate plan via AI provider
    ai_provider = get_ai_provider()

    try:
        raw_plan = await ai_provider.generate_edit_plan(
            user_prompt=payload.user_prompt,
            timeline_data=current_timeline.tracks_data,
            assets=assets_meta,
            project_context=project_context
        )
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"AI Provider failed to generate plan: {str(e)}"
        )

    # 6. Validate & sanitize plan
    validated_plan = EditPlanCompiler.validate_plan(raw_plan, parsed_tl)

    # 7. Compute proposed timeline snapshot preview
    if validated_plan.needs_clarification:
        proposed_tl = parsed_tl
        plan_status = "clarification_needed"
    else:
        proposed_tl = EditPlanCompiler.apply_plan(validated_plan, parsed_tl)
        plan_status = "pending_approval"

    # 8. Persist EditPlan to DB
    edit_plan_record = EditPlan(
        id=validated_plan.id,
        project_id=project.id,
        parent_plan_id=payload.parent_plan_id,
        user_prompt=payload.user_prompt,
        summary=validated_plan.summary,
        needs_clarification=validated_plan.needs_clarification,
        clarification_question=validated_plan.clarification_question,
        initial_timeline_snapshot=current_timeline.tracks_data,
        proposed_timeline_snapshot=proposed_tl.model_dump(),
        applied_actions=[a.model_dump() for a in validated_plan.actions],
        status=plan_status
    )
    db.add(edit_plan_record)
    await db.commit()
    await db.refresh(edit_plan_record)

    return EditPlanResponse(
        id=edit_plan_record.id,
        project_id=edit_plan_record.project_id,
        user_prompt=edit_plan_record.user_prompt,
        summary=edit_plan_record.summary,
        status=edit_plan_record.status,
        actions=[
            EditPlanActionResponse(
                action_type=a.action_type.value if hasattr(a.action_type, "value") else str(a.action_type),
                description=a.description,
                parameters=a.parameters
            )
            for a in validated_plan.actions
        ],
        estimated_duration_delta=validated_plan.estimated_duration_delta,
        affected_tracks=validated_plan.affected_tracks,
        needs_clarification=validated_plan.needs_clarification,
        clarification_question=validated_plan.clarification_question,
        parent_plan_id=edit_plan_record.parent_plan_id,
        validation_warnings=validated_plan.validation_warnings,
        created_at=edit_plan_record.created_at
    )


@router.post("/plans/{plan_id}/apply", response_model=ApplyPlanResponse)
async def apply_edit_plan(
    plan_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Applies an approved AI edit plan, producing a new timeline version.
    """
    stmt = select(EditPlan).where(EditPlan.id == plan_id)
    res = await db.execute(stmt)
    plan_record = res.scalar_one_or_none()
    if not plan_record:
        raise HTTPException(status_code=404, detail="Edit plan not found")

    # Verify project
    p_stmt = select(Project).where(Project.id == plan_record.project_id, Project.user_id == current_user.id)
    p_res = await db.execute(p_stmt)
    project = p_res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=403, detail="Not authorized for this project")

    # Get active timeline
    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    current_timeline = t_res.scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Active timeline not found")

    if plan_record.needs_clarification:
        raise HTTPException(
            status_code=400,
            detail="Cannot apply an edit plan that requires user clarification"
        )

    # Create new timeline from proposed snapshot
    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    proposed_data = plan_record.proposed_timeline_snapshot
    new_duration = proposed_data.get("duration_seconds", current_timeline.duration_seconds)

    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=proposed_data,
        duration_seconds=float(new_duration),
        change_summary=f"AI Edit Plan applied: {plan_record.summary}"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    plan_record.status = "applied"

    await db.commit()
    await db.refresh(new_timeline)

    return ApplyPlanResponse(
        plan_id=plan_record.id,
        status="applied",
        message="AI edit plan successfully applied to timeline.",
        timeline=new_timeline,
        applied_actions_count=len(plan_record.applied_actions or [])
    )


@router.post("/plans/{plan_id}/reject")
async def reject_edit_plan(
    plan_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Rejects a proposed AI edit plan.
    """
    stmt = select(EditPlan).where(EditPlan.id == plan_id)
    res = await db.execute(stmt)
    plan_record = res.scalar_one_or_none()
    if not plan_record:
        raise HTTPException(status_code=404, detail="Edit plan not found")

    # Verify project
    p_stmt = select(Project).where(Project.id == plan_record.project_id, Project.user_id == current_user.id)
    p_res = await db.execute(p_stmt)
    project = p_res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=403, detail="Not authorized for this project")

    plan_record.status = "rejected"
    await db.commit()
    return {"status": "rejected", "plan_id": plan_id}


# ── Audio Denoising & Social Media Format Presets ─────────────

@router.post("/reduce-noise", response_model=NoiseReductionResponse)
async def reduce_noise(
    payload: NoiseReductionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Applies adaptive FFT background noise reduction to an asset's audio track.
    """
    stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
    res = await db.execute(stmt)
    project = res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    a_stmt = select(Asset).where(Asset.id == payload.asset_id, Asset.project_id == project.id)
    a_res = await db.execute(a_stmt)
    asset = a_res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    storage = get_storage_service()
    with tempfile.TemporaryDirectory() as temp_dir:
        input_file = os.path.join(temp_dir, f"input_{asset.id}_{asset.file_name}")
        output_file = os.path.join(temp_dir, f"denoised_{asset.id}_{asset.file_name}")

        await storage.download_to_file(asset.storage_key, input_file)
        await run_blocking(
            NoiseReducer.reduce_noise,
            input_file_path=input_file,
            output_file_path=output_file,
            noise_reduction_db=payload.noise_reduction_db,
            noise_floor_db=payload.noise_floor_db
        )

        denoised_storage_key = f"projects/{project.id}/assets/{asset.id}_denoised.mp4"
        await storage.save_local_file(denoised_storage_key, output_file, content_type="video/mp4")

    return NoiseReductionResponse(
        asset_id=asset.id,
        processed_storage_key=denoised_storage_key,
        message=f"Applied {payload.noise_reduction_db}dB adaptive noise reduction successfully."
    )


@router.post("/apply-format-preset", response_model=FormatPresetResponse)
async def apply_format_preset(
    payload: FormatPresetRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Dynamically reframes project canvas for social media platforms (9:16 TikTok, 1:1 IG, 16:9 YT, 4:5 Portrait).
    """
    stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
    res = await db.execute(stmt)
    project = res.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    t_res = await db.execute(t_stmt)
    current_timeline = t_res.scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Active timeline not found")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    new_tl_data, preset_info = FormatPresetManager.apply_format_preset(parsed_tl, payload.preset)

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1

    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=new_tl_data.model_dump(),
        duration_seconds=new_tl_data.duration_seconds,
        change_summary=f"Applied canvas format preset: {preset_info['name']} ({preset_info['dimensions']})"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    project.aspect_ratio = preset_info["aspect_ratio"]
    project.target_width = new_tl_data.canvas.width
    project.target_height = new_tl_data.canvas.height

    await db.commit()
    await db.refresh(new_timeline)

    return FormatPresetResponse(
        timeline=new_timeline,
        preset_name=preset_info["name"],
        dimensions=preset_info["dimensions"],
        aspect_ratio=preset_info["aspect_ratio"]
    )


# ── Advanced AI Smart Recommendations & Subtitle Operations (Phase 10) ──

@router.get("/projects/{project_id}/recommendations", response_model=SmartRecommendationsResponse)
async def get_project_recommendations(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Fetches non-destructive, intelligent editing recommendations for a project.
    Aggregates scene boundaries, speech density, and silence excision proposals.
    Recommendations are never automatically applied.
    """
    stmt = select(Project).where(Project.id == project_id, Project.user_id == current_user.id)
    project = (await db.execute(stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    t_stmt = select(Timeline).where(Timeline.id == project.active_timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Active timeline not found")

    # Fetch project assets and their analysis cache
    a_stmt = select(Asset).where(Asset.project_id == project.id)
    assets = (await db.execute(a_stmt)).scalars().all()

    all_recommendations: List[Dict[str, Any]] = []
    for asset in assets:
        meta = asset.technical_metadata or {}
        recs = meta.get("recommendations", [])
        if recs:
            all_recommendations.extend(recs)

    # If no cached asset recommendations, generate dynamic recommendations from timeline
    if not all_recommendations:
        parsed_tl = TimelineData(**current_timeline.tracks_data)
        all_recommendations = SmartRecommender.generate_recommendations(
            duration=parsed_tl.duration_seconds,
            silences=[],
            scenes=[{"scene_index": 0, "start": 0.0, "end": parsed_tl.duration_seconds, "duration": parsed_tl.duration_seconds}],
            transcript={"words": [], "speakers": ["speaker_0"]}
        )

    return SmartRecommendationsResponse(
        project_id=project.id,
        recommendations_count=len(all_recommendations),
        recommendations=all_recommendations
    )


@router.put("/captions/{timeline_id}/cues/{cue_id}")
async def update_caption_cue(
    timeline_id: str,
    cue_id: str,
    payload: UpdateCaptionCueRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Allows human correction of subtitle cue cards, adjusting word text,
    timestamps, and speaker attribution.
    Saves a new non-destructive timeline version.
    """
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    # Verify project ownership
    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    updated = CaptionGenerator.update_cue(
        timeline=parsed_tl,
        cue_id=cue_id,
        text=payload.text,
        start=payload.start,
        end=payload.end,
        speaker_name=payload.speaker_name
    )

    if not updated:
        raise HTTPException(status_code=404, detail=f"Caption cue '{cue_id}' not found in timeline")

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Corrected caption cue: '{payload.text or cue_id}'"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "updated",
        "cue_id": cue_id,
        "timeline_id": new_tl_id,
        "version": next_version,
        "message": "Caption cue updated successfully"
    }


@router.get("/captions/{timeline_id}/export")
async def export_timeline_captions(
    timeline_id: str,
    format: str = "srt",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Exports timeline subtitle track into standard SRT or WebVTT format.
    Supports speaker labels.
    """
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    # Verify project ownership
    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    caption_track = next((t for t in parsed_tl.tracks if t.type == TrackType.CAPTION), None)
    cues = caption_track.cues if caption_track and caption_track.cues else []

    fmt = format.lower().strip()
    if fmt == "vtt":
        content = CaptionExporter.to_vtt(cues)
        media_type = "text/vtt"
        filename = f"captions_{timeline_id[:8]}.vtt"
    else:
        content = CaptionExporter.to_srt(cues)
        media_type = "application/x-subrip"
        filename = f"captions_{timeline_id[:8]}.srt"

    from fastapi.responses import Response
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


# ── Phase 11: Caption, Subtitle and Language Intelligence Endpoints ──

@router.post("/captions/{timeline_id}/cues")
async def add_caption_cue(
    timeline_id: str,
    payload: AddCaptionCueRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Adds a new editable caption segment to the timeline."""
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    new_cue = CaptionGenerator.add_cue(
        timeline=parsed_tl,
        start=payload.start,
        end=payload.end,
        text=payload.text,
        speaker_id=payload.speaker_id,
        speaker_name=payload.speaker_name,
        track_id=payload.track_id
    )

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Added caption cue: '{payload.text[:30]}'"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "created",
        "cue": new_cue.model_dump(),
        "timeline_id": new_tl_id,
        "version": next_version
    }


@router.post("/captions/{timeline_id}/cues/{cue_id}/split")
async def split_caption_cue(
    timeline_id: str,
    cue_id: str,
    payload: SplitCaptionCueRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Splits an existing caption segment into two contiguous segments at split_time."""
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    try:
        split_res = CaptionGenerator.split_cue(parsed_tl, cue_id, payload.split_time)
    except ValueError as val_err:
        raise HTTPException(status_code=400, detail=str(val_err))

    if not split_res:
        raise HTTPException(status_code=404, detail=f"Caption cue '{cue_id}' not found")

    cue1, cue2 = split_res
    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Split caption cue '{cue_id}' at {payload.split_time}s"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "split",
        "cue_1": cue1.model_dump(),
        "cue_2": cue2.model_dump(),
        "timeline_id": new_tl_id,
        "version": next_version
    }


@router.post("/captions/{timeline_id}/cues/merge")
async def merge_caption_cues(
    timeline_id: str,
    payload: MergeCaptionCuesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Merges two adjacent caption cues into a single contiguous cue."""
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    merged_cue = CaptionGenerator.merge_cues(parsed_tl, payload.cue_id_1, payload.cue_id_2)
    if not merged_cue:
        raise HTTPException(status_code=404, detail="One or both caption cues not found on timeline")

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Merged caption cues '{payload.cue_id_1}' and '{payload.cue_id_2}'"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "merged",
        "merged_cue": merged_cue.model_dump(),
        "timeline_id": new_tl_id,
        "version": next_version
    }


@router.delete("/captions/{timeline_id}/cues/{cue_id}")
async def delete_caption_cue(
    timeline_id: str,
    cue_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Deletes a caption cue from the timeline."""
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    deleted = CaptionGenerator.delete_cue(parsed_tl, cue_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Caption cue '{cue_id}' not found")

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Deleted caption cue '{cue_id}'"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "deleted",
        "cue_id": cue_id,
        "timeline_id": new_tl_id,
        "version": next_version
    }


@router.put("/captions/{timeline_id}/style")
async def update_caption_style(
    timeline_id: str,
    payload: UpdateCaptionStyleRequest,
    track_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Updates typography, positioning, colors, outlines, and safe-area margins for subtitles."""
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    target_track = None
    if track_id:
        target_track = next((t for t in parsed_tl.tracks if t.id == track_id), None)
    if not target_track:
        target_track = next((t for t in parsed_tl.tracks if t.type == TrackType.CAPTION), None)

    if not target_track:
        raise HTTPException(status_code=404, detail="No caption track found on timeline")

    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    for cue in (target_track.cues or []):
        curr_style = cue.style or CaptionStyle()
        curr_dict = curr_style.model_dump()
        curr_dict.update(updates)
        cue.style = CaptionStyle(**curr_dict)

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary="Updated caption styling"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "updated",
        "timeline_id": new_tl_id,
        "applied_styles": updates
    }


@router.post("/captions/{timeline_id}/import")
async def import_subtitles(
    timeline_id: str,
    payload: ImportSubtitlesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Imports an external SRT or WebVTT subtitle file, validating UTF-8 and timestamps."""
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    fmt = payload.format.lower().strip()
    try:
        if fmt == "vtt":
            cues = SubtitleParser.parse_vtt(payload.content)
        else:
            cues = SubtitleParser.parse_srt(payload.content)
    except SubtitleParseError as err:
        raise HTTPException(status_code=400, detail=f"Subtitle parsing error: {str(err)}")

    if not cues:
        raise HTTPException(status_code=400, detail="No valid subtitle cues found in file")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    new_track = Track(
        id=f"trk_imported_{uuid.uuid4().hex[:6]}",
        name=f"Imported Subtitles ({fmt.upper()})",
        type=TrackType.CAPTION,
        order=len(parsed_tl.tracks),
        clips=[],
        cues=cues,
        language=payload.language
    )
    parsed_tl.tracks.append(new_track)

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Imported {len(cues)} subtitle cues from {fmt.upper()}"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "imported",
        "format": fmt,
        "cues_count": len(cues),
        "timeline_id": new_tl_id,
        "track_id": new_track.id
    }


@router.post("/captions/{timeline_id}/translate")
async def translate_subtitles(
    timeline_id: str,
    payload: TranslateSubtitlesRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Translates an existing subtitle track into a target language (e.g. Pidgin, Yoruba, Hausa, Igbo).
    Preserves original captions in a separate track.
    """
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    try:
        new_track = TranslationService.translate_track(
            timeline=parsed_tl,
            source_track_id=payload.source_track_id,
            target_language=payload.target_language
        )
    except TranslationUnavailable as unavailable:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(unavailable))
    except ValueError as val_err:
        raise HTTPException(status_code=400, detail=str(val_err))

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Created translated subtitle track: {new_track.name}"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "translated",
        "target_language": payload.target_language,
        "track_id": new_track.id,
        "cues_count": len(new_track.cues or []),
        "timeline_id": new_tl_id,
        "disclaimer": "Automated translations are machine-generated and may require human review."
    }


@router.get("/captions/{timeline_id}/quality-check")
async def check_caption_quality(
    timeline_id: str,
    track_id: Optional[str] = None,
    require_speakers: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Inspects timeline subtitles for overlapping cues, reading speed (CPS), line length,
    safe-area margins, and duration bounds.
    """
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    target_track = None
    if track_id:
        target_track = next((t for t in parsed_tl.tracks if t.id == track_id), None)
    if not target_track:
        target_track = next((t for t in parsed_tl.tracks if t.type == TrackType.CAPTION), None)

    cues = (target_track.cues if target_track else []) or []
    qc_result = CaptionQualityChecker.inspect(
        cues=cues,
        video_duration=parsed_tl.duration_seconds,
        require_speakers=require_speakers
    )
    return qc_result


@router.put("/captions/{timeline_id}/speakers")
async def update_speaker_labels(
    timeline_id: str,
    payload: UpdateSpeakerLabelRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Bulk updates speaker label across all cues associated with speaker_id."""
    t_stmt = select(Timeline).where(Timeline.id == timeline_id)
    current_timeline = (await db.execute(t_stmt)).scalar_one_or_none()
    if not current_timeline:
        raise HTTPException(status_code=404, detail="Timeline not found")

    p_stmt = select(Project).where(Project.id == current_timeline.project_id, Project.user_id == current_user.id)
    project = (await db.execute(p_stmt)).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found or unauthorized")

    parsed_tl = TimelineData(**current_timeline.tracks_data)
    updated_count = CaptionGenerator.update_speaker(parsed_tl, payload.speaker_id, payload.speaker_name)

    new_tl_id = str(uuid.uuid4())
    next_version = current_timeline.version + 1
    new_timeline = Timeline(
        id=new_tl_id,
        project_id=project.id,
        version=next_version,
        tracks_data=parsed_tl.model_dump(),
        duration_seconds=parsed_tl.duration_seconds,
        change_summary=f"Updated speaker '{payload.speaker_id}' to '{payload.speaker_name}' ({updated_count} cues)"
    )
    db.add(new_timeline)
    project.active_timeline_id = new_tl_id
    await db.commit()
    await db.refresh(new_timeline)

    return {
        "status": "updated",
        "speaker_id": payload.speaker_id,
        "speaker_name": payload.speaker_name,
        "updated_cues_count": updated_count,
        "timeline_id": new_tl_id
    }


@router.get("/export-presets")
async def get_export_presets():
    """
    Returns available social-media export presets with dimensions, recommended durations,
    and platform guidance (TikTok, Instagram Reels/Feed, YouTube Shorts, WhatsApp Status).
    """
    return FormatPresetManager.list_presets()




