import os
import time
import uuid
from datetime import datetime, timezone
import asyncio
import logging
from decimal import Decimal
from typing import Dict, Any, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.src.celery_app import celery_app
from apps.api.src.core.config import settings, load_runtime_secret
from apps.api.src.db.session import AsyncSessionLocal, get_db
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
    TERMINAL_STATES,
    InvalidStateTransitionError,
)
from apps.api.src.services.ai_video_service import AIVideoService
from apps.api.src.ai.video_base_provider import (
    BaseAIVideoProvider,
    TextToVideoRequest,
    ImageToVideoRequest,
    VideoGenerationJobResponse,
    VideoJobStatusResponse,
    VideoJobCancelResponse,
    VideoJobResultResponse,
    VideoProviderError,
    VideoProviderTimeoutError,
    VideoProviderRateLimitError,
    VideoProviderAuthenticationError,
    VideoProviderInvalidInputError,
    VideoProviderJobNotFoundError,
)
from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider
from apps.api.src.ai.providers.runway_video_provider import RunwayAIVideoProvider
from apps.api.src.ai.providers.google_omni_provider import GoogleOmniVideoProvider
from apps.worker.src.media.ingestion import ingest_provider_video, SSRFValidationError
from apps.api.src.services.storage_service import get_storage_service

logger = logging.getLogger(__name__)

# Registry for injectable or configured video providers
_ACTIVE_PROVIDERS: Dict[str, BaseAIVideoProvider] = {}
_SUBMISSION_LOCKS: Dict[str, asyncio.Lock] = {}


def _get_submission_lock(generation_id: str) -> asyncio.Lock:
    """Returns an in-process submission lock for the given generation ID."""
    if generation_id not in _SUBMISSION_LOCKS:
        _SUBMISSION_LOCKS[generation_id] = asyncio.Lock()
    return _SUBMISSION_LOCKS[generation_id]


def register_video_provider(name: str, provider: BaseAIVideoProvider) -> None:
    """Registers or overrides a video generation provider instance."""
    _ACTIVE_PROVIDERS[name.lower()] = provider


def _resolve_runway_api_key() -> Optional[str]:
    """Resolves Runway API key from settings or runtime secret sources."""
    key = getattr(settings, "RUNWAY_API_KEY", None)
    if key and isinstance(key, str) and key.strip():
        return key.strip()
    return load_runtime_secret("RUNWAY_API_KEY", "RUNWAY_API_KEY_FILE", "/run/secrets/runway_api_key")


def get_video_provider(name: str = "mock") -> BaseAIVideoProvider:
    """
    Returns the requested provider instance, defaulting to MockAIVideoProvider.
    Ensures configured secrets (e.g. settings.RUNWAY_API_KEY or container secrets)
    are passed explicitly to live provider constructors without caching stale credentials
    across setting updates, while preserving custom registered provider instances.
    """
    key = (name or "mock").lower()
    if key in _ACTIVE_PROVIDERS:
        if key == "runway":
            configured_key = _resolve_runway_api_key()
            if getattr(_ACTIVE_PROVIDERS[key], "_api_key", None) == configured_key:
                return _ACTIVE_PROVIDERS[key]
            _ACTIVE_PROVIDERS[key] = RunwayAIVideoProvider(api_key=configured_key)
            return _ACTIVE_PROVIDERS[key]
        return _ACTIVE_PROVIDERS[key]

    if key == "runway":
        configured_key = _resolve_runway_api_key()
        _ACTIVE_PROVIDERS[key] = RunwayAIVideoProvider(api_key=configured_key)
        return _ACTIVE_PROVIDERS[key]
    elif key in ("google_gemini", "google", "gemini"):
        _ACTIVE_PROVIDERS[key] = GoogleOmniVideoProvider()
        return _ACTIVE_PROVIDERS[key]
    elif key == "mock":
        _ACTIVE_PROVIDERS[key] = MockAIVideoProvider()
        return _ACTIVE_PROVIDERS[key]

    return _ACTIVE_PROVIDERS.get("mock", MockAIVideoProvider())


async def _get_db_session() -> Tuple[AsyncSession, Any]:
    """Returns an active DB session, checking for test overrides first."""
    try:
        from apps.api.src.main import app
        if get_db in app.dependency_overrides:
            gen = app.dependency_overrides[get_db]()
            session = await anext(gen)
            return session, gen
    except Exception:
        pass
    try:
        from apps.api.tests.conftest import TestingSessionLocal
        return TestingSessionLocal(), None
    except Exception:
        pass
    return AsyncSessionLocal(), None


async def _close_session(session: AsyncSession, gen: Any) -> None:
    """Safely closes an active session and advances dependency generators if applicable."""
    if session:
        try:
            if session.is_active and not session.dirty and not session.new and not session.deleted:
                await session.commit()
        except Exception as ex:
            logger.warning(f"Could not commit while closing the session ({type(ex).__name__}): {ex}")
    if gen:
        try:
            await anext(gen)
        except (StopAsyncIteration, GeneratorExit):
            pass
    elif session:
        await session.close()


def validate_mock_output(result: VideoJobResultResponse) -> Tuple[bool, Optional[str]]:
    """
    Validates output media attributes before promoting a job to COMPLETED.
    Returns (is_valid, failure_reason).
    """
    if not result.video_url or not isinstance(result.video_url, str):
        return False, "Output video URL is missing or empty"
    if result.duration_seconds is None or result.duration_seconds <= 0:
        return False, f"Invalid output duration: {result.duration_seconds}"
    if result.width is None or result.width <= 0 or result.height is None or result.height <= 0:
        return False, f"Invalid output dimensions: {result.width}x{result.height}"
    if result.file_size_bytes is None or result.file_size_bytes <= 0:
        return False, f"Invalid output file size: {result.file_size_bytes}"
    if not result.mime_type or not result.mime_type.startswith("video/"):
        return False, f"Invalid MIME type: {result.mime_type}"
    return True, None


SUBMISSION_LEASE_SECONDS = 300.0  # 5 minute lease window for SUBMITTING state


async def run_video_generation_logic(
    generation_id: str,
    *,
    poll_interval_seconds: float = 0.5,
    max_poll_seconds: float = 60.0,
    provider_override: Optional[BaseAIVideoProvider] = None,
    task_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    Core asynchronous orchestration for AI video generation lifecycle:
    1. Row lock acquisition & atomic submission lease (Scenario C protection).
    2. Idempotent provider dispatch with ambiguous timeout circuit breaking (Scenario A).
    3. Non-blocking status polling with rate-limit exponential backoff.
    4. Two-phase cancellation handshake preventing completion races (Scenario G).
    5. SSRF-protected media ingestion & container validation pipeline.
    6. Terminal transition to COMPLETED or FAILED.
    """
    log_ctx = f"[GenID: {generation_id} | TaskID: {task_id or 'sync'}]"
    logger.info("%s Starting video generation orchestration", log_ctx)

    # ── Step 1: Initial Validation & Atomic Submission Lease Ownership ─────────
    async with _get_submission_lock(generation_id):
        session, gen = await _get_db_session()
        try:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
            res = await session.execute(stmt)
            record = res.scalars().first()

            if not record:
                logger.error("%s Generation record not found in database", log_ctx)
                return {"status": "NOT_FOUND", "generation_id": generation_id}

            # Terminal state protection: terminal jobs must never restart
            if record.status in TERMINAL_STATES:
                logger.warning(
                    "%s Job is already in terminal state '%s'. Bypassing execution.",
                    log_ctx, record.status
                )
                return {
                    "status": record.status,
                    "generation_id": generation_id,
                    "terminal": True,
                    "resumed": False,
                    "skipped": True,
                }

            # Circuit-breaker check for unknown/ambiguous submissions
            if record.status == GenerationStatus.UNKNOWN_SUBMISSION.value:
                logger.warning("%s Job is in UNKNOWN_SUBMISSION. Circuit-broken to prevent duplicate provider charges.", log_ctx)
                return {
                    "status": record.status,
                    "generation_id": generation_id,
                    "skipped": True,
                    "circuit_broken": True,
                }

            # Emergency Shutdown Handling (AI-V6 Phase 4.1 Section 3)
            if settings.AI_VIDEO_EMERGENCY_SHUTDOWN:
                logger.warning("%s Emergency shutdown active. Processing state-specific safeguards.", log_ctx)
                # 1. QUEUED: never submitted to provider; transition to CANCELLED and release reservation
                if record.status == GenerationStatus.QUEUED.value:
                    record.transition_to(
                        GenerationStatus.CANCELLED.value,
                        error_code="EMERGENCY_SHUTDOWN",
                        error_message="Job cancelled due to emergency shutdown before provider submission."
                    )
                    await session.commit()
                    return {"status": GenerationStatus.CANCELLED.value, "generation_id": generation_id, "emergency_shutdown": True}

                # 2. SUBMITTING without provider_job_id: cancel safely
                if record.status == GenerationStatus.SUBMITTING.value and not record.provider_job_id:
                    record.transition_to(
                        GenerationStatus.CANCELLED.value,
                        error_code="EMERGENCY_SHUTDOWN",
                        error_message="Submission aborted due to emergency shutdown."
                    )
                    await session.commit()
                    return {"status": GenerationStatus.CANCELLED.value, "generation_id": generation_id, "emergency_shutdown": True}

                # 3. DOWNLOADING / VALIDATING: upstream completed, continue to ingest and bill
                if record.status in (GenerationStatus.DOWNLOADING.value, GenerationStatus.VALIDATING.value):
                    logger.info("%s Job is in '%s' during shutdown. Continuing to ingest and deliver asset.", log_ctx, record.status)

                # 4. In-flight with provider_job_id (SUBMITTED, PROCESSING, CANCELLING): attempt cancel handshake
                elif record.provider_job_id:
                    logger.info("%s Attempting cancellation handshake for in-flight provider job: %s", log_ctx, record.provider_job_id)
                    p_inst = provider_override or get_video_provider(record.provider)
                    try:
                        cancel_resp = await p_inst.cancel_job(record.provider_job_id)
                    except VideoProviderJobNotFoundError:
                        cancel_resp = VideoJobCancelResponse(
                            provider=p_inst.provider_name,
                            provider_job_id=record.provider_job_id,
                            cancelled=True,
                            cancellation_outcome="CONFIRMED",
                            message="Provider reported job not found; cancellation confirmed."
                        )
                    except Exception as ce:
                        logger.error("%s Provider cancel handshake failed during emergency shutdown: %s", log_ctx, ce)
                        cancel_resp = None

                    if cancel_resp and (cancel_resp.cancellation_outcome == "CONFIRMED" or cancel_resp.cancelled is True):
                        record.transition_to(
                            GenerationStatus.CANCELLED.value,
                            error_code="EMERGENCY_SHUTDOWN",
                            error_message="Cancelled by provider handshake during emergency shutdown."
                        )
                        await session.commit()
                        return {"status": GenerationStatus.CANCELLED.value, "generation_id": generation_id, "emergency_shutdown": True}
                    elif cancel_resp and cancel_resp.cancellation_outcome == "REJECTED_TOO_LATE":
                        logger.warning("%s Provider already rendered video during emergency shutdown. Continuing delivery.", log_ctx)
                    else:
                        # Ambiguous: preserve quota reservation in CANCELLING
                        if record.status != GenerationStatus.CANCELLING.value:
                            record.transition_to(GenerationStatus.CANCELLING.value)
                        p = dict(record.parameters or {})
                        p["ambiguous_shutdown"] = True
                        record.parameters = p
                        await session.commit()
                        return {
                            "status": GenerationStatus.CANCELLING.value,
                            "generation_id": generation_id,
                            "ambiguous_shutdown": True,
                            "reservation_preserved": True,
                        }

            # Check for pre-existing provider job id
            provider_job_id = record.provider_job_id

            # Check SUBMITTING lease ownership
            if record.status == GenerationStatus.SUBMITTING.value and not provider_job_id:
                now = datetime.now(timezone.utc)
                updated = record.updated_at.replace(tzinfo=timezone.utc) if (record.updated_at and record.updated_at.tzinfo is None) else (record.updated_at or now)
                lease_age = (now - updated).total_seconds()
                if lease_age < SUBMISSION_LEASE_SECONDS:
                    logger.warning(
                        "%s Another worker holds active SUBMITTING lease (age: %.1fs < %.1fs). Skipping duplicate delivery.",
                        log_ctx, lease_age, SUBMISSION_LEASE_SECONDS
                    )
                    return {
                        "status": GenerationStatus.SUBMITTING.value,
                        "generation_id": generation_id,
                        "skipped": True,
                        "duplicate_prevented": True,
                    }
                else:
                    # Abandoned lease recovery
                    logger.error(
                        "%s Abandoned SUBMITTING lease detected (age: %.1fs >= %.1fs). Transitioning to UNKNOWN_SUBMISSION.",
                        log_ctx, lease_age, SUBMISSION_LEASE_SECONDS
                    )
                    record.transition_to(
                        GenerationStatus.UNKNOWN_SUBMISSION.value,
                        error_code="ABANDONED_SUBMISSION_EXPIRED",
                        error_message=f"Worker submission lease expired after {int(lease_age)}s without confirmation"
                    )
                    params = dict(record.parameters or {})
                    params["circuit_broken"] = True
                    record.parameters = params
                    await session.commit()
                    return {
                        "status": GenerationStatus.UNKNOWN_SUBMISSION.value,
                        "generation_id": generation_id,
                        "error": "ABANDONED_SUBMISSION_EXPIRED",
                        "circuit_broken": True,
                    }

            # Worker-Side Provider Activation Enforcement (AI-V6 Phase 4.1.1 F-07)
            norm_provider = (record.provider or "").strip().lower()
            if not provider_job_id and norm_provider in ("runway", "google_gemini", "google"):
                if not settings.AI_VIDEO_LIVE_PILOT_ENABLED:
                    logger.error(
                        "%s Live provider '%s' blocked by worker guardrail: AI_VIDEO_LIVE_PILOT_ENABLED is False.",
                        log_ctx, record.provider
                    )
                    record.transition_to(
                        GenerationStatus.FAILED.value,
                        error_code="PILOT_DISABLED",
                        error_message=f"Live video provider '{record.provider}' is disabled. AI_VIDEO_LIVE_PILOT_ENABLED is false."
                    )
                    await session.commit()
                    return {
                        "status": GenerationStatus.FAILED.value,
                        "generation_id": generation_id,
                        "error": "PILOT_DISABLED",
                        "blocked": True,
                    }
                elif settings.AI_VIDEO_ACTIVATED_PROVIDER != norm_provider:
                    logger.error(
                        "%s Provider '%s' blocked by worker guardrail: Active provider is '%s'.",
                        log_ctx, record.provider, settings.AI_VIDEO_ACTIVATED_PROVIDER
                    )
                    record.transition_to(
                        GenerationStatus.FAILED.value,
                        error_code="PROVIDER_NOT_ACTIVATED",
                        error_message=f"Provider '{record.provider}' is not activated. Active provider: '{settings.AI_VIDEO_ACTIVATED_PROVIDER}'."
                    )
                    await session.commit()
                    return {
                        "status": GenerationStatus.FAILED.value,
                        "generation_id": generation_id,
                        "error": "PROVIDER_NOT_ACTIVATED",
                        "blocked": True,
                    }
                elif norm_provider == "runway":
                    prov_instance = provider_override or get_video_provider("runway")
                    try:
                        if hasattr(prov_instance, "validate_credentials"):
                            prov_instance.validate_credentials()
                    except VideoProviderAuthenticationError as auth_err:
                        logger.error("%s Runway credential validation failed: %s", log_ctx, auth_err)
                        record.transition_to(
                            GenerationStatus.FAILED.value,
                            error_code="INVALID_CREDENTIALS",
                            error_message="Runway API credentials are missing, malformed, or unconfigured."
                        )
                        await session.commit()
                        return {
                            "status": GenerationStatus.FAILED.value,
                            "generation_id": generation_id,
                            "error": "INVALID_CREDENTIALS",
                            "error_code": "INVALID_CREDENTIALS",
                            "blocked": True,
                        }

            # If job is QUEUED, acquire submission lease atomically
            submission_attempt_id = None
            if record.status == GenerationStatus.QUEUED.value:
                submission_attempt_id = str(uuid.uuid4())
                record.transition_to(GenerationStatus.SUBMITTING.value, progress=5)
                params = dict(record.parameters or {})
                params["submission_attempt_id"] = submission_attempt_id
                params["submission_started_at"] = datetime.now(timezone.utc).isoformat()
                record.parameters = params
                await session.commit()
                logger.info("%s Acquired submission lease with attempt ID: %s", log_ctx, submission_attempt_id)

            provider_name = record.provider
            generation_mode = record.generation_mode
            prompt = record.prompt
            negative_prompt = record.negative_prompt
            requested_duration = record.requested_duration
            aspect_ratio = record.aspect_ratio
            requested_resolution = record.requested_resolution
            user_id = record.user_id
            idempotency_key = record.idempotency_key
            model_name = record.model or "mock-video-v1"
            source_image_asset_id = record.source_image_asset_id
            storage_key = record.storage_key
        finally:
            await _close_session(session, gen)

    provider = provider_override or get_video_provider(provider_name)

    # ── Step 2: External Provider Submission ─────────────────────────────────
    if not provider_job_id:
        norm_p = (provider_name or "").strip().lower()
        if norm_p in ("runway", "google_gemini", "google") and not settings.AI_VIDEO_LIVE_PILOT_ENABLED:
            logger.critical("%s Defense-in-depth: Disallowing live provider dispatch while pilot disabled!", log_ctx)
            return {"status": GenerationStatus.FAILED.value, "error": "PILOT_DISABLED", "blocked": True}
        if norm_p in ("runway", "google_gemini", "google") and settings.AI_VIDEO_ACTIVATED_PROVIDER != norm_p:
            logger.critical("%s Defense-in-depth: Disallowing unactivated provider dispatch!", log_ctx)
            return {"status": GenerationStatus.FAILED.value, "error": "PROVIDER_NOT_ACTIVATED", "blocked": True}

        logger.info("%s Submitting generation request to provider '%s'", log_ctx, provider.provider_name)
        try:
            if generation_mode == GenerationMode.IMAGE_TO_VIDEO.value:
                req = ImageToVideoRequest(
                    prompt=prompt,
                    model=model_name,
                    image_storage_key=storage_key,
                    source_image_asset_id=source_image_asset_id,
                    negative_prompt=negative_prompt,
                    duration_seconds=requested_duration,
                    aspect_ratio=aspect_ratio,
                    resolution=requested_resolution,
                    user_id=user_id,
                    idempotency_key=idempotency_key,
                )
                submit_resp = await provider.generate_from_image(req)
            else:
                req = TextToVideoRequest(
                    prompt=prompt,
                    model=model_name,
                    negative_prompt=negative_prompt,
                    duration_seconds=requested_duration,
                    aspect_ratio=aspect_ratio,
                    resolution=requested_resolution,
                    user_id=user_id,
                    idempotency_key=idempotency_key,
                )
                submit_resp = await provider.generate_from_text(req)

            provider_job_id = submit_resp.provider_job_id
            logger.info("%s Received provider job identifier: %s", log_ctx, provider_job_id)

            # Persist provider job id and advance to SUBMITTED atomically
            session, gen = await _get_db_session()
            try:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                res = await session.execute(stmt)
                db_record = res.scalars().first()
                if db_record:
                    if db_record.status == GenerationStatus.CANCELLING.value:
                        logger.info("%s Job was marked CANCELLING during submission. Persisting provider ID for cancellation handshake.", log_ctx)
                        db_record.provider_job_id = provider_job_id
                        db_record.provider_metadata = submit_resp.raw_metadata
                        await session.commit()
                    elif db_record.status in (GenerationStatus.SUBMITTING.value, GenerationStatus.UNKNOWN_SUBMISSION.value):
                        db_record.transition_to(GenerationStatus.SUBMITTED.value, progress=10)
                        db_record.provider_job_id = provider_job_id
                        db_record.provider_metadata = submit_resp.raw_metadata
                        await session.commit()
                    elif db_record.status in TERMINAL_STATES:
                        logger.warning("%s Job reached terminal state '%s' during submission. Aborting task.", log_ctx, db_record.status)
                        return {"status": db_record.status, "skipped": True}
            finally:
                await _close_session(session, gen)

        except VideoProviderTimeoutError as vte:
            # Scenario A: Ambiguous timeout during initial submission (e.g. Runway timeout)
            # Do NOT retry blindly! Transition to UNKNOWN_SUBMISSION and circuit-break.
            logger.error("%s Ambiguous provider timeout during submission: %s. Quota reserved; marking UNKNOWN_SUBMISSION.", log_ctx, vte.message)
            session, gen = await _get_db_session()
            try:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                res = await session.execute(stmt)
                db_record = res.scalars().first()
                if db_record and db_record.status == GenerationStatus.SUBMITTING.value:
                    db_record.transition_to(
                        GenerationStatus.UNKNOWN_SUBMISSION.value,
                        error_code="AMBIGUOUS_SUBMISSION_TIMEOUT",
                        error_message=f"Ambiguous timeout during provider submission: {vte.message}"
                    )
                    params = dict(db_record.parameters or {})
                    params["circuit_broken"] = True
                    params["timeout_error"] = vte.message
                    db_record.parameters = params
                    await session.commit()
            finally:
                await _close_session(session, gen)
            return {
                "status": GenerationStatus.UNKNOWN_SUBMISSION.value,
                "generation_id": generation_id,
                "error": "AMBIGUOUS_SUBMISSION_TIMEOUT",
                "circuit_break": True,
            }

        except VideoProviderError as vpe:
            logger.error("%s Provider error during submission: %s", log_ctx, vpe.message)
            session, gen = await _get_db_session()
            try:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                res = await session.execute(stmt)
                db_record = res.scalars().first()
                if db_record and db_record.status not in TERMINAL_STATES:
                    db_record.transition_to(
                        GenerationStatus.FAILED.value,
                        error_code=type(vpe).__name__,
                        error_message=vpe.message
                    )
                    await session.commit()
            finally:
                await _close_session(session, gen)
            return {"status": GenerationStatus.FAILED.value, "error": vpe.message}

    else:
        logger.info(
            "%s Idempotent task recovery detected. Resuming polling with provider job %s",
            log_ctx, provider_job_id
        )

    # ── Step 3: Transition to PROCESSING ─────────────────────────────────────
    session, gen = await _get_db_session()
    skip_polling_to_step5 = False
    try:
        stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
        res = await session.execute(stmt)
        db_record = res.scalars().first()
        if db_record and db_record.status == GenerationStatus.SUBMITTED.value:
            db_record.transition_to(GenerationStatus.PROCESSING.value, progress=15)
            await session.commit()
        elif db_record and db_record.status == GenerationStatus.CANCELLING.value:
            # Cancellation was requested, keep as CANCELLING so Step 4 handles provider handshake
            pass
        elif db_record and db_record.status in (GenerationStatus.DOWNLOADING.value, GenerationStatus.VALIDATING.value):
            # Already completed upstream; skip polling and proceed directly to download & validation
            skip_polling_to_step5 = True
        elif db_record and db_record.status in TERMINAL_STATES:
            logger.warning("%s Job reached terminal state '%s' before processing. Aborting task.", log_ctx, db_record.status)
            return {"status": db_record.status, "skipped": True}
    finally:
        await _close_session(session, gen)

    # ── Step 4: Status Polling Loop ──────────────────────────────────────────
    logger.info("%s Checking provider status polling requirement", log_ctx)
    start_time = time.monotonic()
    consecutive_poll_failures = 0
    max_consecutive_failures = 3
    consecutive_rate_limits = 0
    max_rate_limits = 5

    while not skip_polling_to_step5:
        elapsed = time.monotonic() - start_time
        if elapsed > max_poll_seconds:
            logger.error("%s Polling exceeded maximum deadline of %ss", log_ctx, max_poll_seconds)
            session, gen = await _get_db_session()
            try:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                res = await session.execute(stmt)
                db_record = res.scalars().first()
                if db_record and db_record.status not in TERMINAL_STATES:
                    db_record.transition_to(
                        GenerationStatus.FAILED.value,
                        error_code="PROVIDER_TIMEOUT",
                        error_message=f"Generation timed out after {int(elapsed)} seconds"
                    )
                    await session.commit()
            finally:
                await _close_session(session, gen)
            return {"status": GenerationStatus.FAILED.value, "error": "PROVIDER_TIMEOUT"}

        await asyncio.sleep(poll_interval_seconds)

        # AI-V6 Phase 4.1: Emergency Shutdown Handshake during polling
        if settings.AI_VIDEO_EMERGENCY_SHUTDOWN:
            logger.warning("%s Emergency shutdown active during polling. Initiating cancellation handshake.", log_ctx)
            try:
                cancel_resp = await provider.cancel_job(provider_job_id)
            except VideoProviderJobNotFoundError:
                cancel_resp = VideoJobCancelResponse(
                    provider=provider.provider_name,
                    provider_job_id=provider_job_id,
                    cancelled=True,
                    cancellation_outcome="CONFIRMED",
                    message="Provider reported job not found; cancellation treated as confirmed."
                )
            except Exception as ce:
                logger.error("%s Provider cancel call raised exception during shutdown: %s", log_ctx, ce)
                cancel_resp = None

            if cancel_resp and cancel_resp.cancellation_outcome == "REJECTED_TOO_LATE":
                logger.warning("%s Provider already rendered video during shutdown. Continuing to deliver asset.", log_ctx)
                break
            elif cancel_resp and (cancel_resp.cancellation_outcome == "CONFIRMED" or cancel_resp.cancelled is True):
                session, gen = await _get_db_session()
                try:
                    stmt_c = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                    res_c = await session.execute(stmt_c)
                    rec_c = res_c.scalars().first()
                    if rec_c and rec_c.status not in TERMINAL_STATES:
                        rec_c.transition_to(
                            GenerationStatus.CANCELLED.value,
                            error_code="EMERGENCY_SHUTDOWN",
                            error_message="Cancelled via emergency shutdown handshake."
                        )
                        await session.commit()
                finally:
                    await _close_session(session, gen)
                return {"status": GenerationStatus.CANCELLED.value, "generation_id": generation_id, "emergency_shutdown": True}
            else:
                session, gen = await _get_db_session()
                try:
                    stmt_c = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                    res_c = await session.execute(stmt_c)
                    rec_c = res_c.scalars().first()
                    if rec_c and rec_c.status not in TERMINAL_STATES:
                        if rec_c.status != GenerationStatus.CANCELLING.value:
                            rec_c.transition_to(GenerationStatus.CANCELLING.value)
                        p = dict(rec_c.parameters or {})
                        p["ambiguous_shutdown"] = True
                        rec_c.parameters = p
                        await session.commit()
                finally:
                    await _close_session(session, gen)
                return {
                    "status": GenerationStatus.CANCELLING.value,
                    "generation_id": generation_id,
                    "ambiguous_shutdown": True,
                    "reservation_preserved": True,
                }

        # Cancellation Handshake Check (Scenario G)
        session, gen = await _get_db_session()
        try:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id)
            res = await session.execute(stmt)
            db_record = res.scalars().first()
            if db_record and db_record.status == GenerationStatus.CANCELLED.value:
                logger.info("%s Job was cancelled in database. Notifying provider.", log_ctx)
                try:
                    await provider.cancel_job(provider_job_id)
                except Exception as ce:
                    logger.warning("%s Provider cancel notification error: %s", log_ctx, ce)
                return {"status": GenerationStatus.CANCELLED.value, "generation_id": generation_id}

            if db_record and db_record.status == GenerationStatus.CANCELLING.value:
                logger.info("%s Job is in CANCELLING state. Performing cancellation handshake with provider.", log_ctx)
                try:
                    cancel_resp = await provider.cancel_job(provider_job_id)
                except VideoProviderJobNotFoundError:
                    # Job does not exist on provider; safe to treat cancellation as confirmed
                    cancel_resp = VideoJobCancelResponse(
                        provider=provider.provider_name,
                        provider_job_id=provider_job_id,
                        cancelled=True,
                        cancellation_outcome="CONFIRMED",
                        message="Provider reported job not found; cancellation treated as confirmed."
                    )
                except Exception as ce:
                    logger.error("%s Provider cancel call raised exception: %s", log_ctx, ce)
                    cancel_resp = None

                if cancel_resp and cancel_resp.cancellation_outcome == "REJECTED_TOO_LATE":
                    logger.warning(
                        "%s Provider rejected cancellation (outcome=REJECTED_TOO_LATE; rendering complete). Proceeding to asset ingestion and charging.",
                        log_ctx
                    )
                    # Downstream provider rendered the video and charges will apply. Deliver asset to user!
                    break
                elif cancel_resp and (cancel_resp.cancellation_outcome == "CONFIRMED" or cancel_resp.cancelled is True):
                    logger.info("%s Provider confirmed cancellation. Transitioning to CANCELLED and releasing quota reservation.", log_ctx)
                    stmt_c = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                    res_c = await session.execute(stmt_c)
                    rec_c = res_c.scalars().first()
                    if rec_c and rec_c.status not in TERMINAL_STATES:
                        rec_c.transition_to(GenerationStatus.CANCELLED.value)
                        await session.commit()
                    return {"status": GenerationStatus.CANCELLED.value, "generation_id": generation_id}
                else:
                    logger.warning(
                        "%s Provider cancellation outcome ambiguous (%s). Polling status to determine final state.",
                        log_ctx, getattr(cancel_resp, "cancellation_outcome", "UNKNOWN")
                    )
        finally:
            await _close_session(session, gen)

        # Poll provider status with exponential backoff on HTTP 429
        try:
            status_resp = await provider.get_job_status(provider_job_id)
            consecutive_poll_failures = 0
            consecutive_rate_limits = 0
        except VideoProviderRateLimitError as rle:
            consecutive_rate_limits += 1
            backoff_delay = min(30.0, 2.0 ** consecutive_rate_limits)
            logger.warning(
                "%s Provider rate limit HTTP 429 encountered (%d/%d). Backing off for %.1fs: %s",
                log_ctx, consecutive_rate_limits, max_rate_limits, backoff_delay, rle.message
            )
            if consecutive_rate_limits >= max_rate_limits:
                logger.error("%s Provider rate limit retries exhausted. Failing job.", log_ctx)
                session, gen = await _get_db_session()
                try:
                    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                    res = await session.execute(stmt)
                    db_record = res.scalars().first()
                    if db_record and db_record.status not in TERMINAL_STATES:
                        db_record.transition_to(
                            GenerationStatus.FAILED.value,
                            error_code="PROVIDER_RATE_LIMIT_EXCEEDED",
                            error_message="Provider rate limit retries exhausted after exponential backoff"
                        )
                        await session.commit()
                finally:
                    await _close_session(session, gen)
                return {"status": GenerationStatus.FAILED.value, "error": "PROVIDER_RATE_LIMIT_EXCEEDED"}
            await asyncio.sleep(backoff_delay)
            continue
        except VideoProviderTimeoutError as te:
            consecutive_poll_failures += 1
            logger.warning("%s Provider status poll timeout attempt %s: %s", log_ctx, consecutive_poll_failures, te)
            if consecutive_poll_failures >= max_consecutive_failures:
                logger.error("%s Max consecutive poll failures reached. Failing job.", log_ctx)
                session, gen = await _get_db_session()
                try:
                    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                    res = await session.execute(stmt)
                    db_record = res.scalars().first()
                    if db_record and db_record.status not in TERMINAL_STATES:
                        db_record.transition_to(
                            GenerationStatus.FAILED.value,
                            error_code="PROVIDER_POLL_TIMEOUT",
                            error_message="Repeated timeouts while querying provider status"
                        )
                        await session.commit()
                finally:
                    await _close_session(session, gen)
                return {"status": GenerationStatus.FAILED.value, "error": "PROVIDER_POLL_TIMEOUT"}
            continue
        except VideoProviderError as vpe:
            logger.error("%s Provider returned error during status check: %s", log_ctx, vpe.message)
            session, gen = await _get_db_session()
            try:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                res = await session.execute(stmt)
                db_record = res.scalars().first()
                if db_record and db_record.status not in TERMINAL_STATES:
                    db_record.transition_to(
                        GenerationStatus.FAILED.value,
                        error_code=type(vpe).__name__,
                        error_message=vpe.message
                    )
                    await session.commit()
            finally:
                await _close_session(session, gen)
            return {"status": GenerationStatus.FAILED.value, "error": vpe.message}

        # Handle provider terminal statuses
        if status_resp.status == "FAILED":
            logger.error("%s Provider reported job failure: %s", log_ctx, status_resp.error_message)
            session, gen = await _get_db_session()
            try:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                res = await session.execute(stmt)
                db_record = res.scalars().first()
                if db_record and db_record.status not in TERMINAL_STATES:
                    db_record.transition_to(
                        GenerationStatus.FAILED.value,
                        error_code=status_resp.error_code or "PROVIDER_FAILURE",
                        error_message=status_resp.error_message or "Provider reported rendering failure"
                    )
                    await session.commit()
            finally:
                await _close_session(session, gen)
            return {"status": GenerationStatus.FAILED.value, "error": status_resp.error_code}

        if status_resp.status == "CANCELLED":
            logger.info("%s Provider reported job cancelled", log_ctx)
            session, gen = await _get_db_session()
            try:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
                res = await session.execute(stmt)
                db_record = res.scalars().first()
                if db_record and db_record.status not in TERMINAL_STATES:
                    db_record.transition_to(GenerationStatus.CANCELLED.value)
                    await session.commit()
            finally:
                await _close_session(session, gen)
            return {"status": GenerationStatus.CANCELLED.value, "generation_id": generation_id}

        if status_resp.status == "COMPLETED":
            logger.info("%s Provider reported job completion. Entering download & validation pipeline.", log_ctx)
            break

        # In-flight progress update
        session, gen = await _get_db_session()
        try:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
            res = await session.execute(stmt)
            db_record = res.scalars().first()
            if db_record and db_record.status == GenerationStatus.PROCESSING.value:
                new_progress = max(db_record.progress_percentage, min(80, status_resp.progress_percentage))
                db_record.progress_percentage = new_progress
                await session.commit()
        finally:
            await _close_session(session, gen)

    # ── Step 5: Download & Validation Pipeline ────────────────────────────────
    session, gen = await _get_db_session()
    try:
        stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
        res = await session.execute(stmt)
        db_record = res.scalars().first()
        if db_record and db_record.status in (GenerationStatus.PROCESSING.value, GenerationStatus.CANCELLING.value):
            db_record.transition_to(GenerationStatus.DOWNLOADING.value, progress=85)
            await session.commit()
        elif db_record and db_record.status in TERMINAL_STATES:
            logger.warning("%s Job reached terminal state '%s' before downloading. Aborting task.", log_ctx, db_record.status)
            return {"status": db_record.status, "skipped": True}
    finally:
        await _close_session(session, gen)

    # Fetch output result
    result_resp = await provider.get_job_result(provider_job_id)
    upstream_settled_cost = (
        result_resp.actual_cost_usd 
        if (result_resp.actual_cost_usd is not None and result_resp.actual_cost_usd > 0) 
        else None
    )

    # Ingest ephemeral provider URL into permanent OmniCut storage with SSRF protection
    storage_svc = get_storage_service()
    try:
        permanent_key, ingested_size, checksum = await ingest_provider_video(
            result_resp.video_url,
            user_id=user_id,
            generation_id=generation_id,
            storage_service=storage_svc,
        )
    except Exception as ie:
        logger.error("%s Media ingestion/SSRF check failed: %s", log_ctx, ie)
        session, gen = await _get_db_session()
        try:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
            res = await session.execute(stmt)
            db_record = res.scalars().first()
            if db_record and db_record.status not in TERMINAL_STATES:
                # Upstream generation succeeded; record provider liability despite downstream failure (C-02)
                cost_to_bill = upstream_settled_cost or db_record.estimated_provider_cost
                if cost_to_bill is not None and cost_to_bill > 0:
                    db_record.actual_provider_cost = cost_to_bill
                    if db_record.exchange_rate:
                        db_record.converted_amount = AIVideoService.calculate_cost_in_ngn(
                            cost_to_bill, db_record.exchange_rate
                        )
                db_record.transition_to(
                    GenerationStatus.FAILED.value,
                    error_code="OUTPUT_INGESTION_FAILED",
                    error_message=str(ie)
                )
                await session.commit()
        finally:
            await _close_session(session, gen)
        return {"status": GenerationStatus.FAILED.value, "error": str(ie)}

    # Transition DOWNLOADING -> VALIDATING
    session, gen = await _get_db_session()
    try:
        stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
        res = await session.execute(stmt)
        db_record = res.scalars().first()
        if db_record and db_record.status == GenerationStatus.DOWNLOADING.value:
            db_record.transition_to(GenerationStatus.VALIDATING.value, progress=95)
            await session.commit()
        elif db_record and db_record.status in TERMINAL_STATES:
            logger.warning("%s Job reached terminal state '%s' before validating. Aborting task.", log_ctx, db_record.status)
            return {"status": db_record.status, "skipped": True}
    finally:
        await _close_session(session, gen)

    # Validate output media attributes
    is_valid, validation_error = validate_mock_output(result_resp)
    if not is_valid:
        logger.error("%s Media validation failed: %s", log_ctx, validation_error)
        session, gen = await _get_db_session()
        try:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
            res = await session.execute(stmt)
            db_record = res.scalars().first()
            if db_record and db_record.status not in TERMINAL_STATES:
                # Upstream generation succeeded; record provider liability despite downstream failure (C-02)
                cost_to_bill = upstream_settled_cost or db_record.estimated_provider_cost
                if cost_to_bill is not None and cost_to_bill > 0:
                    db_record.actual_provider_cost = cost_to_bill
                    if db_record.exchange_rate:
                        db_record.converted_amount = AIVideoService.calculate_cost_in_ngn(
                            cost_to_bill, db_record.exchange_rate
                        )
                db_record.transition_to(
                    GenerationStatus.FAILED.value,
                    error_code="OUTPUT_VALIDATION_FAILED",
                    error_message=validation_error
                )
                await session.commit()
        finally:
            await _close_session(session, gen)
        return {"status": GenerationStatus.FAILED.value, "error": validation_error}

    # Transition VALIDATING -> COMPLETED
    session, gen = await _get_db_session()
    try:
        stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
        res = await session.execute(stmt)
        db_record = res.scalars().first()
        if db_record and db_record.status == GenerationStatus.VALIDATING.value:
            db_record.transition_to(GenerationStatus.COMPLETED.value, progress=100)
            db_record.storage_key = permanent_key
            db_record.output_duration = result_resp.duration_seconds
            db_record.output_resolution = f"{result_resp.width}x{result_resp.height}"
            db_record.output_file_size = ingested_size or result_resp.file_size_bytes
            db_record.mime_type = result_resp.mime_type
            if result_resp.actual_cost_usd is not None:
                db_record.actual_provider_cost = result_resp.actual_cost_usd
                if db_record.exchange_rate:
                    db_record.converted_amount = AIVideoService.calculate_cost_in_ngn(
                        result_resp.actual_cost_usd, db_record.exchange_rate
                    )
            meta = dict(result_resp.raw_metadata or {})
            meta["sha256_checksum"] = checksum
            meta["original_provider_url"] = result_resp.video_url
            db_record.output_metadata = meta
            await session.commit()
            logger.info("%s Video generation job completed successfully: %s", log_ctx, permanent_key)
        elif db_record and db_record.status in TERMINAL_STATES:
            logger.warning("%s Job reached terminal state '%s' before completion. Aborting completion.", log_ctx, db_record.status)
            return {"status": db_record.status, "skipped": True}
    finally:
        await _close_session(session, gen)

    return {
        "status": GenerationStatus.COMPLETED.value,
        "generation_id": generation_id,
        "video_url": permanent_key,
        "duration_seconds": result_resp.duration_seconds,
        "resolution": f"{result_resp.width}x{result_resp.height}",
    }


# ── Celery Task Entrypoint ───────────────────────────────────────────────────

@celery_app.task(
    bind=True,
    name="apps.worker.src.tasks.video_gen.generate_ai_video_task",
    max_retries=3,
    default_retry_delay=5.0
)
def generate_ai_video_task(
    self,
    generation_id: str,
    poll_interval_seconds: float = 1.0,
    max_poll_seconds: float = 120.0
) -> Dict[str, Any]:
    """
    Celery background worker entrypoint for asynchronous video generation.
    Supports running independently in standalone Celery worker processes.
    """
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    task_id = self.request.id if self.request else None

    if loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                lambda: asyncio.run(
                    run_video_generation_logic(
                        generation_id=generation_id,
                        poll_interval_seconds=poll_interval_seconds,
                        max_poll_seconds=max_poll_seconds,
                        task_id=task_id
                    )
                )
            )
            return future.result()
    else:
        return loop.run_until_complete(
            run_video_generation_logic(
                generation_id=generation_id,
                poll_interval_seconds=poll_interval_seconds,
                max_poll_seconds=max_poll_seconds,
                task_id=task_id
            )
        )

