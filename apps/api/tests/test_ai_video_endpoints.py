import os
import uuid
import asyncio
from decimal import Decimal
from unittest.mock import patch, MagicMock
import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select

from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.core.security import get_current_user, create_access_token
from apps.api.src.core.rate_limit import HybridRateLimiter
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
    QuotaExceededError,
    IdempotencyConflictError,
)
from apps.api.tests.conftest import TestingSessionLocal


@pytest.fixture(autouse=True)
def scoped_rate_limit_setting():
    """Locally disables rate limiting for endpoints unless explicitly testing rate limits."""
    prev = settings.RATE_LIMIT_ENABLED
    settings.RATE_LIMIT_ENABLED = False
    yield
    settings.RATE_LIMIT_ENABLED = prev


@pytest.fixture
def mock_celery_dispatch():
    """Mocks Celery task.delay to prevent actual worker execution during HTTP tests."""
    with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="celery-mock-task-123")
        yield mock_delay


async def _create_test_user(email: str, tier: str = "free") -> User:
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


# ── Scenario 1: Authenticated text-to-video submission ────────────────────────

@pytest.mark.asyncio
async def test_authenticated_text_to_video_submission(mock_celery_dispatch):
    user = await _create_test_user("text_user@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        payload = {
            "prompt": "Cinematic aerial view of Lekki Toll Bridge at sunset, warm tones",
            "negative_prompt": "blurry, low quality, artifacts",
            "aspect_ratio": "16:9",
            "duration_seconds": 5.0,
            "resolution": "1080p",
            "idempotency_key": f"key-{uuid.uuid4()}",
            "model": "mock-video-v1",
            "provider": "mock",
        }
        res = await client.post("/api/v1/ai-video/generate", json=payload)
        assert res.status_code == 201
        data = res.json()
        assert data["prompt"] == payload["prompt"]
        assert data["status"] == "QUEUED"
        assert data["generation_mode"].upper() == "TEXT_TO_VIDEO"
        assert data["user_id"] == user.id
        assert data["requested_duration"] == 5.0
        assert mock_celery_dispatch.called


# ── Scenario 2: Authenticated image-to-video submission ───────────────────────

@pytest.mark.asyncio
async def test_authenticated_image_to_video_submission(mock_celery_dispatch):
    user = await _create_test_user("image_user@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    # Create a valid image asset owned by the user
    async with TestingSessionLocal() as session:
        asset = Asset(
            id=str(uuid.uuid4()),
            user_id=user.id,
            file_name="portrait.png",
            mime_type="image/png",
            file_size_bytes=1024 * 500,
            storage_key="test/portrait.png",
        )
        session.add(asset)
        await session.commit()
        asset_id = asset.id

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        payload = {
            "image_asset_id": asset_id,
            "prompt": "Animate subtle wind blowing through hair and warm sunset lighting",
            "aspect_ratio": "16:9",
            "duration_seconds": 5.0,
            "resolution": "1080p",
            "idempotency_key": f"key-img-{uuid.uuid4()}",
            "model": "mock-video-v1",
            "provider": "mock",
        }
        res = await client.post("/api/v1/ai-video/generate-from-image", json=payload)
        assert res.status_code == 201
        data = res.json()
        assert data["generation_mode"].upper() == "IMAGE_TO_VIDEO"
        assert data["source_image_asset_id"] == asset_id
        assert data["status"] == "QUEUED"
        assert mock_celery_dispatch.called


# ── Scenario 3: Unauthenticated requests ──────────────────────────────────────

@pytest.mark.asyncio
async def test_unauthenticated_requests():
    app.dependency_overrides.pop(get_current_user, None)
    with patch.object(settings, "REQUIRE_AUTH", True):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. No auth header
            res1 = await client.get("/api/v1/ai-video/quota")
            assert res1.status_code == 401

            # 2. Invalid Bearer token
            res2 = await client.post(
                "/api/v1/ai-video/generate",
                headers={"Authorization": "Bearer totally_bogus_token"},
                json={"prompt": "test prompt", "idempotency_key": "12345678"}
            )
            assert res2.status_code == 401


# ── Scenario 4: Cross-user job access prevention ──────────────────────────────

@pytest.mark.asyncio
async def test_cross_user_job_access_prevention(mock_celery_dispatch):
    user_a = await _create_test_user("user_a@omnicut.africa", tier="creator")
    user_b = await _create_test_user("user_b@omnicut.africa", tier="creator")

    # Create job owned by User A
    app.dependency_overrides[get_current_user] = lambda: user_a
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "Confidential commercial draft",
                "idempotency_key": f"key-a-{uuid.uuid4()}",
                "duration_seconds": 5.0,
            }
        )
        assert res.status_code == 201
        job_id = res.json()["id"]

    # User B attempts to access User A's job
    app.dependency_overrides[get_current_user] = lambda: user_b
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # GET status -> 404 Not Found (avoids leaking existence)
        get_res = await client.get(f"/api/v1/ai-video/jobs/{job_id}")
        assert get_res.status_code == 404
        assert "not found" in get_res.json()["detail"].lower()

        # POST cancel -> 404 Not Found
        cancel_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert cancel_res.status_code == 404


# ── Scenario 5: Job status retrieval ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_job_status_retrieval(mock_celery_dispatch):
    user = await _create_test_user("status_user@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        create_res = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "Lagos tech ecosystem conference keynote opening",
                "idempotency_key": f"key-stat-{uuid.uuid4()}",
                "duration_seconds": 5.0,
            }
        )
        job_id = create_res.json()["id"]

        fetch_res = await client.get(f"/api/v1/ai-video/jobs/{job_id}")
        assert fetch_res.status_code == 200
        data = fetch_res.json()
        assert data["id"] == job_id
        assert data["prompt"] == "Lagos tech ecosystem conference keynote opening"
        assert data["status"] == "QUEUED"
        assert data["progress_percentage"] == 0
        assert data["converted_currency"] == "NGN"


# ── Scenario 6: User-scoped pagination ────────────────────────────────────────

@pytest.mark.asyncio
async def test_user_scoped_pagination(mock_celery_dispatch):
    user_x = await _create_test_user("user_x@omnicut.africa", tier="pro")
    user_y = await _create_test_user("user_y@omnicut.africa", tier="pro")

    app.dependency_overrides[get_current_user] = lambda: user_x
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for i in range(5):
            await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": f"Clip number {i}",
                    "idempotency_key": f"key-page-{i}-{uuid.uuid4()}",
                    "duration_seconds": 5.0,
                }
            )

    # User Y creates 2 jobs
    app.dependency_overrides[get_current_user] = lambda: user_y
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for i in range(2):
            await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": f"User Y clip {i}",
                    "idempotency_key": f"key-y-{i}-{uuid.uuid4()}",
                    "duration_seconds": 5.0,
                }
            )

    # Verify User X pagination
    app.dependency_overrides[get_current_user] = lambda: user_x
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Page 1: limit 2
        p1 = await client.get("/api/v1/ai-video/jobs?limit=2&offset=0")
        assert p1.status_code == 200
        d1 = p1.json()
        assert d1["total"] == 5
        assert len(d1["items"]) == 2

        # Page 2: limit 2, offset 2
        p2 = await client.get("/api/v1/ai-video/jobs?limit=2&offset=2")
        assert p2.status_code == 200
        d2 = p2.json()
        assert len(d2["items"]) == 2

        # Page 3: offset 4
        p3 = await client.get("/api/v1/ai-video/jobs?limit=2&offset=4")
        assert p3.status_code == 200
        d3 = p3.json()
        assert len(d3["items"]) == 1

        # All items belong strictly to user_x
        for item in d1["items"] + d2["items"] + d3["items"]:
            assert item["user_id"] == user_x.id


# ── Scenario 7: Cancellation of a queued job ──────────────────────────────────

@pytest.mark.asyncio
async def test_cancellation_of_queued_job(mock_celery_dispatch):
    user = await _create_test_user("cancel_q@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        create_res = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "To be cancelled while queued",
                "idempotency_key": f"key-cq-{uuid.uuid4()}",
                "duration_seconds": 5.0,
            }
        )
        job_id = create_res.json()["id"]

        cancel_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "CANCELLED"

        # Verify DB state
        async with TestingSessionLocal() as session:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == job_id)
            res = await session.execute(stmt)
            job = res.scalars().first()
            assert job.status == "CANCELLED"


# ── Scenario 8: Cancellation during processing ────────────────────────────────

@pytest.mark.asyncio
async def test_cancellation_during_processing(mock_celery_dispatch):
    user = await _create_test_user("cancel_proc@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        create_res = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "Simulated in-flight processing job",
                "idempotency_key": f"key-cp-{uuid.uuid4()}",
                "duration_seconds": 5.0,
            }
        )
        job_id = create_res.json()["id"]

        # Advance job status directly to PROCESSING
        async with TestingSessionLocal() as session:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == job_id)
            res = await session.execute(stmt)
            job = res.scalars().first()
            job.transition_to(GenerationStatus.SUBMITTED.value)
            job.transition_to(GenerationStatus.PROCESSING.value, progress=35)
            await session.commit()

        # Cancel in-flight job
        cancel_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] in ("CANCELLING", "CANCELLED")


# ── Scenario 9: Cancellation after completion ─────────────────────────────────

@pytest.mark.asyncio
async def test_cancellation_after_completion(mock_celery_dispatch):
    user = await _create_test_user("cancel_done@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        create_res = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "Fully completed video job",
                "idempotency_key": f"key-cd-{uuid.uuid4()}",
                "duration_seconds": 5.0,
            }
        )
        job_id = create_res.json()["id"]

        # Advance job through full lifecycle to COMPLETED
        async with TestingSessionLocal() as session:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == job_id)
            res = await session.execute(stmt)
            job = res.scalars().first()
            job.transition_to(GenerationStatus.SUBMITTED.value)
            job.transition_to(GenerationStatus.PROCESSING.value)
            job.transition_to(GenerationStatus.DOWNLOADING.value)
            job.transition_to(GenerationStatus.VALIDATING.value)
            job.transition_to(GenerationStatus.COMPLETED.value, progress=100)
            await session.commit()

        # Attempt to cancel completed job: terminal state protection must preserve COMPLETED
        cancel_res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert cancel_res.status_code == 200
        data = cancel_res.json()
        assert data["status"] == "COMPLETED"
        assert "cannot be cancelled" in data["message"].lower()


# ── Scenario 10: Invalid prompts and generation parameters ────────────────────

@pytest.mark.asyncio
async def test_invalid_prompts_and_generation_parameters(mock_celery_dispatch):
    user = await _create_test_user("invalid_params@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Prompt too short
        r1 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "hi", "idempotency_key": "key-inv-12345"}
        )
        assert r1.status_code == 422

        # Negative prompt too long (> 500 chars)
        r2 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "valid prompt", "negative_prompt": "a" * 501, "idempotency_key": "key-inv-12346"}
        )
        assert r2.status_code == 422

        # Unsupported aspect ratio
        r3 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "valid prompt", "aspect_ratio": "21:9", "idempotency_key": "key-inv-12347"}
        )
        assert r3.status_code == 422

        # Unsupported duration (> 30s)
        r4 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "valid prompt", "duration_seconds": 60.0, "idempotency_key": "key-inv-12348"}
        )
        assert r4.status_code == 422

        # Unsupported model / provider
        r5 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "valid prompt", "model": "unsupported-model", "idempotency_key": "key-inv-12349"}
        )
        assert r5.status_code == 422


# ── Scenario 11: Missing or unauthorized input image ──────────────────────────

@pytest.mark.asyncio
async def test_missing_or_unauthorized_input_image(mock_celery_dispatch):
    user_owner = await _create_test_user("img_owner@omnicut.africa", tier="creator")
    user_attacker = await _create_test_user("img_attacker@omnicut.africa", tier="creator")

    async with TestingSessionLocal() as session:
        # User owner's image asset
        asset_img = Asset(
            id=str(uuid.uuid4()),
            user_id=user_owner.id,
            file_name="sunset.jpg",
            mime_type="image/jpeg",
            file_size_bytes=1024 * 100,
            storage_key="test/sunset.jpg",
        )
        # Non-image asset
        asset_video = Asset(
            id=str(uuid.uuid4()),
            user_id=user_attacker.id,
            file_name="clip.mp4",
            mime_type="video/mp4",
            file_size_bytes=1024 * 1000,
            storage_key="test/clip.mp4",
        )
        session.add_all([asset_img, asset_video])
        await session.commit()
        owner_img_id = asset_img.id
        attacker_vid_id = asset_video.id

    app.dependency_overrides[get_current_user] = lambda: user_attacker
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Non-existent asset ID -> 404
        r1 = await client.post(
            "/api/v1/ai-video/generate-from-image",
            json={
                "image_asset_id": str(uuid.uuid4()),
                "prompt": "Animate non-existent asset",
                "idempotency_key": f"key-img-err-{uuid.uuid4()}",
            }
        )
        assert r1.status_code == 404

        # Cross-user unauthorized asset ID -> 404 (does not leak other user's asset)
        r2 = await client.post(
            "/api/v1/ai-video/generate-from-image",
            json={
                "image_asset_id": owner_img_id,
                "prompt": "Attempting to animate another user's image",
                "idempotency_key": f"key-img-err2-{uuid.uuid4()}",
            }
        )
        assert r2.status_code == 404

        # Invalid asset MIME type (video instead of image) -> 400
        r3 = await client.post(
            "/api/v1/ai-video/generate-from-image",
            json={
                "image_asset_id": attacker_vid_id,
                "prompt": "Attempting to animate a video file as an image",
                "idempotency_key": f"key-img-err3-{uuid.uuid4()}",
            }
        )
        assert r3.status_code == 400


# ── Scenario 12: Quota available ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_quota_available(mock_celery_dispatch):
    user = await _create_test_user("quota_avail@omnicut.africa", tier="free")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Check initial quota: Free tier has 10.0s
        q0 = await client.get("/api/v1/ai-video/quota")
        assert q0.status_code == 200
        assert q0.json()["total_quota_seconds"] == 10.0
        assert q0.json()["remaining_seconds"] == 10.0
        assert q0.json()["reserved_seconds"] == 0.0

        # Submit 5s job
        sub = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "First 5s clip",
                "duration_seconds": 5.0,
                "idempotency_key": f"key-q-avail-{uuid.uuid4()}",
            }
        )
        assert sub.status_code == 201

        # Check updated quota
        q1 = await client.get("/api/v1/ai-video/quota")
        assert q1.status_code == 200
        assert q1.json()["reserved_seconds"] == 5.0
        assert q1.json()["remaining_seconds"] == 5.0
        assert q1.json()["active_jobs_count"] == 1


# ── Scenario 13: Quota exhausted ──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_quota_exhausted(mock_celery_dispatch):
    user = await _create_test_user("quota_exh@omnicut.africa", tier="free")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Job 1: 5s (remaining: 5s)
        r1 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "Job 1", "duration_seconds": 5.0, "idempotency_key": f"k1-{uuid.uuid4()}"}
        )
        assert r1.status_code == 201

        # Job 2: 5s (remaining: 0s)
        r2 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "Job 2", "duration_seconds": 5.0, "idempotency_key": f"k2-{uuid.uuid4()}"}
        )
        assert r2.status_code == 201

        # Job 3: 5s -> Quota exhausted (HTTP 429)
        r3 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "Job 3", "duration_seconds": 5.0, "idempotency_key": f"k3-{uuid.uuid4()}"}
        )
        assert r3.status_code == 429
        assert "quota exceeded" in r3.json()["detail"].lower()


# ── Scenario 14: Concurrent quota reservations ────────────────────────────────

@pytest.mark.asyncio
async def test_concurrent_quota_reservations():
    """
    Simulates race conditions where two operations attempt to reserve the final remaining
    quota slot simultaneously. Verifies that exactly one succeeds and the other is rejected.
    """
    user = await _create_test_user("concurrent_q@omnicut.africa", tier="free")  # 10s total quota

    # Occupy 5s first
    async with TestingSessionLocal() as session:
        await AIVideoService.reserve_and_create_generation(
            session,
            user_id=user.id,
            user_tier=user.tier,
            project_id=None,
            provider="mock",
            model="mock-video-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO,
            prompt="First allocated 5s",
            idempotency_key=f"k-conc-0-{uuid.uuid4()}",
            requested_duration=5.0,
        )
        await session.commit()

    # Now remaining quota is 5.0s. Launch two simultaneous attempts to reserve 5.0s.
    results = []

    async def attempt_reservation(key: str):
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
                    prompt="Competing 5s",
                    idempotency_key=key,
                    requested_duration=5.0,
                )
                await session.commit()
                return "SUCCESS"
            except QuotaExceededError:
                await session.rollback()
                return "QUOTA_EXCEEDED"

    k1 = f"k-conc-1-{uuid.uuid4()}"
    k2 = f"k-conc-2-{uuid.uuid4()}"

    res1, res2 = await asyncio.gather(attempt_reservation(k1), attempt_reservation(k2))
    outcomes = [res1, res2]
    assert "SUCCESS" in outcomes
    assert "QUOTA_EXCEEDED" in outcomes


# ── Scenario 15: Duplicate idempotency key ────────────────────────────────────

@pytest.mark.asyncio
async def test_duplicate_idempotency_key(mock_celery_dispatch):
    user = await _create_test_user("idem_dup@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        key = f"key-dedup-{uuid.uuid4()}"
        payload = {
            "prompt": "High fashion Lagos runway showcase",
            "duration_seconds": 5.0,
            "idempotency_key": key,
        }

        # Submission 1: Created (201)
        r1 = await client.post("/api/v1/ai-video/generate", json=payload)
        assert r1.status_code == 201
        job1 = r1.json()

        # Submission 2: Replay (200 OK, same job ID)
        r2 = await client.post("/api/v1/ai-video/generate", json=payload)
        assert r2.status_code == 200
        job2 = r2.json()
        assert job1["id"] == job2["id"]

        # Celery task should only have been dispatched ONCE
        assert mock_celery_dispatch.call_count == 1


# ── Scenario 16: Idempotency key reused with different request data ───────────

@pytest.mark.asyncio
async def test_idempotency_key_reused_with_different_request_data(mock_celery_dispatch):
    user = await _create_test_user("idem_mismatch@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        key = f"key-mismatch-{uuid.uuid4()}"

        # First request
        r1 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "Original prompt text", "duration_seconds": 5.0, "idempotency_key": key}
        )
        assert r1.status_code == 201

        # Second request with SAME key but DIFFERENT prompt
        r2 = await client.post(
            "/api/v1/ai-video/generate",
            json={"prompt": "Completely altered prompt text", "duration_seconds": 5.0, "idempotency_key": key}
        )
        assert r2.status_code == 409
        assert "different request data" in r2.json()["detail"].lower()


# ── Scenario 17: Duplicate requests do not reserve quota twice ────────────────

@pytest.mark.asyncio
async def test_duplicate_requests_do_not_reserve_quota_twice(mock_celery_dispatch):
    user = await _create_test_user("idem_quota@omnicut.africa", tier="free")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        key = f"key-nodup-q-{uuid.uuid4()}"
        payload = {"prompt": "Single job submission", "duration_seconds": 5.0, "idempotency_key": key}

        # First request consumes 5.0s reservation
        r1 = await client.post("/api/v1/ai-video/generate", json=payload)
        assert r1.status_code == 201

        # Repeat identical request 3 times
        for _ in range(3):
            r_rep = await client.post("/api/v1/ai-video/generate", json=payload)
            assert r_rep.status_code == 200

        # Verify quota: exactly 5.0s reserved, 5.0s remaining (NOT 0.0s!)
        q = await client.get("/api/v1/ai-video/quota")
        assert q.status_code == 200
        assert q.json()["reserved_seconds"] == 5.0
        assert q.json()["remaining_seconds"] == 5.0


# ── Scenario 18: Database commit and Celery dispatch failure handling ─────────

@pytest.mark.asyncio
async def test_celery_dispatch_failure_handling():
    user = await _create_test_user("dispatch_fail@omnicut.africa", tier="free")
    app.dependency_overrides[get_current_user] = lambda: user

    with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as mock_delay:
        mock_delay.side_effect = RuntimeError("Redis connection lost")

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Clip during broken broker",
                    "duration_seconds": 5.0,
                    "idempotency_key": f"key-disp-fail-{uuid.uuid4()}",
                }
            )
            assert res.status_code == 503
            assert "unavailable" in res.json()["detail"].lower()

            # Quota reservation must be released: status became FAILED
            q = await client.get("/api/v1/ai-video/quota")
            assert q.status_code == 200
            assert q.json()["reserved_seconds"] == 0.0
            assert q.json()["remaining_seconds"] == 10.0


# ── Scenario 19: Redis or rate-limiter failure handling ───────────────────────

@pytest.mark.asyncio
async def test_redis_or_rate_limiter_failure_handling():
    """Verifies that rate limiter handles Redis failures gracefully and falls back to in-memory."""
    with patch.object(settings, "RATE_LIMIT_ENABLED", True):
        limiter = HybridRateLimiter(requests_per_minute=2, prefix="test_fail")
        mock_redis = MagicMock()
        mock_redis.pipeline.side_effect = ConnectionError("Redis cluster unreachable")
        limiter._redis_client = mock_redis
        limiter._redis_tested = True

        # A mock FastAPI request
        req = MagicMock()
        req.client.host = "192.168.1.100"
        req.headers = {}

        # Should not raise exception; falls back to in-memory
        limiter(req)
        limiter(req)
        # 3rd request reaches limit in-memory
        with pytest.raises(Exception) as exc_info:
            limiter(req)
        assert "429" in str(exc_info.value) or "Rate limit exceeded" in str(exc_info.value)


# ── Scenario 20: Repeated status requests do not alter usage ──────────────────

@pytest.mark.asyncio
async def test_repeated_status_requests_do_not_alter_usage(mock_celery_dispatch):
    user = await _create_test_user("poll_user@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        create_res = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "Client polling video status",
                "duration_seconds": 5.0,
                "idempotency_key": f"key-poll-{uuid.uuid4()}",
            }
        )
        job_id = create_res.json()["id"]

        q_before = (await client.get("/api/v1/ai-video/quota")).json()

        # Poll status 10 times consecutively
        for _ in range(10):
            st = await client.get(f"/api/v1/ai-video/jobs/{job_id}")
            assert st.status_code == 200

        q_after = (await client.get("/api/v1/ai-video/quota")).json()
        assert q_before == q_after


# ── Scenario 21: Terminal-state protection ────────────────────────────────────

@pytest.mark.asyncio
async def test_terminal_state_protection(mock_celery_dispatch):
    user = await _create_test_user("terminal_prot@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    async with TestingSessionLocal() as session:
        gen = AIVideoGeneration(
            id=str(uuid.uuid4()),
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Terminal test",
            status=GenerationStatus.FAILED.value,
            idempotency_key=f"k-term-{uuid.uuid4()}",
            requested_duration=5.0,
        )
        session.add(gen)
        await session.commit()
        job_id = gen.id

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Cancel failed job
        res = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert res.status_code == 200
        assert res.json()["status"] == "FAILED"
        assert "cannot be cancelled" in res.json()["message"].lower()


# ── Scenario 22: No real provider calls ───────────────────────────────────────

@pytest.mark.asyncio
async def test_no_real_provider_calls(mock_celery_dispatch):
    """Asserts that default provider configuration is mock and no external hosts are touched."""
    user = await _create_test_user("no_real_calls@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "Offline verification test",
                "duration_seconds": 5.0,
                "idempotency_key": f"key-offline-{uuid.uuid4()}",
            }
        )
        assert res.status_code == 201
        data = res.json()
        assert data["provider"] == "mock"
        assert data["model"] == "mock-video-v1"


# ── Scenario 23: Safe error responses and logging ─────────────────────────────

@pytest.mark.asyncio
async def test_safe_error_responses_and_logging():
    app.dependency_overrides.pop(get_current_user, None)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/ai-video/jobs/non-existent-uuid-12345")
        # Should not leak internal server paths or stack trace
        assert res.status_code in [401, 404]
        text = res.text
        assert "password" not in text.lower()
        assert "secret" not in text.lower()
        assert "traceback" not in text.lower()


# ── Scenario 24: Existing API regression compatibility ────────────────────────

@pytest.mark.asyncio
async def test_existing_api_regression_compatibility():
    """Verifies that adding AI Video routes did not break core existing routes."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Health check
        h_res = await client.get("/health")
        assert h_res.status_code == 200
        assert h_res.json()["status"] == "healthy"

        # Payment plans check
        p_res = await client.get("/api/v1/payments/plans")
        assert p_res.status_code == 200
        assert len(p_res.json()) > 0


# ── Scenario 25: Deterministic Redis failure on distributed rate limiter ─────

@pytest.mark.asyncio
async def test_rate_limiter_fail_closed_on_redis_unavailable(mock_celery_dispatch):
    """
    Verifies that when Redis is unavailable, the distributed rate limiter on AI video generation
    strictly fails closed (HTTP 503 Service Unavailable) and refuses to allow in-memory bypass.
    """
    from apps.api.src.core.rate_limit import rate_limit_ai_video
    user = await _create_test_user("rate_fail_closed@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    with patch.object(settings, "RATE_LIMIT_ENABLED", True):
        # Reset rate limiter so it evaluates Redis connection (which is down on localhost in this env)
        rate_limit_ai_video.reset()

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Test fail-closed rate limiter",
                    "duration_seconds": 5.0,
                    "idempotency_key": f"key-rl-fail-{uuid.uuid4()}",
                }
            )
            # Must return 503 Service Unavailable, NOT 201 Created (no in-memory bypass allowed)
            assert res.status_code == 503
            assert "Rate limiting service is temporarily unavailable" in res.json()["detail"]
            assert "prevent distributed limit bypass" in res.json()["detail"]

        # Also test runtime pipeline failure when Redis was connected but throws mid-request
        rate_limit_ai_video.reset()
        mock_redis = MagicMock()
        mock_redis.pipeline.side_effect = Exception("Redis network partition during pipeline.execute")
        rate_limit_ai_video._redis_client = mock_redis
        rate_limit_ai_video._redis_tested = True

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Test pipeline failure fail-closed",
                    "duration_seconds": 5.0,
                    "idempotency_key": f"key-rl-pipe-{uuid.uuid4()}",
                }
            )
            assert res.status_code == 503
            assert "Rate limiting service encountered an error" in res.json()["detail"]
            assert "prevent distributed limit bypass" in res.json()["detail"]


# ── Scenario 26: Cancellation racing with completion concurrency ─────────────

@pytest.mark.asyncio
async def test_cancellation_racing_with_completion():
    """
    Verifies terminal-state mutual exclusion between worker completion and user cancellation:
    Sub-case A: Cancellation during active processing locks record into CANCELLED; worker detects
                terminal state and aborts completion transition, preserving quota release.
    Sub-case B: Worker completion before cancellation prevents cancellation from modifying COMPLETED status.
    Sub-case C: Finalization phase (VALIDATING) cannot be cancelled once generation output is downloaded.
    """
    from apps.worker.src.tasks.video_gen import run_video_generation_logic
    user = await _create_test_user("race_user@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    # Sub-case A: Job cancelled while worker is in PROCESSING
    async with TestingSessionLocal() as session:
        gen = AIVideoGeneration(
            id=str(uuid.uuid4()),
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Race test A",
            status=GenerationStatus.PROCESSING.value,
            provider_job_id="mock-txt-race-a",
            idempotency_key=f"k-race-a-{uuid.uuid4()}",
            requested_duration=5.0,
            attempt_count=1,
        )
        session.add(gen)
        await session.commit()
        job_a_id = gen.id

    # User requests cancellation of in-flight processing job
    async with TestingSessionLocal() as session:
        job, msg = await AIVideoService.cancel_generation(session, job_a_id, user.id)
        assert job.status in (GenerationStatus.CANCELLING.value, GenerationStatus.CANCELLED.value)

    # Worker executes cancellation handshake with provider
    worker_result = await run_video_generation_logic(generation_id=job_a_id)
    assert worker_result["status"] == GenerationStatus.CANCELLED.value

    # Verify DB record remains strictly CANCELLED and has no output_duration committed
    async with TestingSessionLocal() as session:
        stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == job_a_id)
        res = await session.execute(stmt)
        record = res.scalars().first()
        assert record.status == GenerationStatus.CANCELLED.value
        assert record.output_duration is None

    # Sub-case B: Completed job cannot be cancelled
    async with TestingSessionLocal() as session:
        gen_b = AIVideoGeneration(
            id=str(uuid.uuid4()),
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Race test B",
            status=GenerationStatus.COMPLETED.value,
            output_duration=5.0,
            idempotency_key=f"k-race-b-{uuid.uuid4()}",
            requested_duration=5.0,
            attempt_count=1,
        )
        session.add(gen_b)
        await session.commit()
        job_b_id = gen_b.id

    async with TestingSessionLocal() as session:
        job_b, msg_b = await AIVideoService.cancel_generation(session, job_b_id, user.id)
        assert job_b.status == GenerationStatus.COMPLETED.value
        assert "cannot be cancelled" in msg_b.lower()

    # Sub-case C: Job in VALIDATING phase cannot be cancelled
    async with TestingSessionLocal() as session:
        gen_c = AIVideoGeneration(
            id=str(uuid.uuid4()),
            user_id=user.id,
            provider="mock",
            model="mock-video-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Race test C",
            status=GenerationStatus.VALIDATING.value,
            idempotency_key=f"k-race-c-{uuid.uuid4()}",
            requested_duration=5.0,
            attempt_count=1,
        )
        session.add(gen_c)
        await session.commit()
        job_c_id = gen_c.id

    async with TestingSessionLocal() as session:
        job_c, msg_c = await AIVideoService.cancel_generation(session, job_c_id, user.id)
        assert job_c.status == GenerationStatus.VALIDATING.value
        assert "can no longer be cancelled" in msg_c.lower()


# ── Scenario 27: Repeated cancellation idempotency ───────────────────────────

@pytest.mark.asyncio
async def test_repeated_cancellation_idempotency(mock_celery_dispatch):
    """
    Verifies that calling cancel repeatedly on the same job is strictly idempotent
    and does not corrupt quota accounting (no double-release or negative reserved numbers).
    """
    user = await _create_test_user("repeat_cancel@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create a job with 5.0s duration
        sub = await client.post(
            "/api/v1/ai-video/generate",
            json={
                "prompt": "Test repeat cancel",
                "duration_seconds": 5.0,
                "idempotency_key": f"key-cancel-{uuid.uuid4()}",
            }
        )
        assert sub.status_code == 201
        job_id = sub.json()["id"]

        # Verify initial quota reservation: 5.0s reserved
        q0 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q0["reserved_seconds"] == 5.0

        # 1st cancel call: succeeds and releases quota
        c1 = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert c1.status_code == 200
        assert c1.json()["status"] == "CANCELLED"
        assert "released" in c1.json()["message"].lower()

        # Quota after 1st cancel: 0.0s reserved
        q1 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q1["reserved_seconds"] == 0.0

        # 2nd cancel call: idempotent terminal check
        c2 = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert c2.status_code == 200
        assert c2.json()["status"] == "CANCELLED"
        assert "already in terminal state" in c2.json()["message"].lower()

        # 3rd cancel call: idempotent terminal check
        c3 = await client.post(f"/api/v1/ai-video/jobs/{job_id}/cancel")
        assert c3.status_code == 200
        assert c3.json()["status"] == "CANCELLED"

        # Quota after 3rd cancel: strictly remains 0.0s reserved, exactly invariant
        q3 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q3["reserved_seconds"] == 0.0
        assert q3["used_seconds"] == 0.0


# ── Scenario 28: Duplicate Celery task delivery quota safety ─────────────────

@pytest.mark.asyncio
async def test_duplicate_celery_task_delivery_quota_safety():
    """
    Verifies that duplicate Celery task delivery (at-least-once message delivery)
    does not double-count duration or corrupt user quota accounting.
    """
    from apps.worker.src.tasks.video_gen import run_video_generation_logic
    user = await _create_test_user("dup_delivery@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user

    # 1. Create a generation job in QUEUED state
    async with TestingSessionLocal() as session:
        gen, _ = await AIVideoService.reserve_and_create_generation(
            session,
            user_id=user.id,
            user_tier=user.tier,
            project_id=None,
            provider="mock",
            model="mock-video-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO,
            prompt="Duplicate delivery test",
            idempotency_key=f"k-dup-del-{uuid.uuid4()}",
            requested_duration=5.0,
        )
        await session.commit()
        job_id = gen.id

    # 2. Worker executes 1st task delivery -> runs through pipeline to COMPLETED
    res1 = await run_video_generation_logic(generation_id=job_id, poll_interval_seconds=0.01)
    assert res1["status"] == GenerationStatus.COMPLETED.value
    assert res1["duration_seconds"] == 5.0

    # Verify quota after first delivery: exactly 5.0s used, 0.0s reserved
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        q1 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q1["used_seconds"] == 5.0
        assert q1["reserved_seconds"] == 0.0

    # 3. Worker receives duplicate 2nd task delivery for same job_id
    res2 = await run_video_generation_logic(generation_id=job_id, poll_interval_seconds=0.01)
    assert res2["status"] == GenerationStatus.COMPLETED.value
    assert res2.get("skipped") is True

    # Verify quota after duplicate delivery: strictly 5.0s used, NOT 10.0s
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        q2 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q2["used_seconds"] == 5.0
        assert q2["reserved_seconds"] == 0.0


# ── Scenario 29: Ambiguous Celery dispatch recovery ──────────────────────────

@pytest.mark.asyncio
async def test_ambiguous_celery_dispatch_recovery():
    """
    Demonstrates safe recovery from ambiguous Celery task dispatch outcomes:
    1. Celery broker drop during dispatch: API marks job FAILED (DISPATCH_FAILED) and releases quota reservation (HTTP 503).
    2. Client retry with identical idempotency key recovers cleanly: re-arms job to QUEUED, re-reserves quota, and re-dispatches (HTTP 201).
    3. Idempotent retry while job is active returns HTTP 200 without duplicate dispatch or quota reservation.
    4. Worker aborts safely with skipped=True if delayed task arrives for a DISPATCH_FAILED job.
    """
    from apps.worker.src.tasks.video_gen import run_video_generation_logic
    user = await _create_test_user("dispatch_rec@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: user
    idem_key = f"k-dispatch-rec-{uuid.uuid4()}"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Step 1: Simulate Celery broker drop on dispatch
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay", side_effect=Exception("Redis broker dropped connection")):
            res1 = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Dispatch failure test",
                    "duration_seconds": 5.0,
                    "idempotency_key": idem_key,
                }
            )
            assert res1.status_code == 503
            assert "temporarily unavailable" in res1.json()["detail"].lower()

        # Verify DB record is marked FAILED with DISPATCH_FAILED and quota reservation is 0
        q1 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q1["reserved_seconds"] == 0.0

        async with TestingSessionLocal() as session:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.idempotency_key == idem_key)
            job = (await session.execute(stmt)).scalars().first()
            assert job.status == GenerationStatus.FAILED.value
            assert job.last_error_code == "DISPATCH_FAILED"
            failed_job_id = job.id

        # Step 2: Delayed worker task arriving for DISPATCH_FAILED job aborts immediately
        worker_res = await run_video_generation_logic(generation_id=failed_job_id)
        assert worker_res["status"] == GenerationStatus.FAILED.value
        assert worker_res.get("skipped") is True

        # Step 3: Broker recovers; client retries with the exact same idempotency key
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as mock_delay:
            mock_delay.return_value = MagicMock(id="celery-recovered-123")
            res2 = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Dispatch failure test",
                    "duration_seconds": 5.0,
                    "idempotency_key": idem_key,
                }
            )
            assert res2.status_code == 201
            assert res2.json()["id"] == failed_job_id
            assert res2.json()["status"] == "QUEUED"
            mock_delay.assert_called_once_with(generation_id=failed_job_id)

        # Verify DB record is restored to QUEUED with attempt_count incremented to 2
        async with TestingSessionLocal() as session:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == failed_job_id)
            reloaded = (await session.execute(stmt)).scalars().first()
            assert reloaded.attempt_count == 2
            assert reloaded.status == GenerationStatus.QUEUED.value
            assert reloaded.last_error_code is None

        # Quota is now properly reserved for the re-queued job
        q2 = (await client.get("/api/v1/ai-video/quota")).json()
        assert q2["reserved_seconds"] == 5.0

        # Step 4: Client retries while job is in active QUEUED state -> returns 200 OK without re-dispatching
        with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as mock_delay2:
            res3 = await client.post(
                "/api/v1/ai-video/generate",
                json={
                    "prompt": "Dispatch failure test",
                    "duration_seconds": 5.0,
                    "idempotency_key": idem_key,
                }
            )
            assert res3.status_code == 200
            assert res3.json()["id"] == failed_job_id
            mock_delay2.assert_not_called()

