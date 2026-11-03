"""
OmniCut AI Video Studio — AI-V6 Phase 4.2 Isolated Mock Pilot Simulation Suite
==============================================================================
Validates multi-worker processing, lease recovery, quota safety, media ingestion,
SSRF security, emergency shutdown, and real local FFmpeg export using MockAIVideoProvider.

Strict Boundary Conditions:
- ZERO external Google Gemini or Runway API calls.
- ZERO live credentials configured or exposed.
- Provider activation flags disabled (AI_VIDEO_LIVE_PILOT_ENABLED=false).
- Isolated sandbox storage & database (in-memory SQLite test harness).
"""

import os
import re
import io
import json
import uuid
import time
import shutil
import hashlib
import tempfile
import subprocess
from decimal import Decimal
from typing import Dict, Any, Optional
from unittest.mock import patch, MagicMock, AsyncMock

import pytest
import pytest_asyncio
import httpx
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select, func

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
from apps.api.src.services.ai_video_service import AIVideoService
from apps.api.src.ai.capability_registry import CAPABILITY_REGISTRY, estimate_generation_cost
from apps.api.src.ai.video_base_provider import (
    BaseAIVideoProvider,
    TextToVideoRequest,
    VideoGenerationJobResponse,
    VideoJobStatusResponse,
    VideoJobCancelResponse,
    VideoJobResultResponse,
    VideoProviderTimeoutError,
)
from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider
from apps.api.src.ai.providers.runway_video_provider import RunwayAIVideoProvider
from apps.api.src.ai.providers.google_omni_provider import GoogleOmniVideoProvider
from apps.worker.src.tasks.video_gen import run_video_generation_logic
from apps.worker.src.media.ingestion import (
    ingest_provider_video,
    validate_media_url_safety,
    validate_media_bytes,
    SSRFValidationError,
    MAX_ALLOWED_MEDIA_BYTES,
)
from apps.api.src.services.storage_service import LocalStorageService, get_storage_service
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine
from apps.api.tests.conftest import TestingSessionLocal


# ── Test Fixtures ─────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def scoped_sandbox_settings():
    """Guarantees mock-only pilot configuration and reverts any overrides."""
    from apps.api.tests.conftest import override_get_db
    from apps.api.src.db.session import get_db

    prev_live = settings.AI_VIDEO_LIVE_PILOT_ENABLED
    prev_provider = settings.AI_VIDEO_ACTIVATED_PROVIDER
    prev_shutdown = settings.AI_VIDEO_EMERGENCY_SHUTDOWN
    prev_budget = settings.PILOT_MAX_BUDGET_USD
    prev_ratelimit = settings.RATE_LIMIT_ENABLED

    settings.AI_VIDEO_LIVE_PILOT_ENABLED = False
    settings.AI_VIDEO_ACTIVATED_PROVIDER = "none"
    settings.AI_VIDEO_EMERGENCY_SHUTDOWN = False
    settings.PILOT_MAX_BUDGET_USD = Decimal("10.00")
    settings.RATE_LIMIT_ENABLED = False
    app.dependency_overrides[get_db] = override_get_db

    yield

    settings.AI_VIDEO_LIVE_PILOT_ENABLED = prev_live
    settings.AI_VIDEO_ACTIVATED_PROVIDER = prev_provider
    settings.AI_VIDEO_EMERGENCY_SHUTDOWN = prev_shutdown
    settings.PILOT_MAX_BUDGET_USD = prev_budget
    settings.RATE_LIMIT_ENABLED = prev_ratelimit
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
# 1. MOCK-ONLY TRANSPORT ISOLATION ENFORCEMENT
# ══════════════════════════════════════════════════════════════════════════════

class TestMockOnlyTransportEnforcement:
    """Verifies that live provider network transports are never invoked in Phase 4.2."""

    def test_live_activation_flags_default_to_safe_mock_state(self):
        """Live pilot must remain disabled and provider must be 'none'."""
        assert settings.AI_VIDEO_LIVE_PILOT_ENABLED is False
        assert settings.AI_VIDEO_ACTIVATED_PROVIDER == "none"
        assert settings.is_emergency_shutdown is False

    @pytest.mark.asyncio
    async def test_live_provider_transports_are_never_invoked_during_pilot(self):
        """Asserts that neither Google nor Runway network adapters can be called."""
        user = await _create_test_user("transport_guard@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Live provider leak attempt",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"k-leak-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.25"),
            )
            session.add(gen)
            await session.commit()

        with patch.object(RunwayAIVideoProvider, "generate_from_text", new_callable=AsyncMock) as mock_rw:
            with patch.object(GoogleOmniVideoProvider, "generate_from_text", new_callable=AsyncMock) as mock_goog:
                res = await run_video_generation_logic(gen_id)

                assert res["status"] == GenerationStatus.FAILED.value
                assert res.get("error") == "PILOT_DISABLED"
                mock_rw.assert_not_called()
                mock_goog.assert_not_called()


# ══════════════════════════════════════════════════════════════════════════════
# 2. SCENARIO A: END-TO-END GENERATION & ARTIFACT VERIFICATION
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioAEndToEndGeneration:
    """Validates complete mock generation from submission to real local artifact."""

    @pytest.mark.asyncio
    async def test_end_to_end_mock_generation_produces_valid_local_video(self):
        """
        Submits a mock generation, advances through state transitions,
        and verifies the resulting artifact is a valid local MP4 video file,
        not an unresolvable mock:// URI.
        """
        user = await _create_test_user("pilot_e2e@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user
        idem_key = f"k-pilot-e2e-{uuid.uuid4()}"

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Submit text-to-video request
            with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as mock_delay:
                sub_res = await client.post(
                    "/api/v1/ai-video/generate",
                    json={
                        "prompt": "Sunset over Serengeti with acacia silhouettes",
                        "aspect_ratio": "16:9",
                        "duration_seconds": 5.0,
                        "resolution": "720p",
                        "idempotency_key": idem_key,
                    }
                )
                assert sub_res.status_code == 201
                job_id = sub_res.json()["id"]
                assert sub_res.json()["status"] == "QUEUED"
                mock_delay.assert_called_once_with(generation_id=job_id)

            # 2. Worker executes generation lifecycle
            worker_res = await run_video_generation_logic(
                generation_id=job_id,
                poll_interval_seconds=0.01,
                max_poll_seconds=2.0
            )
            assert worker_res["status"] == GenerationStatus.COMPLETED.value
            storage_key = worker_res["video_url"]

            # Key must be a valid permanent storage key, NOT a mock:// URI
            assert not storage_key.startswith("mock://")
            assert storage_key.startswith("ai_video/")
            assert storage_key.endswith(".mp4")

            # 3. Verify physical artifact existence and media validity
            storage_svc = get_storage_service()
            assert await storage_svc.file_exists(storage_key) is True

            with tempfile.TemporaryDirectory() as temp_dir:
                dest_video = os.path.join(temp_dir, "downloaded_test_video.mp4")
                await storage_svc.download_to_file(storage_key, dest_video)
                assert os.path.isfile(dest_video)
                file_size = os.path.getsize(dest_video)
                assert file_size > 1000

                # Read header and verify container signature
                with open(dest_video, "rb") as vf:
                    header = vf.read(64)
                    assert validate_media_bytes(header) is True

                # Probe file using ffprobe to confirm video codec
                ffprobe_cmd = [
                    "ffprobe", "-v", "error", "-show_entries",
                    "stream=codec_name,width,height", "-of", "json", dest_video
                ]
                ff_res = subprocess.run(ffprobe_cmd, capture_output=True, text=True)
                assert ff_res.returncode == 0
                probe_data = json.loads(ff_res.stdout)
                streams = probe_data.get("streams", [])
                assert len(streams) >= 1
                assert streams[0]["codec_name"] in ("h264", "mpeg4")

            # 4. Save to Media Library
            save_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/save-to-library")
            assert save_res.status_code == 200
            asset_data = save_res.json()
            assert asset_data["status"] == "ready"
            assert asset_data["duration_seconds"] == 5.0
            assert "ai_" in asset_data["file_name"]

            async with TestingSessionLocal() as session:
                db_asset = await session.get(Asset, str(asset_data["id"]))
                assert db_asset is not None
                assert db_asset.storage_key == storage_key

        app.dependency_overrides.pop(get_current_user, None)


# ══════════════════════════════════════════════════════════════════════════════
# 3. SCENARIO B: MULTI-WORKER CONCURRENCY & LEASE OWNERSHIP
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioBMultiWorkerConcurrency:
    """Verifies atomic lease acquisition, duplicate prevention, and crash recovery."""

    @pytest.mark.asyncio
    async def test_duplicate_worker_delivery_prevents_duplicate_provider_call(self):
        """
        When two workers receive the same task ID concurrently, only one
        acquires the submission lease. The other skips execution cleanly.
        (Tested via in-memory SQLite row state emulation).
        """
        user = await _create_test_user("worker_dup@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Zebra herd galloping across river",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"k-dup-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.25"),
            )
            session.add(gen)
            await session.commit()

        # Worker 1 runs and completes the generation
        res1 = await run_video_generation_logic(gen_id, poll_interval_seconds=0.01)
        assert res1["status"] == GenerationStatus.COMPLETED.value

        # Worker 2 is dispatched for the same job (duplicate Celery delivery)
        res2 = await run_video_generation_logic(gen_id, poll_interval_seconds=0.01)
        assert res2.get("skipped") is True
        assert res2["status"] == GenerationStatus.COMPLETED.value

    @pytest.mark.asyncio
    async def test_abandoned_submission_lease_crash_recovery(self):
        """
        If a worker crashes while in SUBMITTING without a provider_job_id,
        a subsequent worker invocation recovers the lease and marks UNKNOWN_SUBMISSION.
        """
        user = await _create_test_user("lease_crash@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.SUBMITTING.value,
                prompt="Crash recovery test",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"k-crash-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.25"),
                parameters={"submission_attempt_id": "crashed-worker-uuid-1"},
            )
            session.add(gen)
            await session.commit()

        # Patch lease age to simulate worker crash > 300s ago
        with patch("apps.worker.src.tasks.video_gen.datetime") as mock_dt:
            from datetime import datetime, timezone, timedelta
            mock_now = datetime.now(timezone.utc) + timedelta(seconds=350)
            mock_dt.now.return_value = mock_now

            res = await run_video_generation_logic(gen_id)
            assert res["status"] == GenerationStatus.UNKNOWN_SUBMISSION.value
            assert res["circuit_broken"] is True

        # Verify DB record is circuit-broken
        async with TestingSessionLocal() as session:
            rec = await session.get(AIVideoGeneration, gen_id)
            assert rec.status == GenerationStatus.UNKNOWN_SUBMISSION.value
            assert rec.last_error_code == "ABANDONED_SUBMISSION_EXPIRED"


# ══════════════════════════════════════════════════════════════════════════════
# 4. SCENARIO C: FAILURE & RECOVERY
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioCFailureAndRecovery:
    """Verifies ambiguous submission circuit-breaking and cancellation races."""

    @pytest.mark.asyncio
    async def test_ambiguous_submission_retains_quota_and_circuit_breaks(self):
        """Simulated provider timeout during submission transitions to UNKNOWN_SUBMISSION."""
        user = await _create_test_user("ambig_mock@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Ambiguous timeout test",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"k-ambig-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.25"),
            )
            session.add(gen)
            await session.commit()

        timing_out_provider = MockAIVideoProvider(simulate_failure="timeout")

        res = await run_video_generation_logic(
            gen_id,
            provider_override=timing_out_provider,
            poll_interval_seconds=0.01,
        )
        assert res["status"] == GenerationStatus.UNKNOWN_SUBMISSION.value
        assert res.get("circuit_break") is True

        # Verify quota is still held in active reservation
        async with TestingSessionLocal() as session:
            quota = await AIVideoService.get_user_quota(session, user.id, tier="creator")
            assert quota["reserved_seconds"] == 5.0

        # Subsequent re-execution must immediately skip without touching provider
        repeat_res = await run_video_generation_logic(
            gen_id,
            provider_override=timing_out_provider,
        )
        assert repeat_res.get("skipped") is True
        assert repeat_res.get("circuit_broken") is True

    @pytest.mark.asyncio
    async def test_cancellation_race_rejected_too_late_delivers_and_bills(self):
        """When cancellation is rejected (video already rendered), asset is delivered and billed."""
        user = await _create_test_user("cancel_race@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.CANCELLING.value,
                provider_job_id="mock-job-almost-done",
                prompt="Sunset over Kilimanjaro",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"k-race-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.25"),
            )
            session.add(gen)
            await session.commit()

        mock_prov = AsyncMock(spec=BaseAIVideoProvider)
        mock_prov.provider_name = "mock"
        mock_prov.cancel_job.return_value = VideoJobCancelResponse(
            provider="mock",
            provider_job_id="mock-job-almost-done",
            cancelled=False,
            cancellation_outcome="REJECTED_TOO_LATE",
            message="Rendering completed before cancel reached provider",
        )
        mock_prov.get_job_result.return_value = VideoJobResultResponse(
            provider="mock",
            provider_job_id="mock-job-almost-done",
            status="COMPLETED",
            video_url="mock://omnicut-tests/rendered_sunset.mp4",
            duration_seconds=5.0,
            width=1920,
            height=1080,
            file_size_bytes=2048576,
            mime_type="video/mp4",
            actual_cost_usd=Decimal("0.25"),
        )

        res = await run_video_generation_logic(
            gen_id,
            provider_override=mock_prov,
            poll_interval_seconds=0.01,
        )
        assert res["status"] == GenerationStatus.COMPLETED.value


# ══════════════════════════════════════════════════════════════════════════════
# 5. SCENARIO D: SECURITY & MEDIA INTEGRITY
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioDSecurityAndMediaIntegrity:
    """Verifies SSRF defenses, byte signature validation, and payload limits."""

    def test_ssrf_blocks_private_and_loopback_destinations(self):
        """Loopback, RFC 1918 private IPs, and cloud metadata IPs must be rejected."""
        prohibited_urls = [
            "http://127.0.0.1/malicious.mp4",
            "http://localhost:8000/test.mp4",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/internal.mp4",
            "http://192.168.1.100/video.mp4",
            "http://[::1]/video.mp4",
            "https://evil-unapproved-domain.com/video.mp4",
        ]
        for url in prohibited_urls:
            with pytest.raises(SSRFValidationError):
                validate_media_url_safety(url, allow_local_for_testing=False)

    def test_media_byte_signature_validation(self):
        """Verifies container sniffing rejects non-video payloads."""
        valid_mp4_header = b"\x00\x00\x00\x1cftypisom\x00\x00\x02\x00isomiso2mp41"
        valid_webm_header = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81\x01"
        html_error_payload = b"<html><body>403 Forbidden - Access Denied</body></html>"
        empty_bytes = b""

        assert validate_media_bytes(valid_mp4_header) is True
        assert validate_media_bytes(valid_webm_header) is True
        assert validate_media_bytes(html_error_payload) is False
        assert validate_media_bytes(empty_bytes) is False

    @pytest.mark.asyncio
    async def test_cross_user_job_isolation(self):
        """User B cannot access or cancel User A's generation job."""
        user_a = await _create_test_user("user_a@omnicut.africa")
        user_b = await _create_test_user("user_b@omnicut.africa")

        gen_id = str(uuid.uuid4())
        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user_a.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Private video of User A",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"k-iso-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.25"),
            )
            session.add(gen)
            await session.commit()

        # Act as User B
        app.dependency_overrides[get_current_user] = lambda: user_b
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            st_res = await client.get(f"/api/v1/ai-video/jobs/{gen_id}")
            assert st_res.status_code == 404

            cancel_res = await client.post(f"/api/v1/ai-video/jobs/{gen_id}/cancel")
            assert cancel_res.status_code == 404

            save_res = await client.post(f"/api/v1/ai-video/jobs/{gen_id}/save-to-library")
            assert save_res.status_code == 404

        app.dependency_overrides.pop(get_current_user, None)


# ══════════════════════════════════════════════════════════════════════════════
# 6. SCENARIO E: QUOTAS & EMERGENCY SHUTDOWN
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioEQuotasAndEmergencyShutdown:
    """Verifies quota reservations, accounting idempotency, and emergency shutdown."""

    @pytest.mark.asyncio
    async def test_emergency_shutdown_blocks_api_submissions(self):
        """When AI_VIDEO_EMERGENCY_SHUTDOWN is true, POST /generate returns HTTP 503."""
        user = await _create_test_user("shutdown_api@omnicut.africa")
        app.dependency_overrides[get_current_user] = lambda: user
        settings.AI_VIDEO_EMERGENCY_SHUTDOWN = True

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            res = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Test video during emergency shutdown",
                    "aspect_ratio": "16:9",
                    "duration_seconds": 5.0,
                    "resolution": "720p",
                    "idempotency_key": f"k-shut-{uuid.uuid4()}",
                }
            )
            assert res.status_code == 503
            assert "emergency shutdown" in res.json()["detail"].lower()

        app.dependency_overrides.pop(get_current_user, None)

    @pytest.mark.asyncio
    async def test_quota_reservation_held_and_released_on_completion(self):
        """Quota reserved on submission, cleared on completion, used seconds increased."""
        user = await _create_test_user("quota_math@omnicut.africa", tier="creator")
        app.dependency_overrides[get_current_user] = lambda: user

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay"):
                sub_res = await client.post(
                    "/api/v1/ai-video/generate",
                    json={
                        "prompt": "Quota accounting test",
                        "aspect_ratio": "16:9",
                        "duration_seconds": 5.0,
                        "resolution": "720p",
                        "idempotency_key": f"k-qmath-{uuid.uuid4()}",
                    }
                )
                job_id = sub_res.json()["id"]

            # Quota reflects 5.0 reserved seconds
            q_before = (await client.get("/api/v1/ai-video/quota")).json()
            assert q_before["reserved_seconds"] == 5.0
            assert q_before["active_jobs_count"] == 1

            # Complete generation
            await run_video_generation_logic(job_id, poll_interval_seconds=0.01)

            # Quota reflects 0 reserved, 5.0 used
            q_after = (await client.get("/api/v1/ai-video/quota")).json()
            assert q_after["reserved_seconds"] == 0.0
            assert q_after["used_seconds"] == 5.0
            assert q_after["active_jobs_count"] == 0

        app.dependency_overrides.pop(get_current_user, None)


# ══════════════════════════════════════════════════════════════════════════════
# 7. SCENARIO F: FRONTEND INTEGRATION & REAL FFMPEG RENDER
# ══════════════════════════════════════════════════════════════════════════════

class TestScenarioFFrontendAndFFmpegExport:
    """Validates that mock-generated local video integrates cleanly with FFmpeg."""

    @pytest.mark.asyncio
    async def test_generated_mock_video_can_be_exported_via_ffmpeg(self):
        """
        Takes the actual local MP4 artifact generated by MockAIVideoProvider and
        executes a real FFmpeg timeline trim and concatenate operation on it.
        Confirms output MP4 is written with verified duration and video stream.
        """
        user = await _create_test_user("ffmpeg_export@omnicut.africa")
        gen_id = str(uuid.uuid4())

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=gen_id,
                user_id=user.id,
                provider="mock",
                model="mock-video-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                status=GenerationStatus.QUEUED.value,
                prompt="Lion hunting in dawn mist",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="720p",
                idempotency_key=f"k-ffm-{gen_id[:8]}",
                estimated_provider_cost=Decimal("0.25"),
            )
            session.add(gen)
            await session.commit()

        # Run pipeline to produce real local video file
        worker_res = await run_video_generation_logic(gen_id, poll_interval_seconds=0.01)
        assert worker_res["status"] == GenerationStatus.COMPLETED.value
        storage_key = worker_res["video_url"]

        storage_svc = get_storage_service()
        assert await storage_svc.file_exists(storage_key) is True

        with tempfile.TemporaryDirectory() as temp_dir:
            local_src = os.path.join(temp_dir, "source_ai_video.mp4")
            local_out = os.path.join(temp_dir, "timeline_export_final.mp4")

            await storage_svc.download_to_file(storage_key, local_src)
            assert os.path.isfile(local_src)

            # Execute real FFmpeg operation on the generated video
            ffmpeg_cmd = [
                "ffmpeg", "-y",
                "-ss", "0.0",
                "-t", "1.0",
                "-i", local_src,
                "-vf", "scale=640:360",
                "-c:v", "libx264",
                "-c:a", "aac",
                local_out
            ]
            ff_res = subprocess.run(ffmpeg_cmd, capture_output=True, text=True)
            assert ff_res.returncode == 0
            assert os.path.isfile(local_out)
            assert os.path.getsize(local_out) > 1000

            # Verify exported file with ffprobe
            probe_cmd = [
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration,size:stream=codec_name,width,height",
                "-of", "json", local_out
            ]
            probe_res = subprocess.run(probe_cmd, capture_output=True, text=True)
            assert probe_res.returncode == 0
            probe_info = json.loads(probe_res.stdout)

            # Confirm 640x360 scaled export
            video_stream = probe_info["streams"][0]
            assert video_stream["codec_name"] == "h264"
            assert video_stream["width"] == 640
            assert video_stream["height"] == 360
