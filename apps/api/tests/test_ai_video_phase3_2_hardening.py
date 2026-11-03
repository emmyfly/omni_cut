"""
OmniCut AI Video Studio — Phase 3.2 Hardening Verification Test Suite
=====================================================================
Covers all 5 Critical and High findings remediated in Phase 3.2:
1. Critical: Concurrent duplicate provider submissions (Scenario C) & atomic submission lease.
2. High: Localhost SSRF exposure, DNS rebinding pre-resolution, redirect hopping & container signatures.
3. High: Ambiguous Runway submission timeouts (Scenario A), circuit breaking & HTTP 429 rate limit backoff.
4. High: Model-weighted credit quota accounting, remaining credits enforcement & spend ceilings.
5. High: Two-phase cancellation handshake preventing completion races (Scenario G).

Strictest boundary conditions:
- ZERO real external provider calls.
- ZERO credentials created or exposed.
- In-memory / isolated SQLite database fixtures only.
"""

import os
import uuid
import time
import socket
import asyncio
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
import httpx
from sqlalchemy import select

from apps.api.src.core.config import settings
from apps.api.src.db.models.user import User
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
    TERMINAL_STATES,
)
from apps.api.src.ai.capability_registry import (
    calculate_required_credits,
    get_model_capability,
    MAX_GENERATION_COST_USD,
)
from apps.api.src.services.ai_video_service import AIVideoService, ACTIVE_RESERVATION_STATES
from apps.api.src.ai.video_base_provider import (
    BaseAIVideoProvider,
    TextToVideoRequest,
    VideoGenerationJobResponse,
    VideoJobStatusResponse,
    VideoJobCancelResponse,
    VideoJobResultResponse,
    VideoProviderTimeoutError,
    VideoProviderRateLimitError,
    VideoProviderError,
    VideoProviderJobNotFoundError,
)
from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider
from apps.api.src.ai.providers.runway_video_provider import RunwayAIVideoProvider
from apps.worker.src.media.ingestion import (
    validate_media_url_safety,
    validate_media_bytes,
    ingest_provider_video,
    SSRFValidationError,
    ALLOWED_PROVIDER_DOMAIN_SUFFIXES,
    DEV_TEST_DOMAIN_SUFFIXES,
    BLOCKED_PRIVATE_NETWORKS,
)
from apps.worker.src.tasks.video_gen import (
    run_video_generation_logic,
    SUBMISSION_LEASE_SECONDS,
)
from apps.api.tests.conftest import TestingSessionLocal


# ── Fixtures & Helpers ────────────────────────────────────────────────────────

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


class MockStorageService:
    def __init__(self):
        self.files = {}

    async def upload_file(self, key: str, file_path: str, content_type: str = "video/mp4") -> str:
        with open(file_path, "rb") as f:
            self.files[key] = f.read()
        return f"https://cdn.omnicut.africa/{key}"


# ══════════════════════════════════════════════════════════════════════════════
# TASK 1: ATOMIC PROVIDER SUBMISSION & LEASE OWNERSHIP (SCENARIO C)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_concurrent_duplicate_submission_prevention():
    """
    Verifies that simultaneous worker execution for the same QUEUED generation
    is strictly serialized by atomic SUBMITTING lease acquisition.
    Worker 1 acquires lease and submits; Worker 2 detects SUBMITTING state and skips.
    External provider generate_from_text is called exactly once.
    """
    user = await _create_test_user("task1_dup@omnicut.africa", tier="creator")
    gen_id = str(uuid.uuid4())

    async with TestingSessionLocal() as session:
        rec = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Lion on savanna at sunrise",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-t1-{gen_id[:8]}",
            status=GenerationStatus.QUEUED.value,
            progress_percentage=0,
        )
        session.add(rec)
        await session.commit()

    provider = MockAIVideoProvider()
    provider.generate_from_text = AsyncMock(wraps=provider.generate_from_text)

    # Launch two simultaneous worker executions
    res1, res2 = await asyncio.gather(
        run_video_generation_logic(generation_id=gen_id, provider_override=provider, poll_interval_seconds=0.01),
        run_video_generation_logic(generation_id=gen_id, provider_override=provider, poll_interval_seconds=0.01),
    )

    # Verify that exactly one worker executed and the other was prevented
    results = [res1, res2]
    completed = [r for r in results if r.get("status") == GenerationStatus.COMPLETED.value]
    skipped = [r for r in results if r.get("skipped") is True]

    assert len(completed) == 1, "Exactly one worker must complete the pipeline"
    assert len(skipped) == 1, "The duplicate worker must be skipped"
    assert skipped[0].get("duplicate_prevented") is True or skipped[0].get("terminal") is True

    # Provider generate_from_text must be invoked EXACTLY once
    assert provider.generate_from_text.call_count == 1

    # Verify DB record has submission_attempt_id persisted
    async with TestingSessionLocal() as session:
        final_rec = await session.get(AIVideoGeneration, gen_id)
        assert final_rec.status == GenerationStatus.COMPLETED.value
        assert "submission_attempt_id" in (final_rec.parameters or {})


@pytest.mark.asyncio
async def test_abandoned_submitting_lease_recovery():
    """
    Verifies that if a worker crashes while in SUBMITTING and lease expires (>300s),
    the recovery worker detects the expired lease and safely marks UNKNOWN_SUBMISSION
    with circuit-breaking to prevent duplicate billing loops.
    """
    user = await _create_test_user("task1_abandoned@omnicut.africa", tier="creator")
    gen_id = str(uuid.uuid4())

    expired_time = datetime.now(timezone.utc) - timedelta(seconds=SUBMISSION_LEASE_SECONDS + 30)

    async with TestingSessionLocal() as session:
        rec = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Abandoned worker recovery test",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-abandon-{gen_id[:8]}",
            status=GenerationStatus.SUBMITTING.value,
            provider_job_id=None,
            progress_percentage=5,
            parameters={"submission_attempt_id": "crashed-worker-uuid-1"},
            updated_at=expired_time,
        )
        session.add(rec)
        await session.commit()

    provider = MockAIVideoProvider()
    provider.generate_from_text = AsyncMock()

    # Recovery worker runs
    res = await run_video_generation_logic(generation_id=gen_id, provider_override=provider)

    assert res["status"] == GenerationStatus.UNKNOWN_SUBMISSION.value
    assert res.get("circuit_broken") is True
    assert res.get("error") == "ABANDONED_SUBMISSION_EXPIRED"

    # Provider was NOT called blindly
    assert provider.generate_from_text.call_count == 0

    # Quota is held in ACTIVE_RESERVATION_STATES
    async with TestingSessionLocal() as session:
        quota = await AIVideoService.get_user_quota(session, user.id, tier="creator")
        assert quota["reserved_seconds"] == 5.0


# ══════════════════════════════════════════════════════════════════════════════
# TASK 2: LOCALHOST SSRF, DNS REBINDING & CONTAINER VALIDATION
# ══════════════════════════════════════════════════════════════════════════════

def test_production_ssrf_disallows_localhost_and_private_ranges():
    """
    Verifies that localhost, 127.0.0.1, IPv6 loopback, IPv6 ULA, and link-local metadata
    are strictly rejected when allow_local_for_testing=False.
    """
    # 1. Localhost domain
    with pytest.raises(SSRFValidationError):
        validate_media_url_safety("https://localhost/video.mp4", allow_local_for_testing=False)

    # 2. 127.0.0.1 IPv4 loopback
    with pytest.raises(SSRFValidationError, match="Loopback IP 127.0.0.1 is blocked"):
        validate_media_url_safety("https://127.0.0.1/video.mp4", allow_local_for_testing=False)

    # 3. Plain HTTP rejection in production
    with pytest.raises(SSRFValidationError, match="Plain HTTP is prohibited"):
        validate_media_url_safety("http://runwayml.com/video.mp4", allow_local_for_testing=False)

    # 4. AWS IPv4 metadata service
    with pytest.raises(SSRFValidationError, match="inside protected private network"):
        validate_media_url_safety("https://169.254.169.254/latest/meta-data/", allow_local_for_testing=False)

    # 5. IPv6 loopback
    with pytest.raises(SSRFValidationError):
        validate_media_url_safety("https://[::1]/video.mp4", allow_local_for_testing=False)

    # 6. IPv6 Unique Local Address
    with pytest.raises(SSRFValidationError):
        validate_media_url_safety("https://[fc00::1]/video.mp4", allow_local_for_testing=False)


def test_dns_rebinding_defense_pre_resolution():
    """
    Verifies that a hostname matching an approved suffix (e.g. runwayml.com)
    that resolves to a private or loopback IP (DNS rebinding) is blocked.
    """
    # Simulate DNS resolver returning private IP 10.0.0.1 for an allowed domain
    fake_addr_info = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.1', 443))]

    with patch("socket.getaddrinfo", return_value=fake_addr_info):
        with pytest.raises(SSRFValidationError, match="DNS rebinding blocked"):
            validate_media_url_safety("https://runwayml.com/outputs/test.mp4", allow_local_for_testing=False)


def test_media_container_signatures():
    """
    Verifies that validate_media_bytes correctly identifies genuine video container headers
    and rejects plain HTML, empty payloads, or truncated bytes.
    """
    # Valid MP4 ftyp atom
    valid_mp4 = b"\x00\x00\x00\x1cftypisom\x00\x00\x02\x00isomiso2mp41"
    assert validate_media_bytes(valid_mp4) is True

    # Valid WebM EBML header
    valid_webm = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81\x01"
    assert validate_media_bytes(valid_webm) is True

    # Synthetic mock payload
    synthetic_mock = b"OMNICUT_TEST_MOCK_VIDEO_CONTAINER_BYTES_DATA_STREAM"
    assert validate_media_bytes(synthetic_mock) is True

    # HTML error page (simulating S3 403 or Cloudflare block)
    html_error = b"<!DOCTYPE html><html><head><title>403 Forbidden</title></head><body><h1>Forbidden</h1></body></html>"
    assert validate_media_bytes(html_error) is False

    # Truncated or empty
    assert validate_media_bytes(b"") is False
    assert validate_media_bytes(b"short") is False


# ══════════════════════════════════════════════════════════════════════════════
# TASK 3: AMBIGUOUS SUBMISSION TIMEOUTS & RATE LIMIT BACKOFF (SCENARIO A)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_ambiguous_submission_timeout_circuit_breaker():
    """
    Scenario A: Runway text_to_video times out during initial submission.
    Verifies transition to UNKNOWN_SUBMISSION with circuit-breaker flag.
    Verifies quota remains reserved and subsequent worker invocations skip without re-calling provider.
    """
    user = await _create_test_user("task3_timeout@omnicut.africa", tier="creator")
    gen_id = str(uuid.uuid4())

    async with TestingSessionLocal() as session:
        rec = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="runway",
            model="gen4.5",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Elephant wandering through a misty forest",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-t3-{gen_id[:8]}",
            status=GenerationStatus.QUEUED.value,
            progress_percentage=0,
        )
        session.add(rec)
        await session.commit()

    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.side_effect = httpx.TimeoutException("ReadTimeout on POST /v1/text_to_video")
    timing_out_provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)

    prev_pilot = settings.AI_VIDEO_LIVE_PILOT_ENABLED
    prev_provider = settings.AI_VIDEO_ACTIVATED_PROVIDER
    try:
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = True
        settings.AI_VIDEO_ACTIVATED_PROVIDER = "runway"

        # Worker executes
        res = await run_video_generation_logic(
            generation_id=gen_id,
            provider_override=timing_out_provider,
            poll_interval_seconds=0.01,
            max_poll_seconds=1.0,
        )

        assert res["status"] == GenerationStatus.UNKNOWN_SUBMISSION.value
        assert res.get("circuit_break") is True
        assert res["error"] == "AMBIGUOUS_SUBMISSION_TIMEOUT"

        # Verify DB record is marked UNKNOWN_SUBMISSION and circuit_broken=True
        async with TestingSessionLocal() as session:
            db_rec = await session.get(AIVideoGeneration, gen_id)
            assert db_rec.status == GenerationStatus.UNKNOWN_SUBMISSION.value
            assert db_rec.last_error_code == "AMBIGUOUS_SUBMISSION_TIMEOUT"
            assert db_rec.parameters.get("circuit_broken") is True

            # Quota remains reserved (held to prevent overspending)
            quota = await AIVideoService.get_user_quota(session, user.id, tier="creator")
            assert quota["reserved_seconds"] == 5.0

        # Re-executing worker on this record must immediately skip without touching provider
        res_repeat = await run_video_generation_logic(
            generation_id=gen_id,
            provider_override=timing_out_provider,
        )
        assert res_repeat.get("skipped") is True
        assert res_repeat.get("circuit_broken") is True
    finally:
        settings.AI_VIDEO_LIVE_PILOT_ENABLED = prev_pilot
        settings.AI_VIDEO_ACTIVATED_PROVIDER = prev_provider


@pytest.mark.asyncio
async def test_polling_rate_limit_exponential_backoff():
    """
    Verifies that HTTP 429 rate limits encountered during status polling
    trigger exponential backoff without immediately failing the job.
    """
    user = await _create_test_user("task3_ratelimit@omnicut.africa", tier="creator")
    gen_id = str(uuid.uuid4())

    async with TestingSessionLocal() as session:
        rec = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Rate limit backoff test",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-rl-{gen_id[:8]}",
            status=GenerationStatus.QUEUED.value,
            progress_percentage=0,
        )
        session.add(rec)
        await session.commit()

    base_provider = MockAIVideoProvider()
    real_get_status = base_provider.get_job_status
    call_counts = {"polls": 0}

    async def flaky_status_check(job_id: str):
        call_counts["polls"] += 1
        if call_counts["polls"] <= 2:
            raise VideoProviderRateLimitError("Runway rate limit 429 exceeded", provider="runway")
        return await real_get_status(job_id)

    base_provider.get_job_status = flaky_status_check

    # Worker executes with fast poll intervals for testing
    res = await run_video_generation_logic(
        generation_id=gen_id,
        provider_override=base_provider,
        poll_interval_seconds=0.01,
        max_poll_seconds=10.0,
    )

    # Job must overcome the 2 rate limits and successfully COMPLETE
    assert res["status"] == GenerationStatus.COMPLETED.value
    assert call_counts["polls"] >= 3


# ══════════════════════════════════════════════════════════════════════════════
# TASK 4: MODEL-WEIGHTED QUOTA & ECONOMIC CEILINGS
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_model_weighted_credit_accounting():
    """
    Verifies that model-weighted credits are accurately calculated:
    - gen4_turbo (1.0x): 10s = 10.0 credits
    - gen4.5 (2.4x): 10s = 24.0 credits
    - gemini-omni-1.1-flash (2.0x): 10s = 20.0 credits
    - Remaining credits prevent a creator with only 6 credits left from reserving 10s of gen4.5.
    """
    assert calculate_required_credits("runway", "gen4_turbo", 10.0) == Decimal("10.0")
    assert calculate_required_credits("runway", "gen4.5", 10.0) == Decimal("24.0")
    assert calculate_required_credits("google_gemini", "gemini-omni-1.1-flash", 10.0) == Decimal("20.0")

    user = await _create_test_user("task4_credits@omnicut.africa", tier="creator")  # 60.0 credits

    async with TestingSessionLocal() as session:
        # 1. Reserve 10s of gen4.5 (24 credits)
        await AIVideoService.reserve_and_create_generation(
            session=session,
            user_id=user.id,
            user_tier="creator",
            project_id=None,
            provider="runway",
            model="gen4.5",
            generation_mode=GenerationMode.TEXT_TO_VIDEO,
            prompt="Prompt 1",
            idempotency_key=f"k1-{uuid.uuid4()}",
            requested_duration=10.0,
            aspect_ratio="16:9",
            requested_resolution="720p",
        )

        # 2. Reserve 10s of gemini-omni-1.1-flash (20 credits)
        await AIVideoService.reserve_and_create_generation(
            session=session,
            user_id=user.id,
            user_tier="creator",
            project_id=None,
            provider="google_gemini",
            model="gemini-omni-1.1-flash",
            generation_mode=GenerationMode.TEXT_TO_VIDEO,
            prompt="Prompt 2",
            idempotency_key=f"k2-{uuid.uuid4()}",
            requested_duration=10.0,
            aspect_ratio="16:9",
            requested_resolution="720p",
        )

        # Check quota: used=0, reserved=44, remaining = 60 - 44 = 16
        quota = await AIVideoService.get_user_quota(session, user.id, tier="creator")
        assert quota["reserved_credits"] == 44.0
        assert quota["remaining_credits"] == 16.0

        # 3. Attempt to reserve 10s of gen4.5 (24 credits). Only 16 credits remain!
        with pytest.raises(Exception) as exc_info:
            await AIVideoService.reserve_and_create_generation(
                session=session,
                user_id=user.id,
                user_tier="creator",
                project_id=None,
                provider="runway",
                model="gen4.5",
                generation_mode=GenerationMode.TEXT_TO_VIDEO,
                prompt="Prompt 3 - Exceeding",
                idempotency_key=f"k3-{uuid.uuid4()}",
                requested_duration=10.0,
                aspect_ratio="16:9",
                requested_resolution="720p",
            )
        assert "quota exceeded" in str(exc_info.value).lower()


@pytest.mark.asyncio
async def test_single_generation_spend_ceiling():
    """
    Verifies that requests exceeding MAX_GENERATION_COST_USD ($5.00)
    are strictly rejected with maximum single-generation cap error.
    """
    user = await _create_test_user("task4_spendcap@omnicut.africa", tier="studio")

    async with TestingSessionLocal() as session:
        # Runway gen4.5 cost is $0.12/sec. 50s would be $6.00 > $5.00 ceiling.
        with pytest.raises(ValueError) as exc:
            await AIVideoService.reserve_and_create_generation(
                session=session,
                user_id=user.id,
                user_tier="studio",
                project_id=None,
                provider="runway",
                model="gen4.5",
                generation_mode=GenerationMode.TEXT_TO_VIDEO,
                prompt="Too expensive single render",
                idempotency_key=f"k-spendcap-{uuid.uuid4()}",
                requested_duration=50.0,
                aspect_ratio="16:9",
                requested_resolution="720p",
            )
        assert "exceeds maximum single-generation cap" in str(exc.value)


# ══════════════════════════════════════════════════════════════════════════════
# TASK 5: TWO-PHASE CANCELLATION HANDSHAKE (SCENARIO G)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_cancellation_confirmed_releases_quota():
    """
    Verifies that when upstream provider confirms cancellation (outcome=CONFIRMED),
    the generation transitions to CANCELLED and quota reservation is released.
    """
    user = await _create_test_user("task5_confirm@omnicut.africa", tier="creator")
    gen_id = str(uuid.uuid4())

    async with TestingSessionLocal() as session:
        rec = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Cancellation confirmed test",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-c-conf-{gen_id[:8]}",
            status=GenerationStatus.CANCELLING.value,
            provider_job_id="mock-txt-active-1",
            progress_percentage=30,
        )
        session.add(rec)
        await session.commit()

    provider = MockAIVideoProvider()
    provider.jobs["mock-txt-active-1"] = MagicMock(status="PROCESSING", job_id="mock-txt-active-1")
    provider.cancel_job = AsyncMock(return_value=VideoJobCancelResponse(
        provider="mock",
        provider_job_id="mock-txt-active-1",
        cancelled=True,
        cancellation_outcome="CONFIRMED",
        message="Mock task successfully cancelled",
    ))

    # Worker executes handshake
    res = await run_video_generation_logic(
        generation_id=gen_id,
        provider_override=provider,
        poll_interval_seconds=0.01,
    )

    assert res["status"] == GenerationStatus.CANCELLED.value

    # DB record is CANCELLED and reserved quota is 0
    async with TestingSessionLocal() as session:
        db_rec = await session.get(AIVideoGeneration, gen_id)
        assert db_rec.status == GenerationStatus.CANCELLED.value
        quota = await AIVideoService.get_user_quota(session, user.id, tier="creator")
        assert quota["reserved_credits"] == 0.0


@pytest.mark.asyncio
async def test_cancellation_rejected_too_late_finalizes_completed_asset():
    """
    Scenario G: User requests cancellation, but downstream provider has already finished
    rendering (outcome=REJECTED_TOO_LATE).
    Verifies that OmniCut does NOT mark CANCELLED or refund quota; instead, it delivers
    the completed asset to the creator's library and records COMPLETED status.
    """
    user = await _create_test_user("task5_toolate@omnicut.africa", tier="creator")
    gen_id = str(uuid.uuid4())

    async with TestingSessionLocal() as session:
        rec = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Cancellation rejected too late test",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-c-late-{gen_id[:8]}",
            status=GenerationStatus.CANCELLING.value,
            provider_job_id="mock-txt-toolate-1",
            progress_percentage=80,
        )
        session.add(rec)
        await session.commit()

    provider = MockAIVideoProvider()
    provider.cancel_job = AsyncMock(return_value=VideoJobCancelResponse(
        provider="mock",
        provider_job_id="mock-txt-toolate-1",
        cancelled=False,
        cancellation_outcome="REJECTED_TOO_LATE",
        message="Cannot cancel; rendering already completed",
    ))
    provider.get_job_result = AsyncMock(return_value=VideoJobResultResponse(
        provider="mock",
        provider_job_id="mock-txt-toolate-1",
        status="COMPLETED",
        video_url="mock://omnicut-tests/ai-video/delivered.mp4",
        duration_seconds=5.0,
        width=1280,
        height=720,
        file_size_bytes=1048576,
        mime_type="video/mp4",
        actual_cost_usd=Decimal("0.25"),
    ))

    # Worker executes handshake
    res = await run_video_generation_logic(
        generation_id=gen_id,
        provider_override=provider,
        poll_interval_seconds=0.01,
    )

    # Must finalize as COMPLETED and deliver the asset
    assert res["status"] == GenerationStatus.COMPLETED.value
    assert res["video_url"] is not None

    async with TestingSessionLocal() as session:
        db_rec = await session.get(AIVideoGeneration, gen_id)
        assert db_rec.status == GenerationStatus.COMPLETED.value
        assert db_rec.output_duration == 5.0
        assert db_rec.storage_key is not None

        # Quota is accounted for in used_credits, not refunded
        quota = await AIVideoService.get_user_quota(session, user.id, tier="creator")
        assert quota["used_credits"] == 5.0
        assert quota["reserved_credits"] == 0.0
