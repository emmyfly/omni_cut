"""
OmniCut AI Video Studio — Phase 4.1 Configuration and Safety Controls Test Suite
================================================================================
Comprehensive verification for AI-V6 Phase 4.1:
1. Configuration validation & fail-closed behavior (defaults, single-provider, disabled live pilot).
2. Environment isolation safeguards (sandbox rejecting production DB, Redis, and S3).
3. Secret-redaction logging safeguards (Bearer tokens, Runway keys, Google keys).
4. API endpoint guardrails (Emergency shutdown HTTP 503, disabled live provider HTTP 503, provider mismatch HTTP 400).
5. Worker emergency shutdown handling across all 6 job states:
   - State 1: QUEUED -> CANCELLED, quota released.
   - State 2: CANCELLED -> Terminal, skipped.
   - State 3: UNKNOWN_SUBMISSION -> Preserved reservation, circuit-broken, no refund.
   - State 4: DOWNLOADING/VALIDATING -> Completed, delivered, billed.
   - State 5: COMPLETED -> Terminal, skipped.
   - State 6: In-flight handshake:
     * 6a: Handshake confirmed -> CANCELLED, quota released.
     * 6b: Handshake rejected too late (already rendered) -> COMPLETED, asset delivered.
     * 6c: Handshake ambiguous (timeout/error) -> CANCELLING, reservation preserved.

Strict boundary conditions:
- ZERO real external provider calls.
- ZERO credentials created or exposed.
- In-memory / isolated SQLite database fixtures only.
"""

import os
import uuid
import logging
from decimal import Decimal
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select

from apps.api.src.core.config import Settings, settings
from apps.api.src.core.logging_sanitizer import (
    SecretRedactionFilter,
    redact_secrets,
)
from apps.api.src.db.models.user import User
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
    TERMINAL_STATES,
)
from apps.api.src.ai.video_base_provider import (
    BaseAIVideoProvider,
    TextToVideoRequest,
    VideoGenerationJobResponse,
    VideoJobStatusResponse,
    VideoJobCancelResponse,
    VideoJobResultResponse,
    VideoProviderTimeoutError,
    VideoProviderError,
    VideoProviderJobNotFoundError,
)
from apps.worker.src.tasks.video_gen import run_video_generation_logic
from apps.api.src.api.v1.ai_video import check_generation_safety_guardrails
from apps.api.tests.conftest import TestingSessionLocal
from fastapi import HTTPException


# ── Fixtures & Helpers ────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def scoped_settings_reset():
    """Resets Phase 4.1 settings to safe defaults after each test."""
    prev_live = settings.AI_VIDEO_LIVE_PILOT_ENABLED
    prev_provider = settings.AI_VIDEO_ACTIVATED_PROVIDER
    prev_shutdown = settings.AI_VIDEO_EMERGENCY_SHUTDOWN
    prev_budget = settings.PILOT_MAX_BUDGET_USD
    yield
    settings.AI_VIDEO_LIVE_PILOT_ENABLED = prev_live
    settings.AI_VIDEO_ACTIVATED_PROVIDER = prev_provider
    settings.AI_VIDEO_EMERGENCY_SHUTDOWN = prev_shutdown
    settings.PILOT_MAX_BUDGET_USD = prev_budget


async def _create_test_user(email: str, tier: str = "creator") -> User:
    async with TestingSessionLocal() as session:
        user = User(
            id=str(uuid.uuid4()),
            email=email,
            hashed_password="mockpasswordhash",
            full_name=f"Creator {email}",
            tier=tier,
            is_active=True,
            is_superuser=False,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


class MockStorageService:
    def __init__(self):
        self.files = {}

    async def upload_file(self, key: str, file_path: str, content_type: str = "video/mp4") -> str:
        with open(file_path, "rb") as f:
            self.files[key] = f.read()
        return f"https://cdn.omnicut.africa/{key}"


# ══════════════════════════════════════════════════════════════════════════════
# 1. CONFIGURATION VALIDATION & FAIL-CLOSED TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestConfigurationDefaultsAndValidation:
    """Verifies default safe behavior, single-provider validation, and fail-closed checks."""

    def test_default_configuration_safe_state(self):
        """Missing/default configuration must default to safe behavior."""
        cfg = Settings(
            AI_VIDEO_LIVE_PILOT_ENABLED=False,
            AI_VIDEO_ACTIVATED_PROVIDER="none",
            AI_VIDEO_EMERGENCY_SHUTDOWN=False,
        )
        assert cfg.AI_VIDEO_LIVE_PILOT_ENABLED is False
        assert cfg.AI_VIDEO_ACTIVATED_PROVIDER == "none"
        assert cfg.AI_VIDEO_EMERGENCY_SHUTDOWN is False
        assert cfg.effective_activated_provider == "none"

    def test_mock_provider_activation_permitted(self):
        """Mock provider activation is permitted even when live pilot is disabled."""
        cfg = Settings(
            AI_VIDEO_LIVE_PILOT_ENABLED=False,
            AI_VIDEO_ACTIVATED_PROVIDER="mock",
        )
        assert cfg.AI_VIDEO_ACTIVATED_PROVIDER == "mock"
        assert cfg.effective_activated_provider == "mock"

    def test_invalid_provider_fails_closed(self):
        """Invalid provider selection must raise a critical configuration error."""
        with pytest.raises(ValueError, match="Invalid AI_VIDEO_ACTIVATED_PROVIDER"):
            Settings(AI_VIDEO_ACTIVATED_PROVIDER="openai_sora_unsupported")

    def test_multiple_providers_fail_closed(self):
        """Multiple providers cannot be active simultaneously."""
        with pytest.raises(ValueError, match="Invalid AI_VIDEO_ACTIVATED_PROVIDER"):
            Settings(AI_VIDEO_ACTIVATED_PROVIDER="runway,google_gemini")

    def test_live_provider_disallowed_when_live_pilot_disabled(self):
        """Activating a live provider when live pilot is disabled must fail closed."""
        with pytest.raises(ValueError, match="Fail-closed safety protection enforced"):
            Settings(
                AI_VIDEO_LIVE_PILOT_ENABLED=False,
                AI_VIDEO_ACTIVATED_PROVIDER="runway",
            )

        with pytest.raises(ValueError, match="Fail-closed safety protection enforced"):
            Settings(
                AI_VIDEO_LIVE_PILOT_ENABLED=False,
                AI_VIDEO_ACTIVATED_PROVIDER="google_gemini",
            )

    def test_live_provider_allowed_when_pilot_enabled(self):
        """A single live provider can be activated when live pilot is explicitly enabled."""
        cfg = Settings(
            AI_VIDEO_LIVE_PILOT_ENABLED=True,
            AI_VIDEO_ACTIVATED_PROVIDER="runway",
        )
        assert cfg.AI_VIDEO_ACTIVATED_PROVIDER == "runway"
        assert cfg.effective_activated_provider == "runway"

    def test_budget_ceiling_validation(self):
        """Negative pilot budget must raise validation error."""
        with pytest.raises(ValueError, match="PILOT_MAX_BUDGET_USD cannot be negative"):
            Settings(PILOT_MAX_BUDGET_USD=Decimal("-1.00"))

    def test_emergency_shutdown_overrides_activation(self):
        """Emergency shutdown must override provider activation settings to 'none'."""
        cfg = Settings(
            AI_VIDEO_LIVE_PILOT_ENABLED=True,
            AI_VIDEO_ACTIVATED_PROVIDER="runway",
            AI_VIDEO_EMERGENCY_SHUTDOWN=True,
        )
        assert cfg.is_emergency_shutdown is True
        assert cfg.effective_activated_provider == "none"


# ══════════════════════════════════════════════════════════════════════════════
# 2. ENVIRONMENT ISOLATION SAFEGUARDS
# ══════════════════════════════════════════════════════════════════════════════

class TestEnvironmentIsolation:
    """Verifies that sandbox mode rejects connection strings targeting production."""

    def test_sandbox_rejects_production_database(self):
        """Sandbox environment cannot point to a production database."""
        with pytest.raises(ValueError, match="Sandbox environment cannot target production database"):
            Settings(
                ENVIRONMENT="sandbox",
                DATABASE_URL="postgresql+asyncpg://omnicut_user:secret@postgres.prod.omnicut.internal:5432/omnicut_prod",
            )

    def test_sandbox_rejects_production_redis(self):
        """Sandbox environment cannot point to a production Redis instance."""
        with pytest.raises(ValueError, match="Sandbox environment cannot target production Redis"):
            Settings(
                ENVIRONMENT="sandbox",
                REDIS_URL="redis://:secret@prod-redis.internal:6379/0",
            )

    def test_sandbox_rejects_production_s3_bucket(self):
        """Sandbox environment cannot target production S3 bucket."""
        with pytest.raises(ValueError, match="Sandbox environment cannot use production S3 bucket"):
            Settings(
                ENVIRONMENT="sandbox",
                S3_BUCKET_NAME="omnicut-media-prod",
            )

    def test_sandbox_clean_configuration_passes(self):
        """Sandbox environment passes validation when using isolated sandbox endpoints."""
        cfg = Settings(
            ENVIRONMENT="sandbox",
            DATABASE_URL="postgresql+asyncpg://sandbox:pass@localhost:5432/omnicut_sandbox",
            REDIS_URL="redis://localhost:6379/1",
            S3_BUCKET_NAME="omnicut-sandbox-media",
            USE_LOCAL_STORAGE_FALLBACK=True,
        )
        assert cfg.ENVIRONMENT == "sandbox"
        assert cfg.S3_BUCKET_NAME == "omnicut-sandbox-media"


# ══════════════════════════════════════════════════════════════════════════════
# 3. SECRET REDACTION & LOGGING SAFEGUARDS
# ══════════════════════════════════════════════════════════════════════════════

class TestLoggingAndSecretRedactionSafeguards:
    """Verifies that sensitive tokens and API keys are redacted from logs and strings."""

    def test_redact_bearer_tokens(self):
        """Bearer tokens must be masked."""
        raw = "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig"
        sanitized = redact_secrets(raw)
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in sanitized
        assert "Bearer [REDACTED]" in sanitized

    def test_redact_runway_api_keys(self):
        """Runway API keys (rw_...) must be masked."""
        raw = "Using Runway credential rw_live_998877665544332211aabbcc"
        sanitized = redact_secrets(raw)
        assert "998877665544332211aabbcc" not in sanitized
        assert "rw_[REDACTED]" in sanitized

    def test_redact_google_api_keys(self):
        """Google API keys (AIza...) must be masked."""
        raw = "Initialized Gemini Omni Flash client with AIzaSyD9876543210ZYXWVUTSRQPONMLKJIHG"
        sanitized = redact_secrets(raw)
        assert "9876543210ZYXWVUTSRQPONMLKJIHG" not in sanitized
        assert "AIzaSy[REDACTED]" in sanitized

    def test_redact_dictionary_and_nested_structures(self):
        """Dictionaries containing secret parameters must be recursively sanitized."""
        payload = {
            "token": "Bearer my_super_secret_token_12345",
            "api_key": "rw_secret_runway_key_abcdef123",
            "safe_param": "landscape",
        }
        sanitized = redact_secrets(payload)
        assert "my_super_secret_token_12345" not in str(sanitized)
        assert "rw_secret_runway_key_abcdef123" not in str(sanitized)
        assert sanitized["safe_param"] == "landscape"

    def test_secret_redaction_logging_filter(self):
        """SecretRedactionFilter must intercept log records and sanitize messages."""
        redaction_filter = SecretRedactionFilter()
        record = logging.LogRecord(
            name="test_logger",
            level=logging.INFO,
            pathname=__file__,
            lineno=100,
            msg="Connecting to Runway with rw_live_secret1234567890 key",
            args=(),
            exc_info=None,
        )
        assert redaction_filter.filter(record) is True
        assert "rw_live_secret1234567890" not in record.msg
        assert "rw_[REDACTED]" in record.msg


# ══════════════════════════════════════════════════════════════════════════════
# 4. API ENDPOINT SAFETY GUARDRAILS
# ══════════════════════════════════════════════════════════════════════════════

class TestApiEndpointSafetyControls:
    """Verifies that endpoint guardrails block disallowed provider requests and emergency shutdown."""

    def test_emergency_shutdown_blocks_all_requests(self):
        """Emergency shutdown must block any generation request with HTTP 503."""
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True
        with pytest.raises(HTTPException) as exc_info:
            check_generation_safety_guardrails("mock")
        assert exc_info.value.status_code == 503
        assert "temporarily disabled due to emergency shutdown" in exc_info.value.detail

    def test_live_provider_blocked_when_pilot_disabled(self):
        """Live provider requests must be rejected with HTTP 503 when live pilot is disabled."""
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = False
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False

        with pytest.raises(HTTPException) as exc_info:
            check_generation_safety_guardrails("runway")
        assert exc_info.value.status_code == 503
        assert "AI_VIDEO_LIVE_PILOT_ENABLED is false" in exc_info.value.detail

        with pytest.raises(HTTPException) as exc_info:
            check_generation_safety_guardrails("google_gemini")
        assert exc_info.value.status_code == 503
        assert "AI_VIDEO_LIVE_PILOT_ENABLED is false" in exc_info.value.detail

    def test_non_activated_live_provider_blocked(self):
        """If a specific live provider is activated, requests for other providers must be rejected with HTTP 400."""
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = True
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "runway"
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False

        # Requesting google_gemini when runway is active
        with pytest.raises(HTTPException) as exc_info:
            check_generation_safety_guardrails("google_gemini")
        assert exc_info.value.status_code == 400
        assert "not currently activated" in exc_info.value.detail

    def test_mock_provider_allowed_under_normal_conditions(self):
        """Mock provider is permitted when emergency shutdown is false."""
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = False
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "none"
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False

        # Does not raise any exception
        check_generation_safety_guardrails("mock")


# ══════════════════════════════════════════════════════════════════════════════
# 5. WORKER EMERGENCY SHUTDOWN HANDLING (ALL 6 STATES)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
class TestWorkerEmergencyShutdownHandling:
    """Verifies state-specific emergency shutdown handling according to Section 3 specifications."""

    async def test_state1_queued_job_cancelled_and_reservation_released(self):
        """State 1: QUEUED job transitions to CANCELLED; quota reservation is released."""
        user = await _create_test_user("queued_shutdown@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Sunset over Kilimanjaro",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        result = await run_video_generation_logic(gen_id)
        assert result["status"] == GenerationStatus.CANCELLED.value
        assert result.get("emergency_shutdown") is True

        # Verify state in DB
        async with TestingSessionLocal() as session:
            res = await session.execute(select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id))
            rec = res.scalars().first()
            assert rec.status == GenerationStatus.CANCELLED.value
            assert rec.last_error_code == "EMERGENCY_SHUTDOWN"

    async def test_state2_confirmed_cancelled_job_skipped(self):
        """State 2: Confirmed CANCELLED job remains terminal, quota already released, skipped."""
        user = await _create_test_user("cancelled_shutdown@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.CANCELLED.value,
                prompt="Cancelled job",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        result = await run_video_generation_logic(gen_id)
        assert result["status"] == GenerationStatus.CANCELLED.value
        assert result.get("skipped") is True
        assert result.get("terminal") is True

    async def test_state3_unknown_submission_circuit_broken_reservation_preserved(self):
        """State 3: UNKNOWN_SUBMISSION job preserves reservation, does NOT refund, flags circuit-broken."""
        user = await _create_test_user("unknown_shutdown@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.UNKNOWN_SUBMISSION.value,
                prompt="Ambiguous submission job",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
                last_error_code="AMBIGUOUS_SUBMISSION_TIMEOUT",
                parameters={"circuit_broken": True},
            )
            session.add(gen)
            await session.commit()

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        result = await run_video_generation_logic(gen_id)
        assert result["status"] == GenerationStatus.UNKNOWN_SUBMISSION.value
        assert result.get("circuit_broken") is True
        assert result.get("skipped") is True

        # Quota remains reserved: status is UNKNOWN_SUBMISSION, not CANCELLED
        async with TestingSessionLocal() as session:
            res = await session.execute(select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id))
            rec = res.scalars().first()
            assert rec.status == GenerationStatus.UNKNOWN_SUBMISSION.value

    async def test_state4_downloading_validating_completes_delivery_and_bills(self):
        """State 4: Upstream-completed (DOWNLOADING/VALIDATING) completes download, validates, delivers asset, bills credits."""
        user = await _create_test_user("downloading_shutdown@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.DOWNLOADING.value,
                provider_job_id="mock_job_completed_123",
                prompt="Rendered sunset",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        mock_provider = AsyncMock(spec=BaseAIVideoProvider)
        mock_provider.provider_name = "mock"
        mock_provider.get_job_status.return_value = VideoJobStatusResponse(
            provider="mock",
            provider_job_id="mock_job_completed_123",
            status="COMPLETED",
            progress_percentage=100,
        )
        mock_provider.get_job_result.return_value = VideoJobResultResponse(
            provider="mock",
            provider_job_id="mock_job_completed_123",
            status="COMPLETED",
            video_url="https://media.omnicut.africa/safe_fixture.mp4",
            duration_seconds=5.0,
            width=1920,
            height=1080,
            file_size_bytes=2048576,
            mime_type="video/mp4",
            actual_cost_usd=Decimal("0.50"),
            raw_metadata={"completed": True},
        )

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        with patch("apps.worker.src.tasks.video_gen.ingest_provider_video") as mock_ingest:
            mock_ingest.return_value = ("storage/key/rendered.mp4", 2048576, "fakechecksum")

            result = await run_video_generation_logic(
                gen_id,
                provider_override=mock_provider,
                poll_interval_seconds=0.01,
                max_poll_seconds=2.0,
            )

            assert result["status"] == GenerationStatus.COMPLETED.value

        # Verify asset was delivered to library and completed in DB
        async with TestingSessionLocal() as session:
            res = await session.execute(select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id))
            rec = res.scalars().first()
            assert rec.status == GenerationStatus.COMPLETED.value
            assert rec.storage_key == "storage/key/rendered.mp4"
            assert rec.actual_provider_cost == Decimal("0.50")

    async def test_state5_completed_job_skipped(self):
        """State 5: Successfully COMPLETED job remains terminal and delivered, skipped."""
        user = await _create_test_user("completed_shutdown@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.COMPLETED.value,
                prompt="Already delivered asset",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
                storage_key="permanent/video.mp4",
            )
            session.add(gen)
            await session.commit()

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        result = await run_video_generation_logic(gen_id)
        assert result["status"] == GenerationStatus.COMPLETED.value
        assert result.get("skipped") is True
        assert result.get("terminal") is True

    async def test_state6a_in_flight_handshake_confirmed_cancels_and_releases(self):
        """State 6a: In-flight job with provider_job_id performs cancel handshake; provider confirms -> CANCELLED, quota released."""
        user = await _create_test_user("inflight_confirm@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.SUBMITTED.value,
                provider_job_id="inflight_job_111",
                prompt="In flight render",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        mock_provider = AsyncMock(spec=BaseAIVideoProvider)
        mock_provider.provider_name = "mock"
        mock_provider.cancel_job.return_value = VideoJobCancelResponse(
            provider="mock",
            provider_job_id="inflight_job_111",
            cancelled=True,
            cancellation_outcome="CONFIRMED",
            message="Handshake confirmed during emergency shutdown.",
        )

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        result = await run_video_generation_logic(
            gen_id,
            provider_override=mock_provider,
        )

        assert result["status"] == GenerationStatus.CANCELLED.value
        assert result.get("emergency_shutdown") is True
        mock_provider.cancel_job.assert_awaited_once_with("inflight_job_111")

        # Confirm DB status
        async with TestingSessionLocal() as session:
            res = await session.execute(select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id))
            rec = res.scalars().first()
            assert rec.status == GenerationStatus.CANCELLED.value
            assert rec.last_error_code == "EMERGENCY_SHUTDOWN"

    async def test_state6b_in_flight_handshake_rejected_too_late_delivers_asset(self):
        """State 6b: In-flight handshake rejected (REJECTED_TOO_LATE; upstream already rendered) -> delivers asset, COMPLETED."""
        user = await _create_test_user("inflight_toolate@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.SUBMITTED.value,
                provider_job_id="inflight_job_222",
                prompt="Already rendered in-flight",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        mock_provider = AsyncMock(spec=BaseAIVideoProvider)
        mock_provider.provider_name = "mock"
        # Cancel handshake rejected because render finished
        mock_provider.cancel_job.return_value = VideoJobCancelResponse(
            provider="mock",
            provider_job_id="inflight_job_222",
            cancelled=False,
            cancellation_outcome="REJECTED_TOO_LATE",
            message="Rendering already finished.",
        )
        mock_provider.get_job_status.return_value = VideoJobStatusResponse(
            provider="mock",
            provider_job_id="inflight_job_222",
            status="COMPLETED",
            progress_percentage=100,
        )
        mock_provider.get_job_result.return_value = VideoJobResultResponse(
            provider="mock",
            provider_job_id="inflight_job_222",
            status="COMPLETED",
            video_url="https://media.omnicut.africa/safe_render.mp4",
            duration_seconds=5.0,
            width=1920,
            height=1080,
            file_size_bytes=2048576,
            mime_type="video/mp4",
            actual_cost_usd=Decimal("0.50"),
        )

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        with patch("apps.worker.src.tasks.video_gen.ingest_provider_video") as mock_ingest:
            mock_ingest.return_value = ("storage/key/toolate.mp4", 2048576, "fakechecksum2")

            result = await run_video_generation_logic(
                gen_id,
                provider_override=mock_provider,
                poll_interval_seconds=0.01,
                max_poll_seconds=2.0,
            )

            assert result["status"] == GenerationStatus.COMPLETED.value

        # Confirm DB shows completed and asset preserved
        async with TestingSessionLocal() as session:
            res = await session.execute(select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id))
            rec = res.scalars().first()
            assert rec.status == GenerationStatus.COMPLETED.value
            assert rec.storage_key == "storage/key/toolate.mp4"

    async def test_state6c_in_flight_handshake_ambiguous_preserves_reservation(self):
        """State 6c: In-flight handshake timeout/error -> preserves reservation in CANCELLING, flags ambiguous, avoids duplicate billing."""
        user = await _create_test_user("inflight_ambiguous@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.SUBMITTED.value,
                provider_job_id="inflight_job_333",
                prompt="Ambiguous shutdown render",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        mock_provider = AsyncMock(spec=BaseAIVideoProvider)
        mock_provider.provider_name = "mock"
        # Network timeout or failure during emergency cancel call
        mock_provider.cancel_job.side_effect = VideoProviderTimeoutError("Cancel call timed out")

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        result = await run_video_generation_logic(
            gen_id,
            provider_override=mock_provider,
        )

        assert result["status"] == GenerationStatus.CANCELLING.value
        assert result.get("ambiguous_shutdown") is True
        assert result.get("reservation_preserved") is True

        # Confirm DB preserves reservation in CANCELLING with ambiguous parameter
        async with TestingSessionLocal() as session:
            res = await session.execute(select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id))
            rec = res.scalars().first()
            assert rec.status == GenerationStatus.CANCELLING.value
            assert rec.parameters.get("ambiguous_shutdown") is True

        mock_provider = AsyncMock(spec=BaseAIVideoProvider)
        mock_provider.provider_name = "mock"
        # Network timeout or failure during emergency cancel call
        mock_provider.cancel_job.side_effect = VideoProviderTimeoutError("Cancel call timed out")

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        result = await run_video_generation_logic(
            gen_id,
            provider_override=mock_provider,
        )

        assert result["status"] == GenerationStatus.CANCELLING.value
        assert result.get("ambiguous_shutdown") is True
        assert result.get("reservation_preserved") is True

        # Confirm DB preserves reservation in CANCELLING with ambiguous parameter
        async with TestingSessionLocal() as session:
            res = await session.execute(select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id))
            rec = res.scalars().first()
            assert rec.status == GenerationStatus.CANCELLING.value
            assert rec.parameters.get("ambiguous_shutdown") is True
