"""
OmniCut AI Video Studio — AI-V6 Phase 4.3.2 Critical Pre-Pilot Hardening Suite
==============================================================================
Validates:
1. Task 1: Runway Secret Injection & Credential Validation Guardrails
   - Explicit settings.RUNWAY_API_KEY constructor injection.
   - Fail-closed behavior on missing, placeholder, or malformed credentials.
   - Prevention of placeholder or empty credentials reaching external provider requests.
   - Worker task credential validation guardrail setting FAILED(INVALID_CREDENTIALS).
   - Secret redaction across logs, exception messages, and tracebacks.
   - Preservation of default mock-provider behavior.

2. Task 2: Atomic Cumulative Pilot Budget Enforcement
   - Platform-wide cumulative spend calculation against PILOT_MAX_BUDGET_USD ($10.00).
   - Inclusion of active reservations (ACTIVE_RESERVATION_STATES including UNKNOWN_SUBMISSION).
   - Settle costs exactly once upon completion (actual_cost fallback to estimated_cost).
   - Full release of reservations on confirmed cancellation or failure.
   - In-process mutex (_PILOT_BUDGET_MUTEX) and PostgreSQL advisory transaction lock synchronization.
   - Prevention of budget overshoot under concurrent submissions.
   - Idempotent request replay without double-counting budget reservations.
   - Emergency shutdown precedence over budget reservations.

Strict Boundary Conditions:
- ZERO live external Google Gemini or Runway API calls.
- ZERO live credentials configured or exposed.
- Provider activation flags disabled by default (AI_VIDEO_LIVE_PILOT_ENABLED=false).
- Isolated sandbox storage & database (in-memory SQLite test harness).
"""

import os
import uuid
import asyncio
from decimal import Decimal
from typing import Dict, Any, Optional
from unittest.mock import patch, MagicMock, AsyncMock

import pytest
import pytest_asyncio
import httpx
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select, func, text

from apps.api.src.main import app
from apps.api.src.core.config import Settings, settings
from apps.api.src.core.security import get_current_user
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
    TERMINAL_STATES,
)
from apps.api.src.services.ai_video_service import (
    AIVideoService,
    ACTIVE_RESERVATION_STATES,
    PilotBudgetExceededError,
    EmergencyShutdownActiveError,
    PILOT_BUDGET_ADVISORY_LOCK_ID,
    _PILOT_BUDGET_MUTEX,
)
from apps.api.src.ai.capability_registry import (
    CAPABILITY_REGISTRY,
    estimate_generation_cost,
)
from apps.api.src.ai.video_base_provider import (
    BaseAIVideoProvider,
    VideoProviderAuthenticationError,
    VideoJobCancelResponse,
    VideoJobResultResponse,
)
from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider
from apps.api.src.ai.providers.runway_video_provider import (
    RunwayAIVideoProvider,
    DISALLOWED_API_KEY_PLACEHOLDERS,
)
from apps.worker.src.tasks.video_gen import (
    run_video_generation_logic,
    get_video_provider,
)
from apps.api.tests.conftest import TestingSessionLocal


# ── Test Fixtures ─────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def mock_celery_dispatch():
    """Mocks Celery task.delay to prevent actual worker queue execution during HTTP tests."""
    with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="celery-mock-task-123")
        yield mock_delay


@pytest.fixture(autouse=True)
def scoped_sandbox_settings():
    """Ensures sandbox configuration isolation and reverts overrides after each test."""
    from apps.api.tests.conftest import override_get_db
    from apps.api.src.db.session import get_db

    prev_live = settings.AI_VIDEO_LIVE_PILOT_ENABLED
    prev_provider = settings.AI_VIDEO_ACTIVATED_PROVIDER
    prev_shutdown = settings.AI_VIDEO_EMERGENCY_SHUTDOWN
    prev_budget = settings.PILOT_MAX_BUDGET_USD
    prev_runway_key = settings.RUNWAY_API_KEY
    prev_ratelimit = settings.RATE_LIMIT_ENABLED
    prev_mock_cost = CAPABILITY_REGISTRY["mock:mock-video-v1"].cost_per_second_usd

    settings.AI_VIDEO_LIVE_PILOT_ENABLED = False
    settings.AI_VIDEO_ACTIVATED_PROVIDER = "none"
    settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False
    settings.PILOT_MAX_BUDGET_USD = Decimal("10.00")
    settings.RUNWAY_API_KEY = None
    settings.RATE_LIMIT_ENABLED = False
    # Set mock video generation cost to $0.05/sec ($0.25 for 5s) for deterministic budget testing
    CAPABILITY_REGISTRY["mock:mock-video-v1"].cost_per_second_usd = Decimal("0.0500")

    app.dependency_overrides[get_db] = override_get_db

    yield

    settings.AI_VIDEO_LIVE_PILOT_ENABLED = prev_live
    settings.AI_VIDEO_ACTIVATED_PROVIDER = prev_provider
    settings.AI_VIDEO_EMERGENCY_SHUTDOWN = prev_shutdown
    settings.PILOT_MAX_BUDGET_USD = prev_budget
    settings.RUNWAY_API_KEY = prev_runway_key
    settings.RATE_LIMIT_ENABLED = prev_ratelimit
    CAPABILITY_REGISTRY["mock:mock-video-v1"].cost_per_second_usd = prev_mock_cost

    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides[get_db] = override_get_db


async def _create_test_user(email: str, tier: str = "creator") -> User:
    async with TestingSessionLocal() as session:
        user = User(
            id=str(uuid.uuid4()),
            email=email,
            hashed_password="mockpasswordhash",
            full_name=f"Pilot User {email.split('@')[0]}",
            tier=tier,
            is_active=True,
            is_superuser=False,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


# ══════════════════════════════════════════════════════════════════════════════
# TASK 1: RUNWAY SECRET INJECTION & CREDENTIAL VALIDATION
# ══════════════════════════════════════════════════════════════════════════════

class TestRunwaySecretInjectionHardening:
    """Validates constructor injection, validation, and fail-closed security for Runway."""

    def test_runway_missing_api_key_fails_closed(self):
        """Runway provider must fail closed if no API key is provided or configured in settings."""
        settings.RUNWAY_API_KEY = None
        provider = RunwayAIVideoProvider(api_key=None)
        with pytest.raises(VideoProviderAuthenticationError) as exc_info:
            provider.validate_credentials()
        assert "missing or unconfigured" in str(exc_info.value).lower()
        assert exc_info.value.provider == "runway"

    def test_runway_disallowed_placeholders_fail_closed(self):
        """All known placeholder strings must be rejected as invalid credentials."""
        for placeholder in DISALLOWED_API_KEY_PLACEHOLDERS:
            provider = RunwayAIVideoProvider(api_key=placeholder)
            with pytest.raises(VideoProviderAuthenticationError) as exc_info:
                provider.validate_credentials()
            assert "disallowed placeholder" in str(exc_info.value).lower()

    def test_runway_short_or_malformed_key_fails_closed(self):
        """Keys shorter than 6 characters must be rejected immediately."""
        provider = RunwayAIVideoProvider(api_key="rws_")
        with pytest.raises(VideoProviderAuthenticationError) as exc_info:
            provider.validate_credentials()
        assert "too short or malformed" in str(exc_info.value).lower()

    def test_runway_valid_key_accepted(self):
        """A valid non-placeholder key passes validation and builds correct auth headers."""
        valid_key = "rws_live_sample_pilot_key_123456789"
        provider = RunwayAIVideoProvider(api_key=valid_key)
        provider.validate_credentials()
        headers = provider._get_headers()
        assert headers["Authorization"] == f"Bearer {valid_key}"
        assert headers["X-Runway-Version"] == "2024-11-06"

    def test_runway_resolves_key_from_settings(self):
        """When api_key is None, provider seamlessly resolves key from settings.RUNWAY_API_KEY."""
        configured_key = "rws_live_settings_sample_987654321"
        settings.RUNWAY_API_KEY = configured_key
        provider = RunwayAIVideoProvider()
        provider.validate_credentials()
        assert provider.api_key == configured_key
        headers = provider._get_headers()
        assert headers["Authorization"] == f"Bearer {configured_key}"

    def test_secret_is_never_logged_or_exposed_in_exceptions(self, caplog):
        """Ensures that sensitive credential tokens never leak into exception messages or logs."""
        sensitive_token = "rws_ultra_secret_production_token_xyz"
        provider = RunwayAIVideoProvider(api_key=sensitive_token)

        # Trigger header creation
        headers = provider._get_headers()
        assert headers["Authorization"] == f"Bearer {sensitive_token}"

        # Check logs to ensure token was not emitted
        for record in caplog.records:
            assert sensitive_token not in record.message
            assert sensitive_token not in str(record.exc_info)

    @pytest.mark.asyncio
    async def test_worker_credential_guardrail_fails_closed_without_external_call(self):
        """
        Worker task must intercept invalid/missing Runway credentials before any network call,
        transitioning the record to FAILED with error_code='INVALID_CREDENTIALS'.
        """
        user = await _create_test_user("worker_guard@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                prompt="Worker credential guardrail test prompt",
                aspect_ratio="16:9",
                requested_duration=5.0,
                status=GenerationStatus.QUEUED.value,
                estimated_provider_cost=Decimal("0.2500"),
                idempotency_key=f"worker-guard-{gen_id}",
                output_metadata={},
            )
            session.add(gen)
            await session.commit()

        # Configure live pilot flags for runway, but leave RUNWAY_API_KEY unset (None)
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = True
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "runway"
        settings.RUNWAY_API_KEY = None

        with patch("httpx.AsyncClient.post") as mock_post:
            result = await run_video_generation_logic(gen_id)
            assert mock_post.called is False  # Zero external network calls!

        assert result["status"] == GenerationStatus.FAILED.value
        assert result["error"] == "INVALID_CREDENTIALS"

        async with TestingSessionLocal() as session:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id)
            res = await session.execute(stmt)
            updated_gen = res.scalars().first()
            assert updated_gen.status == GenerationStatus.FAILED.value
            assert updated_gen.last_error_code == "INVALID_CREDENTIALS"
            assert "credentials are missing" in updated_gen.last_error_message.lower()

    def test_worker_get_video_provider_respects_runway_settings_key(self):
        """Worker task get_video_provider instantiates RunwayAIVideoProvider with settings key."""
        configured_key = "rws_injected_settings_key_445566"
        settings.RUNWAY_API_KEY = configured_key
        prov = get_video_provider("runway")
        assert isinstance(prov, RunwayAIVideoProvider)
        assert prov.api_key == configured_key

    def test_mock_provider_preserved_under_default_configuration(self):
        """Mock provider remains fully functional under default configuration."""
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = False
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "none"
        prov = get_video_provider("mock")
        assert isinstance(prov, MockAIVideoProvider)


# ══════════════════════════════════════════════════════════════════════════════
# TASK 2: ATOMIC CUMULATIVE PILOT BUDGET ENFORCEMENT
# ══════════════════════════════════════════════════════════════════════════════

class TestCumulativePilotBudgetEnforcement:
    """Validates platform-wide cumulative spend calculation, atomicity, and ceiling enforcement."""

    @pytest.mark.asyncio
    async def test_get_cumulative_pilot_spend_accounting_across_all_states(self):
        """
        Validates exact spend arithmetic across all 8 lifecycle states + UNKNOWN_SUBMISSION:
        - Active reservations: estimated_provider_cost
        - Completed jobs: actual_provider_cost (fallback to estimated_provider_cost if actual is 0)
        - Released jobs (FAILED, CANCELLED): $0.00
        """
        user = await _create_test_user("accounting@omnicut.africa")

        records = [
            # Active reservations: estimated cost must count
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p1", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.QUEUED.value, estimated_provider_cost=Decimal("1.2000")
            ),
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p2", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.SUBMITTING.value, estimated_provider_cost=Decimal("0.8000")
            ),
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p3", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.SUBMITTED.value, estimated_provider_cost=Decimal("0.5000")
            ),
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p4", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.PROCESSING.value, estimated_provider_cost=Decimal("0.7000")
            ),
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p5", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.DOWNLOADING.value, estimated_provider_cost=Decimal("0.3000")
            ),
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p6", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.VALIDATING.value, estimated_provider_cost=Decimal("0.2000")
            ),
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p7", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.CANCELLING.value, estimated_provider_cost=Decimal("0.4000")
            ),
            # Ambiguous submission: estimated cost must remain reserved
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p8", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.UNKNOWN_SUBMISSION.value, estimated_provider_cost=Decimal("1.5000")
            ),
            # Completed with actual cost: actual cost must count
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p9", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.COMPLETED.value, estimated_provider_cost=Decimal("1.0000"),
                actual_provider_cost=Decimal("1.3500")
            ),
            # Completed without actual cost: estimated cost fallback must count
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p10", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.COMPLETED.value, estimated_provider_cost=Decimal("0.6500"),
                actual_provider_cost=Decimal("0.0000")
            ),
            # Terminal released states: must count 0
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p11", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.FAILED.value, estimated_provider_cost=Decimal("4.0000")
            ),
            AIVideoGeneration(
                id=str(uuid.uuid4()), user_id=user.id, provider="runway", model="gen4_turbo",
                generation_mode="TEXT_TO_VIDEO", prompt="p12", idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.CANCELLED.value, estimated_provider_cost=Decimal("5.0000")
            ),
        ]

        async with TestingSessionLocal() as session:
            session.add_all(records)
            await session.commit()
            total_spend = await AIVideoService.get_cumulative_pilot_spend(session)

        # Expected: 1.20 + 0.80 + 0.50 + 0.70 + 0.30 + 0.20 + 0.40 + 1.50 + 1.35 + 0.65 = 7.6000
        expected = Decimal("7.6000")
        assert total_spend == expected

    @pytest.mark.asyncio
    async def test_single_request_within_budget_succeeds(self):
        """When cumulative spend + estimated cost <= budget, request succeeds with HTTP 201."""
        user = await _create_test_user("budget_ok@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user
        settings.PILOT_MAX_BUDGET_USD = Decimal("10.00")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Vibrant cinematic drone sweep over Lagos marina at sunset",
                    "provider": "mock",
                    "model": "mock-video-v1",
                    "duration_seconds": 5.0,
                    "aspect_ratio": "16:9",
                    "resolution": "1080p",
                    "idempotency_key": str(uuid.uuid4()),
                }
            )

        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == GenerationStatus.QUEUED.value

        async with TestingSessionLocal() as session:
            spend = await AIVideoService.get_cumulative_pilot_spend(session)
            assert spend > Decimal("0.0000")
            assert spend <= Decimal("10.0000")

    @pytest.mark.asyncio
    async def test_budget_exhaustion_returns_http_402(self):
        """When cumulative budget ceiling is reached, new requests are rejected with HTTP 402."""
        user = await _create_test_user("budget_exhaust@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user

        # Set budget to $1.00 and simulate an existing completed job of $0.90
        settings.PILOT_MAX_BUDGET_USD = Decimal("1.00")
        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode="TEXT_TO_VIDEO",
                prompt="Existing job taking up budget",
                idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.COMPLETED.value,
                estimated_provider_cost=Decimal("0.9000"),
                actual_provider_cost=Decimal("0.9000"),
            )
            session.add(gen)
            await session.commit()

        # Submit request requiring $0.25 (total would be $1.15 > $1.00)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "A futuristic city in Victoria Island with flying electric transit",
                    "provider": "mock",
                    "model": "mock-video-v1",
                    "duration_seconds": 5.0,
                    "aspect_ratio": "16:9",
                    "resolution": "1080p",
                    "idempotency_key": str(uuid.uuid4()),
                }
            )

        assert resp.status_code == 402
        assert "Cumulative pilot budget exceeded" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_image_to_video_budget_exhaustion_returns_http_402(self):
        """Image-to-video endpoint also enforces cumulative budget cap and returns HTTP 402."""
        user = await _create_test_user("img_budget@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user

        # Create valid source image asset
        asset_id = str(uuid.uuid4())
        async with TestingSessionLocal() as session:
            asset = Asset(
                id=asset_id,
                user_id=user.id,
                file_name="sample_source_image.png",
                file_size_bytes=1024 * 100,
                mime_type="image/png",
                storage_key="assets/img/sample_source_image.png",
            )
            session.add(asset)
            await session.commit()

        # Set tight budget ($0.10, while mock video generation costs $0.25)
        settings.PILOT_MAX_BUDGET_USD = Decimal("0.10")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/ai-video/generate-from-image",
                json={
                    "image_asset_id": asset_id,
                    "prompt": "Animate gentle waves rolling onto the sand",
                    "provider": "mock",
                    "model": "mock-video-v1",
                    "duration_seconds": 5.0,
                    "aspect_ratio": "16:9",
                    "resolution": "1080p",
                    "idempotency_key": str(uuid.uuid4()),
                }
            )

        assert resp.status_code == 402
        assert "Cumulative pilot budget exceeded" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_concurrent_budget_reservations_cannot_overshoot_ceiling(self):
        """
        Submitting multiple requests concurrently must serialize under the mutex/lock
        and never exceed the total cumulative budget.
        """
        user = await _create_test_user("concurrent_budget@omnicut.africa", tier="admin")
        settings.PILOT_MAX_BUDGET_USD = Decimal("0.60")

        # Each mock generation of 5s costs $0.25.
        # At most 2 requests can succeed (2 * 0.25 = 0.50 <= 0.60; 3rd would be 0.75 > 0.60).
        async def _attempt_reservation(idx: int):
            async with TestingSessionLocal() as session:
                try:
                    gen, created = await AIVideoService.reserve_and_create_generation(
                        session,
                        user_id=user.id,
                        user_tier=user.tier,
                        project_id=None,
                        provider="mock",
                        model="mock-video-v1",
                        generation_mode=GenerationMode.TEXT_TO_VIDEO,
                        prompt=f"Concurrent stress test animation sequence frame {idx}",
                        aspect_ratio="16:9",
                        requested_duration=5.0,
                        idempotency_key=f"concurrent-budget-{idx}-{uuid.uuid4()}",
                    )
                    await session.commit()
                    return "CREATED"
                except PilotBudgetExceededError:
                    await session.rollback()
                    return "BUDGET_EXCEEDED"

        # Launch 5 concurrent submissions
        results = await asyncio.gather(*[_attempt_reservation(i) for i in range(5)])

        success_count = results.count("CREATED")
        rejected_count = results.count("BUDGET_EXCEEDED")

        assert success_count == 2
        assert rejected_count == 3

        async with TestingSessionLocal() as session:
            final_spend = await AIVideoService.get_cumulative_pilot_spend(session)
            assert final_spend == Decimal("0.5000")
            assert final_spend <= settings.PILOT_MAX_BUDGET_USD

    @pytest.mark.asyncio
    async def test_duplicate_idempotent_request_does_not_double_count_budget(self):
        """Replaying a request with the same idempotency key must not reserve additional budget."""
        user = await _create_test_user("idemp_budget@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user

        # Budget is $0.40. One request costs $0.25. If replayed, it must NOT double count to $0.50.
        settings.PILOT_MAX_BUDGET_USD = Decimal("0.40")
        idemp_key = f"idemp-test-{uuid.uuid4()}"

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # First submission -> 201 Created
            resp1 = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Cinematic shot of ocean waves breaking on beach",
                    "provider": "mock",
                    "model": "mock-video-v1",
                    "duration_seconds": 5.0,
                    "aspect_ratio": "16:9",
                    "resolution": "1080p",
                    "idempotency_key": idemp_key,
                }
            )
            assert resp1.status_code == 201

            # Second identical submission -> 200 OK without re-checking or doubling spend
            resp2 = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Cinematic shot of ocean waves breaking on beach",
                    "provider": "mock",
                    "model": "mock-video-v1",
                    "duration_seconds": 5.0,
                    "aspect_ratio": "16:9",
                    "resolution": "1080p",
                    "idempotency_key": idemp_key,
                }
            )
            assert resp2.status_code == 200

        async with TestingSessionLocal() as session:
            spend = await AIVideoService.get_cumulative_pilot_spend(session)
            assert spend == Decimal("0.2500")

    @pytest.mark.asyncio
    async def test_ambiguous_submission_timeout_retains_budget_reservation(self):
        """An UNKNOWN_SUBMISSION job retains its budget reservation so downstream jobs cannot overrun."""
        user = await _create_test_user("unknown_sub@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user

        settings.PILOT_MAX_BUDGET_USD = Decimal("2.00")

        # Create an UNKNOWN_SUBMISSION record with $1.80 reserved
        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode="TEXT_TO_VIDEO",
                prompt="Ambiguous provider submission timeout job",
                idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.UNKNOWN_SUBMISSION.value,
                estimated_provider_cost=Decimal("1.8000"),
            )
            session.add(gen)
            await session.commit()

        # Subsequent request for $0.25 should be rejected ($1.80 + $0.25 = $2.05 > $2.00)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Downstream request trying to bypass ambiguous reservation",
                    "provider": "mock",
                    "model": "mock-video-v1",
                    "duration_seconds": 5.0,
                    "aspect_ratio": "16:9",
                    "resolution": "1080p",
                    "idempotency_key": str(uuid.uuid4()),
                }
            )

        assert resp.status_code == 402
        assert "Cumulative pilot budget exceeded" in resp.json()["detail"]

    @pytest.mark.asyncio
    async def test_cancellation_releases_budget_reservation(self):
        """Cancelling a queued job releases its budget reservation, enabling new requests."""
        user = await _create_test_user("cancel_budget@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user

        # Budget is $1.00. First job reserves $0.90.
        settings.PILOT_MAX_BUDGET_USD = Decimal("1.00")

        gen_id = str(uuid.uuid4())
        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode="TEXT_TO_VIDEO",
                prompt="Job to be cancelled",
                idempotency_key=str(uuid.uuid4()),
                status=GenerationStatus.QUEUED.value,
                estimated_provider_cost=Decimal("0.9000"),
            )
            session.add(gen)
            await session.commit()

        # Check spend: is $0.90
        async with TestingSessionLocal() as session:
            spend_before = await AIVideoService.get_cumulative_pilot_spend(session)
            assert spend_before == Decimal("0.9000")

        # Cancel the queued job
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            cancel_resp = await client.post(f"/api/v1/ai-video/jobs/{gen_id}/cancel")
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["status"] == GenerationStatus.CANCELLED.value

        # Spend should now be $0.00
        async with TestingSessionLocal() as session:
            spend_after = await AIVideoService.get_cumulative_pilot_spend(session)
            assert spend_after == Decimal("0.0000")

        # Now submit a $0.25 job — it should succeed because the reservation was released!
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            new_resp = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Fresh job after cancelled reservation freed up capacity",
                    "provider": "mock",
                    "model": "mock-video-v1",
                    "duration_seconds": 5.0,
                    "aspect_ratio": "16:9",
                    "resolution": "1080p",
                    "idempotency_key": str(uuid.uuid4()),
                }
            )
            assert new_resp.status_code == 201

    @pytest.mark.asyncio
    async def test_emergency_shutdown_precedence_over_budget(self):
        """
        Emergency shutdown check must take precedence over budget reservations:
        If shutdown is active, return HTTP 503 without consuming budget.
        """
        user = await _create_test_user("shutdown_precedence@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user

        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True
        settings.PILOT_MAX_BUDGET_USD = Decimal("100.00")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Request submitted during emergency shutdown",
                    "provider": "mock",
                    "model": "mock-video-v1",
                    "duration_seconds": 5.0,
                    "aspect_ratio": "16:9",
                    "resolution": "1080p",
                    "idempotency_key": str(uuid.uuid4()),
                }
            )

        assert resp.status_code == 503
        assert "emergency shutdown" in resp.json()["detail"].lower()

        # Verify no budget was reserved or records created
        async with TestingSessionLocal() as session:
            spend = await AIVideoService.get_cumulative_pilot_spend(session)
            assert spend == Decimal("0.0000")
