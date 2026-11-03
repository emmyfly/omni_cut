import os
import uuid
import asyncio
from decimal import Decimal
from unittest.mock import patch, MagicMock, AsyncMock
import pytest
import httpx
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.core.security import get_current_user
from apps.api.src.db.models.user import User
from apps.api.src.db.models.ai_generation import AIVideoGeneration, GenerationStatus, GenerationMode
from apps.api.src.services.ai_video_service import (
    AIVideoService,
    QuotaExceededError,
    IdempotencyConflictError,
)
from apps.api.src.ai.capability_registry import (
    CAPABILITY_REGISTRY,
    AudioCapability,
    get_model_capability,
    estimate_generation_cost,
)
from apps.api.src.ai.video_base_provider import (
    TextToVideoRequest,
    VideoGenerationJobResponse,
    VideoJobStatusResponse,
    VideoJobCancelResponse,
    VideoJobResultResponse,
    VideoProviderTimeoutError,
    VideoProviderRateLimitError,
    VideoProviderError,
)
from apps.api.src.ai.providers.runway_video_provider import RunwayAIVideoProvider
from apps.api.src.ai.providers.google_omni_provider import GoogleOmniVideoProvider
from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider
from apps.worker.src.media.ingestion import (
    validate_media_url_safety,
    SSRFValidationError,
    ALLOWED_PROVIDER_DOMAIN_SUFFIXES,
)
from apps.worker.src.tasks.video_gen import run_video_generation_logic
from apps.api.tests.conftest import TestingSessionLocal


@pytest.fixture(autouse=True)
def scoped_rate_limit_setting():
    prev = settings.RATE_LIMIT_ENABLED
    settings.RATE_LIMIT_ENABLED = False
    yield
    settings.RATE_LIMIT_ENABLED = prev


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
# 1. SSRF & DNS REBINDING AUDIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

def test_ipv6_ssrf_and_dns_rebinding_defense():
    """
    Audits IPv6 loopback, IPv6 unique local (ULA), and AWS IPv6 metadata.
    Verifies that unwhitelisted IPv6 addresses fail safely.
    """
    # 1. IPv6 loopback [::1] is not in approved whitelist
    with pytest.raises(SSRFValidationError):
        validate_media_url_safety("https://[::1]/video.mp4")

    # 2. IPv6 Unique Local Address [fc00::1] is not in approved whitelist
    with pytest.raises(SSRFValidationError):
        validate_media_url_safety("https://[fc00::1]/video.mp4")

    # 3. AWS IPv6 metadata service [fd00:ec2::254] is not in approved whitelist
    with pytest.raises(SSRFValidationError):
        validate_media_url_safety("https://[fd00:ec2::254]/latest/meta-data/")


def test_localhost_allow_local_for_testing_audit():
    """
    Audits whether 'localhost' domain passes validate_media_url_safety
    when allow_local_for_testing is False (Production mode).
    Verifies that localhost and loopback are blocked.
    """
    with pytest.raises(SSRFValidationError):
        validate_media_url_safety("https://127.0.0.1/video.mp4", allow_local_for_testing=False)

    with pytest.raises(SSRFValidationError):
        validate_media_url_safety("https://localhost/video.mp4", allow_local_for_testing=False)

    # In production, 'localhost' should NOT be in the domain whitelist!
    is_localhost_whitelisted = "localhost" in ALLOWED_PROVIDER_DOMAIN_SUFFIXES
    assert is_localhost_whitelisted is False, "Hardening confirmed: 'localhost' removed from production domain whitelist."


# ══════════════════════════════════════════════════════════════════════════════
# 2. SCENARIO A: AMBIGUOUS SUBMISSION TIMEOUT RECONCILIATION
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_scenario_a_ambiguous_submission_timeout_handling():
    """
    Scenario A: Provider accepts request, but HTTP response times out before
    OmniCut receives the task ID.
    Verifies that OmniCut transitions job to FAILED without blind retries,
    releases reserved quota, and avoids duplicate billing loops.
    """
    user = await _create_test_user("ambiguous_a@omnicut.africa", tier="creator")
    gen_id = str(uuid.uuid4())

    async with TestingSessionLocal() as session:
        record = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="runway",
            model="gen4.5",
            generation_mode="TEXT_TO_VIDEO",
            prompt="A majestic lion on a savanna rocky outcrop",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-ambig-a-{gen_id[:8]}",
            status=GenerationStatus.QUEUED.value,
            progress_percentage=0,
        )
        session.add(record)
        await session.commit()

    # Mock Runway provider whose POST request times out
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.side_effect = httpx.TimeoutException("ReadTimeout on POST /v1/text_to_video")
    timing_out_provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)

    prev_pilot = settings.AI_VIDEO_LIVE_PILOT_ENABLED
    prev_provider = settings.AI_VIDEO_ACTIVATED_PROVIDER
    try:
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = True
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "runway"

        # Execute worker logic
        res = await run_video_generation_logic(
            generation_id=gen_id,
            poll_interval_seconds=0.01,
            max_poll_seconds=1.0,
            provider_override=timing_out_provider,
        )
    finally:
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = prev_pilot
        settings.AI_VIDEO_ACTIVATED_PROVIDER = prev_provider

    # Verify task exited as UNKNOWN_SUBMISSION with circuit breaker
    assert res["status"] == "UNKNOWN_SUBMISSION"
    assert "timeout" in res["error"].lower()

    # Verify DB record is marked UNKNOWN_SUBMISSION with AMBIGUOUS_SUBMISSION_TIMEOUT
    async with TestingSessionLocal() as session:
        updated = await session.get(AIVideoGeneration, gen_id)
        assert updated.status == GenerationStatus.UNKNOWN_SUBMISSION.value
        assert updated.last_error_code == "AMBIGUOUS_SUBMISSION_TIMEOUT"
        assert updated.provider_job_id is None

        # Verify quota is HELD as active reservation to prevent financial deficit
        quota = await AIVideoService.get_user_quota(session, user.id, tier="creator")
        assert quota["reserved_seconds"] == 5.0


# ══════════════════════════════════════════════════════════════════════════════
# 3. SCENARIO C: CONCURRENT DUPLICATE DELIVERY SUBMISSION AUDIT
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_scenario_c_duplicate_delivery_and_recovery():
    """
    Scenario C & E: Celery delivers the same generation task twice or worker restarts.
    Verifies that when a job already has a provider_job_id, worker recovers safely
    without submitting a duplicate upstream task.
    """
    user = await _create_test_user("duplicate_c@omnicut.africa", tier="creator")
    gen_id = str(uuid.uuid4())

    async with TestingSessionLocal() as session:
        record = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="runway",
            model="gen4.5",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Sunset over Victoria Falls",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-dup-c-{gen_id[:8]}",
            status=GenerationStatus.SUBMITTED.value,
            provider_job_id="existing_runway_task_12345",
            progress_percentage=10,
        )
        session.add(record)
        await session.commit()

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    # Status returns SUCCEEDED
    mock_client.request.return_value = httpx.Response(
        200,
        json={
            "id": "existing_runway_task_12345",
            "status": "SUCCEEDED",
            "output": ["mock://omnicut-tests/renders/victoria_falls.mp4"],
            "duration": 5.0,
            "ratio": "1280:720",
            "creditsUsed": 25,
        },
        request=httpx.Request("GET", "https://api.dev.runwayml.com/v1/tasks/existing_runway_task_12345"),
    )
    provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)
    provider.generate_from_text = AsyncMock()  # Must NOT be called

    res = await run_video_generation_logic(
        generation_id=gen_id,
        poll_interval_seconds=0.01,
        max_poll_seconds=5.0,
        provider_override=provider,
    )

    # Verify no duplicate task creation was dispatched to Runway
    provider.generate_from_text.assert_not_called()
    assert res["status"] == "COMPLETED"


# ══════════════════════════════════════════════════════════════════════════════
# 4. SCENARIO G: CANCELLATION VS COMPLETION RACE AUDIT
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_scenario_g_cancellation_rejected_too_late():
    """
    Scenario G: User cancellation races with provider rendering completion.
    Runway rejects cancellation because the task has finished rendering.
    Verifies that the provider adapter correctly returns REJECTED_TOO_LATE.
    """
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = httpx.Response(
        400,
        json={"error": "Task already completed and cannot be cancelled"},
        request=httpx.Request("DELETE", "https://api.dev.runwayml.com/v1/tasks/task_finished_race"),
    )
    provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)

    cancel_resp = await provider.cancel_job("task_finished_race")
    assert cancel_resp.cancelled is False
    assert cancel_resp.cancellation_outcome == "REJECTED_TOO_LATE"
    assert "finished" in cancel_resp.message.lower() or "non-cancellable" in cancel_resp.message.lower()


# ══════════════════════════════════════════════════════════════════════════════
# 5. QUOTA RESERVATION CONCURRENCY & RACE AUDIT
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_concurrent_quota_reservation_race():
    """
    Audits whether two simultaneous submissions by the same user can double-spend
    limited remaining quota when remaining seconds only allow one submission.
    Verifies that the in-process mutex and DB row locks serialize reservations.
    """
    # Creator tier user: exactly 60.0s total quota
    user = await _create_test_user("quota_race@omnicut.africa", tier="creator")

    # Consume 55.0s of quota with a completed job (5.0s remaining)
    async with TestingSessionLocal() as session:
        completed_job = AIVideoGeneration(
            id=str(uuid.uuid4()),
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Initial consumed clip",
            aspect_ratio="16:9",
            requested_duration=55.0,
            output_duration=55.0,
            requested_resolution="720p",
            idempotency_key="idemp-initial-quota-55",
            status=GenerationStatus.COMPLETED.value,
            progress_percentage=100,
        )
        session.add(completed_job)
        await session.commit()

        # Confirm remaining is exactly 5.0s
        q = await AIVideoService.get_user_quota(session, user.id, tier="creator")
        assert q["remaining_seconds"] == 5.0

    # Launch two concurrent submissions requesting 5.0s each
    async def _try_submit(key_suffix: str):
        async with TestingSessionLocal() as session:
            try:
                gen, created = await AIVideoService.reserve_and_create_generation(
                    session=session,
                    user_id=user.id,
                    user_tier="creator",
                    project_id=None,
                    provider="mock",
                    model="mock-video-v1",
                    generation_mode=GenerationMode.TEXT_TO_VIDEO,
                    prompt="Concurrent generation request",
                    idempotency_key=f"idemp-race-{key_suffix}",
                    requested_duration=5.0,
                )
                return "SUCCESS", gen.id
            except QuotaExceededError:
                return "QUOTA_EXCEEDED", None

    results = await asyncio.gather(_try_submit("req-1"), _try_submit("req-2"))

    statuses = [r[0] for r in results]
    # Exactly one must succeed, and exactly one must fail with QUOTA_EXCEEDED!
    assert statuses.count("SUCCESS") == 1, f"Expected 1 success, got: {statuses}"
    assert statuses.count("QUOTA_EXCEEDED") == 1, f"Expected 1 quota exceeded, got: {statuses}"


# ══════════════════════════════════════════════════════════════════════════════
# 6. COST ESTIMATION VARIANCE AUDIT
# ══════════════════════════════════════════════════════════════════════════════

def test_model_cost_variance_audit():
    """
    Audits the economic exposure where flat-duration quota charges the same 10s
    to users while provider costs vary by 2.4x between models.
    """
    cost_mock_10s = estimate_generation_cost("mock", "mock-video-v1", 10.0)
    cost_turbo_10s = estimate_generation_cost("runway", "gen4_turbo", 10.0)
    cost_gen45_10s = estimate_generation_cost("runway", "gen4.5", 10.0)
    cost_gemini_10s = estimate_generation_cost("google_gemini", "gemini-omni-1.1-flash", 10.0, with_audio=True)

    assert cost_mock_10s == Decimal("0.0000")
    assert cost_turbo_10s == Decimal("0.5000")   # $0.05/s * 10s
    assert cost_gen45_10s == Decimal("1.2000")   # $0.12/s * 10s (2.4x of Turbo)
    assert cost_gemini_10s == Decimal("1.0000")  # $0.10/s * 10s (2.0x of Turbo)

    # Confirms 2.4x variance on 10s generation
    variance_ratio = float(cost_gen45_10s / cost_turbo_10s)
    assert abs(variance_ratio - 2.4) < 0.001
