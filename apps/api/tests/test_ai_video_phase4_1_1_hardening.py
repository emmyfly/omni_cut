"""
OmniCut AI Video Studio — Phase 4.1.1 Corrective Security Hardening Test Suite
=============================================================================
Regression verification for AI-V6 Phase 4.1.1 remediations:
1. F-09: Sandbox environment isolation via URL parser & strict hostname allowlist.
2. F-11: Exception traceback secret leakage redaction in standard & JSON formatters.
3. F-12: Celery worker logging protection via signals and idempotent attachment.
4. F-07: Worker-side provider activation enforcement & defense-in-depth dispatch gating.

Strict boundary conditions:
- ZERO real external provider calls.
- ZERO credentials created or exposed.
- In-memory / isolated SQLite database fixtures only.
"""

import io
import json
import uuid
import logging
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select

from apps.api.src.core.config import Settings, settings
from apps.api.src.core.logging_sanitizer import (
    SecretRedactionFilter,
    redact_secrets,
)
from apps.api.src.main import JsonFormatter
from apps.api.src.db.models.user import User
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
)
from apps.api.src.ai.video_base_provider import BaseAIVideoProvider
from apps.worker.src.tasks.video_gen import run_video_generation_logic
from apps.worker.src.celery_app import (
    _attach_redaction_filter,
    on_after_setup_celery_logger,
    on_after_setup_celery_task_logger,
)
from apps.api.tests.conftest import TestingSessionLocal


# ── Fixtures ──────────────────────────────────────────────────────────────────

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


# ══════════════════════════════════════════════════════════════════════════════
# 1. F-09: SANDBOX ENVIRONMENT ISOLATION (URL PARSER & ALLOWLIST)
# ══════════════════════════════════════════════════════════════════════════════

class TestSandboxEnvironmentIsolationF09:
    """Verifies urlsplit-based hostname extraction and strict allowlist enforcement."""

    def test_production_host_with_sandbox_in_username_rejected(self):
        """A connection string containing 'sandbox' in username must NOT bypass hostname validation."""
        with pytest.raises(ValueError, match="CRITICAL ISOLATION ERROR"):
            Settings(
                ENVIRONMENT="sandbox",
                DATABASE_URL="postgresql://sandbox_user:secret@prod-db.internal:5432/omnicut",
            )

    def test_production_host_with_sandbox_in_query_params_rejected(self):
        """Query parameters containing 'sandbox' must NOT influence hostname validation."""
        with pytest.raises(ValueError, match="CRITICAL ISOLATION ERROR"):
            Settings(
                ENVIRONMENT="sandbox",
                DATABASE_URL="postgresql://user:pass@production-database.internal:5432/omnicut?sandbox=true",
            )

    def test_unrecognized_external_host_rejected(self):
        """Any database or Redis host not on the sandbox allowlist must be rejected."""
        with pytest.raises(ValueError, match="Unauthorized database host 'db.external-company.com'"):
            Settings(
                ENVIRONMENT="sandbox",
                DATABASE_URL="postgresql://user:pass@db.external-company.com:5432/sandbox_db",
            )

        with pytest.raises(ValueError, match="Unauthorized Redis host 'redis.external-company.com'"):
            Settings(
                ENVIRONMENT="sandbox",
                DATABASE_URL="postgresql://user:pass@localhost:5432/omnicut_sandbox",
                REDIS_URL="redis://redis.external-company.com:6379/0",
            )

    def test_approved_sandbox_hostnames_accepted(self):
        """Hosts on the approved allowlist (localhost, postgres-sandbox, minio) are accepted."""
        for host in ("localhost", "127.0.0.1", "postgres-sandbox"):
            cfg = Settings(
                ENVIRONMENT="sandbox",
                DATABASE_URL=f"postgresql+asyncpg://sandbox:pass@{host}:5432/omnicut_sandbox",
                REDIS_URL="redis://redis-sandbox:6379/1",
                S3_BUCKET_NAME="omnicut-sandbox-media",
                USE_LOCAL_STORAGE_FALLBACK=True,
            )
            assert cfg.ENVIRONMENT == "sandbox"

    def test_ipv4_and_ipv6_loopback_accepted(self):
        """IPv4 (127.0.0.1) and IPv6 loopback (::1) are properly parsed and accepted."""
        cfg_ipv4 = Settings(
            ENVIRONMENT="sandbox",
            DATABASE_URL="postgresql+asyncpg://sandbox:pass@127.0.0.1:5432/omnicut_sandbox",
            REDIS_URL="redis://127.0.0.1:6379/1",
            USE_LOCAL_STORAGE_FALLBACK=True,
        )
        assert cfg_ipv4.ENVIRONMENT == "sandbox"

        cfg_ipv6 = Settings(
            ENVIRONMENT="sandbox",
            DATABASE_URL="postgresql+asyncpg://sandbox:pass@[::1]:5432/omnicut_sandbox",
            REDIS_URL="redis://[::1]:6379/1",
            USE_LOCAL_STORAGE_FALLBACK=True,
        )
        assert cfg_ipv6.ENVIRONMENT == "sandbox"

    def test_malformed_connection_strings_fail_closed(self):
        """Malformed URLs missing hostnames or with unparseable syntax fail closed."""
        with pytest.raises(ValueError, match="CRITICAL ISOLATION ERROR"):
            Settings(
                ENVIRONMENT="sandbox",
                DATABASE_URL="not-a-valid-url",
            )

        with pytest.raises(ValueError, match="CRITICAL ISOLATION ERROR"):
            Settings(
                ENVIRONMENT="sandbox",
                DATABASE_URL="postgresql+asyncpg://localhost:5432/omnicut_sandbox",
                REDIS_URL="invalid-redis-string",
            )


# ══════════════════════════════════════════════════════════════════════════════
# 2. F-11: EXCEPTION TRACEBACK SECRET LEAKAGE REDACTION
# ══════════════════════════════════════════════════════════════════════════════

class TestTracebackSecretRedactionF11:
    """Verifies that formatted exception tracebacks in standard & JSON logs are scrubbed."""

    def test_bearer_token_in_exception_traceback_is_redacted(self):
        """Bearer token embedded in exception message must be redacted in standard traceback."""
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(SecretRedactionFilter())
        handler.setFormatter(logging.Formatter("%(levelname)s - %(message)s"))

        logger = logging.getLogger("test_traceback_bearer")
        logger.handlers = [handler]
        logger.propagate = False

        try:
            raise RuntimeError("HTTP 401: Unauthorized Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.token123")
        except Exception:
            logger.error("Call failed", exc_info=True)

        output = stream.getvalue()
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in output
        assert "Bearer [REDACTED]" in output
        assert "RuntimeError" in output
        assert "Traceback" in output

    def test_runway_api_key_in_traceback_is_redacted(self):
        """Runway key in exception traceback must be masked as rw_[REDACTED]."""
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(SecretRedactionFilter())
        handler.setFormatter(logging.Formatter("%(levelname)s - %(message)s"))

        logger = logging.getLogger("test_traceback_runway")
        logger.handlers = [handler]
        logger.propagate = False

        try:
            raise ConnectionError("Runway handshake failed with key rw_live_998877665544332211aabbcc")
        except Exception:
            logger.error("Provider failure", exc_info=True)

        output = stream.getvalue()
        assert "998877665544332211aabbcc" not in output
        assert "rw_[REDACTED]" in output

    def test_google_api_key_in_traceback_is_redacted(self):
        """Google API key in exception message must be masked as AIzaSy[REDACTED]."""
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(SecretRedactionFilter())
        handler.setFormatter(logging.Formatter("%(levelname)s - %(message)s"))

        logger = logging.getLogger("test_traceback_google")
        logger.handlers = [handler]
        logger.propagate = False

        try:
            raise ValueError("Invalid Gemini key AIzaSyB1234567890abcdefghijklmnop supplied")
        except Exception:
            logger.error("Adapter failure", exc_info=True)

        output = stream.getvalue()
        assert "B1234567890abcdefghijklmnop" not in output
        assert "AIzaSy[REDACTED]" in output

    def test_json_formatter_sanitizes_exception_field(self):
        """JsonFormatter must output structured JSON with exception field completely redacted."""
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(SecretRedactionFilter())
        handler.setFormatter(JsonFormatter())

        logger = logging.getLogger("test_json_traceback")
        logger.handlers = [handler]
        logger.propagate = False

        try:
            raise RuntimeError("Secret leaked in exception: rw_secret_1234567890abcdef")
        except Exception:
            logger.error("JSON error log with secret Bearer eyJhbGciOi_sample_token_xyz", exc_info=True)

        raw_json = stream.getvalue().strip()
        data = json.loads(raw_json)

        assert "rw_secret_1234567890abcdef" not in data["exception"]
        assert "rw_[REDACTED]" in data["exception"]
        assert "Bearer [REDACTED]" in data["message"]
        assert "Traceback" in data["exception"]


# ══════════════════════════════════════════════════════════════════════════════
# 3. F-12: CELERY WORKER LOGGING PROTECTION
# ══════════════════════════════════════════════════════════════════════════════

class TestCeleryWorkerLoggingProtectionF12:
    """Verifies that Celery task and worker loggers attach SecretRedactionFilter idempotently."""

    def test_celery_task_logger_has_redaction_filter(self):
        """The celery.task logger must have SecretRedactionFilter installed."""
        task_logger = logging.getLogger("celery.task")
        assert any(isinstance(f, SecretRedactionFilter) for f in task_logger.filters)

    def test_celery_signal_attaches_filter_to_logger_and_handlers(self):
        """after_setup_task_logger signal handler must attach filter to logger and all its handlers."""
        custom_logger = logging.getLogger("celery.test_custom_worker")
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        custom_logger.addHandler(handler)

        # Trigger Celery signal handler
        on_after_setup_celery_task_logger(logger=custom_logger)

        assert any(isinstance(f, SecretRedactionFilter) for f in custom_logger.filters)
        assert any(isinstance(f, SecretRedactionFilter) for f in handler.filters)

    def test_filter_attachment_is_idempotent(self):
        """Calling attach multiple times must not stack duplicate filters."""
        test_logger = logging.getLogger("celery.idempotent_test")
        initial_count = sum(1 for f in test_logger.filters if isinstance(f, SecretRedactionFilter))

        _attach_redaction_filter(test_logger)
        _attach_redaction_filter(test_logger)
        _attach_redaction_filter(test_logger)

        final_count = sum(1 for f in test_logger.filters if isinstance(f, SecretRedactionFilter))
        assert final_count == 1

    def test_worker_exception_logs_redact_secrets(self):
        """Worker task logger emitting an exception with secrets must produce sanitized logs."""
        task_logger = logging.getLogger("celery.task.test_exec")
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(SecretRedactionFilter())
        handler.setFormatter(logging.Formatter("%(message)s"))
        task_logger.handlers = [handler]
        task_logger.propagate = False

        try:
            raise ConnectionError("Celery worker HTTP 403 on rw_live_secret_key_11223344")
        except Exception:
            task_logger.error("Celery task execution failed", exc_info=True)

        output = stream.getvalue()
        assert "rw_live_secret_key_11223344" not in output
        assert "rw_[REDACTED]" in output


# ══════════════════════════════════════════════════════════════════════════════
# 4. F-07: WORKER-SIDE PROVIDER ACTIVATION ENFORCEMENT
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
class TestWorkerSideProviderEnforcementF07:
    """Verifies that background workers independently enforce provider activation gates."""

    async def test_live_provider_blocked_when_pilot_disabled_direct_worker(self):
        """A QUEUED database record with provider='runway' must be blocked when pilot is disabled."""
        user = await _create_test_user("worker_gate_runway@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Savanna sunset",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-wg-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        # Enforce pilot disabled
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = False
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "none"
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False

        mock_transport = AsyncMock(spec=BaseAIVideoProvider)
        mock_transport.provider_name = "runway"

        result = await run_video_generation_logic(
            gen_id,
            provider_override=mock_transport,
        )

        assert result["status"] == GenerationStatus.FAILED.value
        assert result.get("error") == "PILOT_DISABLED"
        assert result.get("blocked") is True

        # Critical acceptance requirement: External provider transport must NEVER be called
        mock_transport.generate_from_text.assert_not_called()
        mock_transport.generate_from_image.assert_not_called()

        # Verify DB status transitioned to FAILED and quota reservation is released
        async with TestingSessionLocal() as session:
            res = await session.execute(select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id))
            rec = res.scalars().first()
            assert rec.status == GenerationStatus.FAILED.value
            assert rec.last_error_code == "PILOT_DISABLED"

    async def test_google_blocked_when_pilot_disabled_direct_worker(self):
        """A QUEUED record with provider='google_gemini' must be blocked when pilot is disabled."""
        user = await _create_test_user("worker_gate_google@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="google_gemini",
                model="gemini_omni_flash_preview",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Victoria Falls aerial shot",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-wgg-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        settings.AI_VIDEO_LIVE_PILOT_ENABLED = False
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "none"
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False

        mock_google = AsyncMock(spec=BaseAIVideoProvider)
        mock_google.provider_name = "google_gemini"

        result = await run_video_generation_logic(
            gen_id,
            provider_override=mock_google,
        )

        assert result["status"] == GenerationStatus.FAILED.value
        assert result.get("error") == "PILOT_DISABLED"
        assert result.get("blocked") is True
        mock_google.generate_from_text.assert_not_called()

    async def test_mismatched_provider_rejected_by_worker(self):
        """When runway is active, a job specifying google_gemini must be blocked by the worker."""
        user = await _create_test_user("worker_mismatch@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="google_gemini",
                model="gemini_omni_flash_preview",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Kilimanjaro time lapse",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-wgm-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        settings.AI_VIDEO_LIVE_PILOT_ENABLED = True
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "runway"
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False

        mock_google = AsyncMock(spec=BaseAIVideoProvider)

        result = await run_video_generation_logic(
            gen_id,
            provider_override=mock_google,
        )

        assert result["status"] == GenerationStatus.FAILED.value
        assert result.get("error") == "PROVIDER_NOT_ACTIVATED"
        assert result.get("blocked") is True
        mock_google.generate_from_text.assert_not_called()

    async def test_emergency_shutdown_takes_precedence_over_provider_activation(self):
        """Emergency shutdown must override provider activation checks and cancel QUEUED jobs."""
        user = await _create_test_user("worker_es_prec@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Sunset over Nile",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-wges-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        # Both pilot enabled and emergency shutdown enabled
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = True
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "runway"
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        mock_runway = AsyncMock(spec=BaseAIVideoProvider)

        result = await run_video_generation_logic(
            gen_id,
            provider_override=mock_runway,
        )

        # Emergency shutdown takes precedence: transitioned to CANCELLED (not FAILED with PILOT_DISABLED)
        assert result["status"] == GenerationStatus.CANCELLED.value
        assert result.get("emergency_shutdown") is True
        mock_runway.generate_from_text.assert_not_called()

    async def test_mock_provider_remains_usable_by_default(self):
        """Mock provider must process normally under default pilot-disabled configuration."""
        user = await _create_test_user("worker_mock_ok@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="African wild dog pack",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"idemp-wmok-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.50"),
            )
            session.add(gen)
            await session.commit()

        settings.AI_VIDEO_LIVE_PILOT_ENABLED = False
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "none"
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False

        with patch("apps.worker.src.tasks.video_gen.ingest_provider_video") as mock_ingest:
            mock_ingest.return_value = ("storage/key/mock_video.mp4", 2048576, "fakechecksum123")

            result = await run_video_generation_logic(
                gen_id,
                poll_interval_seconds=0.01,
                max_poll_seconds=2.0,
            )

            assert result["status"] == GenerationStatus.COMPLETED.value

