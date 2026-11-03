import os
import uuid
import asyncio
from decimal import Decimal
from unittest.mock import patch, MagicMock
import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select, func

from apps.api.src.main import app
from apps.api.src.core.config import settings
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
            hashed_password="hashed_test_password",
            full_name="AI Video Tester",
            is_active=True,
            tier=tier,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


# ── 1. Text-to-Video End-to-End Workflow ────────────────────────────────────

@pytest.mark.asyncio
async def test_text_to_video_e2e_workflow():
    """
    End-to-End integration test covering:
    Frontend submission -> FastAPI route -> Database record (QUEUED) ->
    Celery worker orchestration -> MockAIVideoProvider execution ->
    Database completion (COMPLETED) -> Status polling -> Media Library asset creation ->
    Idempotent asset linking without duplicate records.
    """
    user = await _create_test_user("e2e_text@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    # 1. User submits text-to-video request
    idem_key = f"k-e2e-txt-{uuid.uuid4()}"
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as mock_delay:
            submit_res = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Cinematic aerial view of Lekki Toll Bridge at dawn",
                    "negative_prompt": "blurry, low quality",
                    "aspect_ratio": "16:9",
                    "duration_seconds": 5.0,
                    "resolution": "1080p",
                    "idempotency_key": idem_key,
                }
            )
            assert submit_res.status_code == 201
            job_data = submit_res.json()
            job_id = job_data["id"]
            assert job_data["status"] == "QUEUED"
            assert job_data["prompt"] == "Cinematic aerial view of Lekki Toll Bridge at dawn"
            mock_delay.assert_called_once_with(generation_id=job_id)

        # 2. Verify quota reservation immediately reflected
        q_res = await client.get("/api/v1/ai-video/quota")
        assert q_res.status_code == 200
        q_data = q_res.json()
        assert q_data["reserved_seconds"] == 5.0
        assert q_data["active_jobs_count"] == 1

        # 3. Asynchronous Worker executes the generation pipeline
        worker_res = await run_video_generation_logic(generation_id=job_id, poll_interval_seconds=0.01)
        assert worker_res["status"] == GenerationStatus.COMPLETED.value
        assert "ai_video/" in worker_res["video_url"] or "mock://" in worker_res["video_url"]
        assert worker_res["duration_seconds"] == 5.0

        # 4. Frontend polls for job completion
        poll_res = await client.get(f"/api/v1/ai-video/jobs/{job_id}")
        assert poll_res.status_code == 200
        completed_data = poll_res.json()
        assert completed_data["status"] == "COMPLETED"
        assert completed_data["progress_percentage"] == 100
        assert completed_data["storage_key"].startswith(("ai_video/", "mock://"))
        assert completed_data["output_duration"] == 5.0

        # 5. User clicks "Save to Media Library"
        save_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/save-to-library")
        assert save_res.status_code == 200
        asset_data = save_res.json()
        asset_id = asset_data["id"]
        assert asset_data["status"] == "ready"
        assert asset_data["duration_seconds"] == 5.0
        assert "ai_" in asset_data["file_name"]

        # 6. Idempotent check: repeated "Save to Media Library" returns the exact same asset without duplicate records
        save_res2 = await client.post(f"/api/v1/ai-video/jobs/{job_id}/save-to-library")
        assert save_res2.status_code == 200
        assert save_res2.json()["id"] == asset_id

        # Verify only 1 asset exists in database for this generation
        async with TestingSessionLocal() as session:
            count_stmt = select(func.count(Asset.id)).where(Asset.user_id == user.id)
            asset_count = (await session.execute(count_stmt)).scalar()
            assert asset_count == 1


# ── 2. Image-to-Video End-to-End Workflow ───────────────────────────────────

@pytest.mark.asyncio
async def test_image_to_video_e2e_workflow():
    """
    End-to-End integration test covering:
    Verified image asset -> Image-to-video submission -> Worker execution ->
    Completed output with mock storage key.
    """
    user = await _create_test_user("e2e_img@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    # 1. Create a verified source image in database owned by creator
    async with TestingSessionLocal() as session:
        img_asset = Asset(
            id=str(uuid.uuid4()),
            user_id=user.id,
            storage_key=f"users/{user.id}/raw/portrait.png",
            file_name="portrait.png",
            mime_type="image/png",
            file_size_bytes=524288,
            duration_seconds=0.0,
            status="ready",
        )
        session.add(img_asset)
        await session.commit()
        image_asset_id = img_asset.id

    # 2. Submit image animation request
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as mock_delay:
            res = await client.post(
                "/api/v1/ai-video/generate-from-image",
                json={
                    "image_asset_id": image_asset_id,
                    "prompt": "Gentle camera push-in, subtle fabric movement",
                    "aspect_ratio": "9:16",
                    "duration_seconds": 5.0,
                    "resolution": "1080p",
                    "idempotency_key": f"k-e2e-img-{uuid.uuid4()}",
                }
            )
            assert res.status_code == 201
            job_id = res.json()["id"]
            assert res.json()["generation_mode"] == "IMAGE_TO_VIDEO"
            assert res.json()["source_image_asset_id"] == image_asset_id

        # 3. Worker executes image animation logic
        worker_res = await run_video_generation_logic(generation_id=job_id, poll_interval_seconds=0.01)
        assert worker_res["status"] == GenerationStatus.COMPLETED.value

        # 4. Check completed status
        st_res = await client.get(f"/api/v1/ai-video/jobs/{job_id}")
        assert st_res.status_code == 200
        assert st_res.json()["status"] == "COMPLETED"


# ── 3. Invalid Request & Security Validations ────────────────────────────────

@pytest.mark.asyncio
async def test_invalid_request_handling():
    user = await _create_test_user("e2e_invalid@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Prompt too short (< 3 chars)
        r1 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "hi", "duration_seconds": 5.0, "idempotency_key": f"k-inv-1-{uuid.uuid4()}"}
        )
        assert r1.status_code == 422

        # Invalid aspect ratio
        r2 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "Valid prompt here", "aspect_ratio": "21:9", "idempotency_key": f"k-inv-2-{uuid.uuid4()}"}
        )
        assert r2.status_code == 422

        # Non-existent image asset
        r3 = await client.post(
            "/api/v1/ai-video/generate-from-image",
            json={
                "image_asset_id": str(uuid.uuid4()),
                "prompt": "Animate non-existent asset",
                "idempotency_key": f"k-inv-3-{uuid.uuid4()}",
            }
        )
        assert r3.status_code == 404

        # Non-image asset MIME type rejection
        async with TestingSessionLocal() as session:
            vid_asset = Asset(
                id=str(uuid.uuid4()),
                user_id=user.id,
                storage_key="test.mp4",
                file_name="test.mp4",
                mime_type="video/mp4",
                file_size_bytes=1000,
                duration_seconds=10.0,
                status="ready",
            )
            session.add(vid_asset)
            await session.commit()
            vid_id = vid_asset.id

        r4 = await client.post(
            "/api/v1/ai-video/generate-from-image",
            json={
                "image_asset_id": vid_id,
                "prompt": "Animate video as image",
                "idempotency_key": f"k-inv-4-{uuid.uuid4()}",
            }
        )
        assert r4.status_code == 400
        assert "not a valid image format" in r4.json()["detail"].lower()


# ── 4. Quota Exhaustion & Remaining Calculation ──────────────────────────────

@pytest.mark.asyncio
async def test_quota_exhaustion_e2e():
    user = await _create_test_user("e2e_quota@omnicut.africa", tier="free")  # 10s total quota
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay"):
            # Job 1: 5s
            r1 = await client.post(
                "/api/v1/ai-video/generate",
                json={"prompt": "Job 1", "duration_seconds": 5.0, "idempotency_key": f"k-q-1-{uuid.uuid4()}"}
            )
            assert r1.status_code == 201

            # Job 2: 5s (remaining: 0s)
            r2 = await client.post(
                "/api/v1/ai-video/generate",
                json={"prompt": "Job 2", "duration_seconds": 5.0, "idempotency_key": f"k-q-2-{uuid.uuid4()}"}
            )
            assert r2.status_code == 201

            # Job 3: 5s -> Exceeded (HTTP 429)
            r3 = await client.post(
                "/api/v1/ai-video/generate",
                json={"prompt": "Job 3", "duration_seconds": 5.0, "idempotency_key": f"k-q-3-{uuid.uuid4()}"}
            )
            assert r3.status_code == 429
            assert "quota exceeded" in r3.json()["detail"].lower()

            # Verify quota API reflects 0 remaining
            q = (await client.get("/api/v1/ai-video/quota")).json()
            assert q["remaining_seconds"] == 0.0
            assert q["reserved_seconds"] == 10.0


# ── 5. Cancellation End-to-End & Quota Release ───────────────────────────────

@pytest.mark.asyncio
async def test_cancellation_e2e_and_quota_restoration():
    user = await _create_test_user("e2e_cancel@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay"):
            sub = await client.post(
                "/api/v1/ai-video/generate",
                json={"prompt": "Cancellable job", "duration_seconds": 5.0, "idempotency_key": f"k-c-1-{uuid.uuid4()}"}
            )
            job_id = sub.json()["id"]

        # Reserved quota is 5.0s
        q0 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q0["reserved_seconds"] == 5.0

        # User cancels job
        cancel_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "CANCELLED"

        # Quota reservation is released (0.0s)
        q1 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q1["reserved_seconds"] == 0.0

        # Worker skips execution
        worker_res = await run_video_generation_logic(generation_id=job_id)
        assert worker_res["status"] == "CANCELLED"
        assert worker_res.get("skipped") is True


# ── 6. Cancellation Racing with Completion ───────────────────────────────────

@pytest.mark.asyncio
async def test_cancellation_racing_with_completion_e2e():
    user = await _create_test_user("e2e_race@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay"):
            sub = await client.post(
                "/api/v1/ai-video/generate",
                json={"prompt": "Racing completion", "duration_seconds": 5.0, "idempotency_key": f"k-race-{uuid.uuid4()}"}
            )
            job_id = sub.json()["id"]

        # Worker completes the job first
        worker_res = await run_video_generation_logic(generation_id=job_id, poll_interval_seconds=0.01)
        assert worker_res["status"] == "COMPLETED"

        # User attempts to cancel completed job -> rejected with terminal protection
        c_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert c_res.status_code == 200
        assert c_res.json()["status"] == "COMPLETED"
        assert "cannot be cancelled" in c_res.json()["message"].lower()


# ── 7. Cross-User Isolation & Security ───────────────────────────────────────

@pytest.mark.asyncio
async def test_cross_user_isolation_e2e():
    user_a = await _create_test_user("user_a@omnicut.africa", tier="creator")
    user_b = await _create_test_user("user_b@omnicut.africa", tier="creator")

    # User A creates a job
    app.dependency_overrides[get_current_user] = lambda: user_a
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay"):
            sub = await client.post(
                "/api/v1/ai-video/generate",
                json={"prompt": "User A secret prompt", "duration_seconds": 5.0, "idempotency_key": f"k-iso-{uuid.uuid4()}"}
            )
            job_id = sub.json()["id"]

    # User B attempts to access User A's job -> 404 Not Found
    app.dependency_overrides[get_current_user] = lambda: user_b
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        g_res = await client.get(f"/api/v1/ai-video/jobs/{job_id}")
        assert g_res.status_code == 404

        # User B attempts to cancel User A's job -> 404 Not Found
        c_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert c_res.status_code == 404

        # User B attempts to save User A's job to library -> 404 Not Found
        s_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/save-to-library")
        assert s_res.status_code == 404

