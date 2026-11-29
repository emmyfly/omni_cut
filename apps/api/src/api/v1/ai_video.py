import re
import uuid
import logging
from decimal import Decimal
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.asset import Asset
from apps.api.src.schemas.asset import AssetResponse
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
    TERMINAL_STATES,
)
from apps.api.src.schemas.ai_video import (
    TextToVideoSubmitRequest,
    ImageToVideoSubmitRequest,
    AIVideoGenerationResponse,
    AIVideoJobListResponse,
    AIVideoQuotaResponse,
    AIVideoCancelResponse,
    ModelCapabilityResponse,
    ModelCapabilityListResponse,
    ReconciliationRequest,
    ReconciliationResponse,
)
from apps.api.src.ai.capability_registry import (
    list_active_models,
    validate_generation_parameters,
)
from apps.api.src.services.ai_video_service import (
    AIVideoService,
    IdempotencyConflictError,
    QuotaExceededError,
    PilotBudgetExceededError,
    EmergencyShutdownActiveError,
)
from apps.api.src.core.security import get_current_user, is_admin
from apps.api.src.core.rate_limit import rate_limit_ai_video
from apps.api.src.core.config import settings
from apps.worker.src.tasks.video_gen import generate_ai_video_task
from apps.worker.src.config import worker_settings
from apps.api.src.services.worker_presence import worker_available

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai-video", tags=["AI Video Studio"])


def check_generation_safety_guardrails(provider: str) -> None:
    """
    AI-V6 Phase 4.1 Safety guardrails:
    1. Blocks all generation if emergency shutdown is active (HTTP 503).
    2. Blocks live providers if AI_VIDEO_LIVE_PILOT_ENABLED is False (HTTP 503).
    3. Blocks non-activated providers if a different provider is configured (HTTP 400).
    """
    if settings.AI_VIDEO_EMERGENCY_SHUTDOWN:
        logger.warning("Generation rejected: AI_VIDEO_EMERGENCY_SHUTDOWN is active")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI video generation is temporarily disabled due to emergency shutdown."
        )

    norm_provider = (provider or "").strip().lower()
    if norm_provider in ("runway", "google_gemini", "google"):
        if not settings.AI_VIDEO_LIVE_PILOT_ENABLED:
            logger.warning(
                "Generation rejected: Live provider '%s' requested but AI_VIDEO_LIVE_PILOT_ENABLED is False",
                norm_provider
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Live video provider '{provider}' is disabled. AI_VIDEO_LIVE_PILOT_ENABLED is false."
            )
        if settings.AI_VIDEO_ACTIVATED_PROVIDER != norm_provider:
            logger.warning(
                "Generation rejected: Provider '%s' requested but activated provider is '%s'",
                norm_provider, settings.AI_VIDEO_ACTIVATED_PROVIDER
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Provider '{provider}' is not currently activated. Active provider: '{settings.AI_VIDEO_ACTIVATED_PROVIDER}'."
            )


@router.get(
    "/models",
    response_model=ModelCapabilityListResponse,
    status_code=status.HTTP_200_OK,
)
async def list_available_models(
    current_user: User = Depends(get_current_user),
):
    """
    Returns active models and capabilities from the server-controlled Capability Registry.
    """
    models = list_active_models(user_tier=current_user.tier)
    model_responses = [
        ModelCapabilityResponse(
            provider_id=m.provider_id,
            model_id=m.model_id,
            display_name=m.display_name,
            description=m.description,
            enabled=m.enabled,
            tier_access=m.tier_access,
            supports_text_to_video=m.supports_text_to_video,
            supports_image_to_video=m.supports_image_to_video,
            supports_video_editing=m.supports_video_editing,
            duration_options=m.duration_options,
            default_duration=m.default_duration,
            aspect_ratios=m.aspect_ratios,
            resolutions=m.resolutions,
            default_resolution=m.default_resolution,
            audio_capability=m.audio_capability.value,
            pricing_version=m.pricing_version,
            cost_per_second_usd=float(m.cost_per_second_usd),
            credit_weight=float(m.credit_weight),
            estimated_latency_seconds=m.estimated_latency_seconds,
            official_doc_reference=m.official_doc_reference,
        )
        for m in models
    ]
    return ModelCapabilityListResponse(
        models=model_responses,
        total_count=len(model_responses),
        default_provider="runway",
        default_model="gen4_turbo",
    )


@router.post(
    "/generate",
    response_model=AIVideoGenerationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_ai_video)]
)
async def generate_text_to_video(
    payload: TextToVideoSubmitRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Submits an asynchronous text-to-video generation request.
    Enforces server-side quota, idempotency deduplication, and project ownership.
    """
    # Phase 4.1 Safety guardrails
    check_generation_safety_guardrails(payload.provider)

    # Server-side capability validation
    try:
        validate_generation_parameters(
            payload.provider,
            payload.model,
            payload.duration_seconds,
            payload.aspect_ratio,
            payload.resolution,
            user_tier=current_user.tier,
            generation_mode="text_to_video",
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(ve))

    if payload.project_id:
        p_stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
        p_res = await db.execute(p_stmt)
        if not p_res.scalar_one_or_none():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found or access denied")

    try:
        generation, created = await AIVideoService.reserve_and_create_generation(
            db,
            user_id=current_user.id,
            user_tier=current_user.tier,
            project_id=payload.project_id,
            provider=payload.provider,
            model=payload.model,
            generation_mode=GenerationMode.TEXT_TO_VIDEO,
            prompt=payload.prompt,
            negative_prompt=payload.negative_prompt,
            parameters=payload.parameters,
            aspect_ratio=payload.aspect_ratio,
            requested_duration=payload.duration_seconds,
            requested_resolution=payload.resolution,
            idempotency_key=payload.idempotency_key,
        )
        await db.commit()
        await db.refresh(generation)
    except EmergencyShutdownActiveError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e))
    except PilotBudgetExceededError as e:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(e))
    except IdempotencyConflictError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except QuotaExceededError as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))

    if created:
        try:
            if not await worker_available(worker_settings.QUEUE_VIDEO_GEN):
                # Queueing would "succeed" and the job would sit in QUEUED forever
                raise RuntimeError("no worker is consuming the video generation queue")
            generate_ai_video_task.delay(generation_id=str(generation.id))
            logger.info("Dispatched generation task for job %s", generation.id)
        except Exception as exc:
            logger.error("Celery dispatch failed for job %s: %s", generation.id, exc)
            generation.transition_to(
                GenerationStatus.FAILED.value,
                error_code="DISPATCH_FAILED",
                error_message="Worker queue unavailable. Quota reservation released."
            )
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Video generation worker queue is temporarily unavailable. Job aborted and quota released."
            )
    else:
        # Idempotent replay: return 200 OK
        response.status_code = status.HTTP_200_OK

    return AIVideoGenerationResponse.model_validate(generation)


@router.post(
    "/generate-from-image",
    response_model=AIVideoGenerationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_ai_video)]
)
async def generate_image_to_video(
    payload: ImageToVideoSubmitRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Submits an asynchronous image-to-video generation request.
    Verifies source image asset ownership and MIME type to guard against unauthorized access and SSRF.
    """
    # Phase 4.1 Safety guardrails
    check_generation_safety_guardrails(payload.provider)

    # Verify input image exists, is owned by creator, and has valid image MIME type
    a_stmt = select(Asset).where(Asset.id == payload.image_asset_id, Asset.user_id == current_user.id)
    a_res = await db.execute(a_stmt)
    asset = a_res.scalar_one_or_none()
    if not asset:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source image asset not found or access denied")
    if not asset.mime_type or not asset.mime_type.startswith("image/"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Referenced asset is not a valid image format")

    if payload.project_id:
        p_stmt = select(Project).where(Project.id == payload.project_id, Project.user_id == current_user.id)
        p_res = await db.execute(p_stmt)
        if not p_res.scalar_one_or_none():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found or access denied")

    # Server-side capability validation
    try:
        validate_generation_parameters(
            payload.provider,
            payload.model,
            payload.duration_seconds,
            payload.aspect_ratio,
            payload.resolution,
            user_tier=current_user.tier,
            generation_mode="image_to_video",
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(ve))

    try:
        generation, created = await AIVideoService.reserve_and_create_generation(
            db,
            user_id=current_user.id,
            user_tier=current_user.tier,
            project_id=payload.project_id,
            provider=payload.provider,
            model=payload.model,
            generation_mode=GenerationMode.IMAGE_TO_VIDEO,
            prompt=payload.prompt,
            negative_prompt=payload.negative_prompt,
            source_image_asset_id=asset.id,
            parameters=payload.parameters,
            aspect_ratio=payload.aspect_ratio,
            requested_duration=payload.duration_seconds,
            requested_resolution=payload.resolution,
            idempotency_key=payload.idempotency_key,
        )
        await db.commit()
        await db.refresh(generation)
    except EmergencyShutdownActiveError as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(e))
    except PilotBudgetExceededError as e:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(e))
    except IdempotencyConflictError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    except QuotaExceededError as e:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e))

    if created:
        try:
            if not await worker_available(worker_settings.QUEUE_VIDEO_GEN):
                # Queueing would "succeed" and the job would sit in QUEUED forever
                raise RuntimeError("no worker is consuming the video generation queue")
            generate_ai_video_task.delay(generation_id=str(generation.id))
            logger.info("Dispatched generation task for image-to-video job %s", generation.id)
        except Exception as exc:
            logger.error("Celery dispatch failed for job %s: %s", generation.id, exc)
            generation.transition_to(
                GenerationStatus.FAILED.value,
                error_code="DISPATCH_FAILED",
                error_message="Worker queue unavailable. Quota reservation released."
            )
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Video generation worker queue is temporarily unavailable. Job aborted and quota released."
            )
    else:
        response.status_code = status.HTTP_200_OK

    return AIVideoGenerationResponse.model_validate(generation)


@router.get(
    "/jobs/{generation_id}",
    response_model=AIVideoGenerationResponse,
)
async def get_generation_job(
    generation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retrieves the current status, progress, outputs, or diagnostic error of an AI video generation job.
    Strictly verifies ownership to prevent cross-user job probing.
    """
    stmt = select(AIVideoGeneration).where(
        AIVideoGeneration.id == generation_id,
        AIVideoGeneration.user_id == current_user.id
    )
    res = await db.execute(stmt)
    generation = res.scalar_one_or_none()
    if not generation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AI video generation job not found")

    return AIVideoGenerationResponse.model_validate(generation)


@router.get(
    "/jobs",
    response_model=AIVideoJobListResponse,
)
async def list_generation_jobs(
    limit: int = Query(20, ge=1, le=100, description="Page limit"),
    offset: int = Query(0, ge=0, description="Page offset"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter by status"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Lists paginated AI video generation jobs belonging to the authenticated creator.
    """
    base_where = [AIVideoGeneration.user_id == current_user.id]
    if status_filter:
        base_where.append(AIVideoGeneration.status == status_filter.upper())

    count_stmt = select(func.count(AIVideoGeneration.id)).where(*base_where)
    count_res = await db.execute(count_stmt)
    total = count_res.scalar() or 0

    items_stmt = (
        select(AIVideoGeneration)
        .where(*base_where)
        .order_by(desc(AIVideoGeneration.created_at))
        .offset(offset)
        .limit(limit)
    )
    items_res = await db.execute(items_stmt)
    jobs = items_res.scalars().all()

    return AIVideoJobListResponse(
        items=[AIVideoGenerationResponse.model_validate(j) for j in jobs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/jobs/{generation_id}/cancel",
    response_model=AIVideoCancelResponse,
)
async def cancel_generation_job(
    generation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Cancels an active generation job and releases its reserved quota.
    Respects terminal-state protection: completed or failed jobs cannot be cancelled.
    """
    generation, message = await AIVideoService.cancel_generation(db, generation_id, current_user.id)
    if not generation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AI video generation job not found")

    return AIVideoCancelResponse(
        generation_id=generation_id,
        status=generation.status,
        message=message,
    )


@router.get(
    "/quota",
    response_model=AIVideoQuotaResponse,
)
async def get_generation_quota(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Retrieves the creator's current AI video generation tier, reserved seconds,
    used seconds, and remaining available seconds.
    """
    quota_data = await AIVideoService.get_user_quota(db, current_user.id, current_user.tier)
    return AIVideoQuotaResponse(**quota_data)


@router.post(
    "/jobs/{generation_id}/save-to-library",
    response_model=AssetResponse,
)
async def save_generation_to_library(
    generation_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Saves a completed AI video generation job as an Asset in the user's media library.
    Idempotent: if an asset was already created for this generation job, returns the existing asset
    without duplicating records.
    Explicitly indicates mock status when storage_key uses mock:// schema.
    """
    stmt = select(AIVideoGeneration).where(
        AIVideoGeneration.id == generation_id,
        AIVideoGeneration.user_id == current_user.id
    )
    res = await db.execute(stmt)
    generation = res.scalar_one_or_none()
    if not generation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="AI video generation job not found")

    if generation.status != GenerationStatus.COMPLETED.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot save generation in state '{generation.status}'. Job must be COMPLETED."
        )

    # Idempotent check: if output_asset_id is already linked, return that existing asset
    if generation.output_asset_id:
        a_stmt = select(Asset).where(
            Asset.id == generation.output_asset_id,
            Asset.user_id == current_user.id
        )
        a_res = await db.execute(a_stmt)
        existing_asset = a_res.scalar_one_or_none()
        if existing_asset:
            return AssetResponse(
                id=existing_asset.id,
                user_id=existing_asset.user_id,
                project_id=existing_asset.project_id,
                file_name=existing_asset.file_name,
                mime_type=existing_asset.mime_type,
                file_size_bytes=existing_asset.file_size_bytes,
                duration_seconds=existing_asset.duration_seconds,
                width=existing_asset.width,
                height=existing_asset.height,
                fps=existing_asset.fps,
                video_codec=existing_asset.video_codec,
                status=existing_asset.status,
                created_at=existing_asset.created_at,
            )

    # Parse resolution if available
    width = 1920
    height = 1080
    if generation.output_resolution and "x" in generation.output_resolution:
        try:
            parts = generation.output_resolution.split("x")
            width = int(parts[0])
            height = int(parts[1])
        except Exception:
            pass

    safe_title = re.sub(r"[^a-zA-Z0-9_-]", "_", generation.prompt[:25].strip()) or "video"
    file_name = f"ai_{safe_title}_{generation.id[:6]}.mp4"
    is_mock = str(generation.storage_key or "").startswith("mock://")

    asset = Asset(
        id=str(uuid.uuid4()),
        user_id=current_user.id,
        project_id=generation.project_id,
        storage_key=generation.storage_key or f"mock://ai-video/{generation.id}.mp4",
        file_name=file_name,
        mime_type=generation.mime_type or "video/mp4",
        file_size_bytes=generation.output_file_size or 1048576,
        duration_seconds=generation.output_duration or generation.requested_duration,
        width=width,
        height=height,
        fps=30.0,
        video_codec="h264",
        status="ready",
        technical_metadata={
            "is_ai_generated": True,
            "generation_id": generation.id,
            "provider": generation.provider,
            "model": generation.model,
            "prompt": generation.prompt,
            "is_mock": is_mock,
        }
    )
    db.add(asset)
    generation.output_asset_id = asset.id
    await db.commit()
    await db.refresh(asset)

    return AssetResponse(
        id=asset.id,
        user_id=asset.user_id,
        project_id=asset.project_id,
        file_name=asset.file_name,
        mime_type=asset.mime_type,
        file_size_bytes=asset.file_size_bytes,
        duration_seconds=asset.duration_seconds,
        width=asset.width,
        height=asset.height,
        fps=asset.fps,
        video_codec=asset.video_codec,
        status=asset.status,
        created_at=asset.created_at,
    )


@router.post(
    "/{generation_id}/reconcile",
    response_model=ReconciliationResponse,
    status_code=status.HTTP_200_OK,
)
async def reconcile_unknown_submission_route(
    generation_id: str,
    payload: ReconciliationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Manual operator reconciliation procedure for jobs trapped in UNKNOWN_SUBMISSION.
    Admin privilege required. Never automatically resubmits ambiguous jobs.
    """
    if not is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrative privileges required to reconcile ambiguous video submissions."
        )

    try:
        cost = Decimal(str(payload.actual_cost_usd)) if payload.actual_cost_usd is not None else None
        record = await AIVideoService.reconcile_unknown_submission(
            db,
            generation_id=generation_id,
            admin_user_id=current_user.id,
            resolution=payload.resolution,
            provider_task_id=payload.provider_task_id,
            actual_cost_usd=cost,
            notes=payload.notes,
        )
        params = record.parameters or {}
        return ReconciliationResponse(
            generation_id=record.id,
            status=record.status,
            resolution=params.get("reconciliation_resolution", payload.resolution),
            actual_provider_cost_usd=float(record.actual_provider_cost or Decimal("0.0")),
            reconciled_by=params.get("reconciled_by", current_user.id),
            reconciled_at=params.get("reconciled_at", ""),
            message=f"Generation '{record.id}' reconciled successfully to status '{record.status}'."
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))

