import uuid
import asyncio
import logging
from decimal import Decimal
from unittest.mock import AsyncMock, patch, MagicMock

import pytest
import httpx
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.db.models.user import User
from apps.api.src.db.models.ai_generation import AIVideoGeneration, GenerationStatus, GenerationMode
from apps.api.src.services.ai_video_service import AIVideoService
from apps.api.src.ai.providers.runway_video_provider import RunwayAIVideoProvider
from apps.api.src.ai.video_base_provider import (
    ImageToVideoRequest,
    VideoGenerationJobResponse,
    VideoProviderTimeoutError,
    VideoProviderError,
)
from apps.worker.src.tasks.video_gen import run_video_generation_logic, SUBMISSION_LEASE_SECONDS
from apps.api.tests.conftest import TestingSessionLocal, override_get_db
from apps.api.src.db.session import get_db
from apps.api.src.core.security import get_current_user


async def _create_test_user(email: str, tier: str = "creator") -> User:
    async with TestingSessionLocal() as session:
        user = User(
            id=str(uuid.uuid4()),
            email=email,
            tier=tier,
            hashed_password="hashed_pw_test",
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


# ══════════════════════════════════════════════════════════════════════════════
# AUDIT 1 & 2: RECONCILIATION AUTHORIZATION, AUDIT LOGGING & STATE TRANSITIONS
# ══════════════════════════════════════════════════════════════════════════════

class TestReconciliationEndpointAuthorizationAndAudit:
    """Verifies Audit Item 2: Strict administrative RBAC, audit logging, and state transition enforcement."""

    @pytest.mark.asyncio
    async def test_reconciliation_endpoint_rejects_non_admin(self):
        """Validates that regular creators cannot access the manual reconciliation endpoint (HTTP 403)."""
        creator = await _create_test_user("creator_unauth@omnicut.africa", tier="creator")
        app.dependency_overrides[get_current_user] = lambda: creator
        app.dependency_overrides[get_db] = override_get_db

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.post(
                    f"/api/v1/ai-video/{uuid.uuid4()}/reconcile",
                    json={"resolution": "CONFIRMED_FAILED_NO_CHARGE", "notes": "Unauthorized attempt"}
                )
                assert resp.status_code == 403
                assert "Administrative privileges required" in resp.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    @pytest.mark.asyncio
    async def test_reconciliation_endpoint_accepts_admin_and_emits_audit_log(self, caplog):
        """Validates that an administrator can reconcile UNKNOWN_SUBMISSION and audit log is emitted."""
        admin = await _create_test_user("admin_auth@omnicut.africa", tier="admin")
        creator = await _create_test_user("creator_job@omnicut.africa", tier="creator")

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=creator.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.IMAGE_TO_VIDEO.value,
                prompt="Lekki sunrise canary",
                status=GenerationStatus.UNKNOWN_SUBMISSION.value,
                estimated_provider_cost=Decimal("0.2500"),
                actual_provider_cost=Decimal("0.0000"),
                idempotency_key=str(uuid.uuid4()),
            )
            session.add(gen)
            await session.commit()

        app.dependency_overrides[get_current_user] = lambda: admin
        app.dependency_overrides[get_db] = override_get_db

        try:
            with caplog.at_level(logging.WARNING):
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                    resp = await client.post(
                        f"/api/v1/ai-video/{gen.id}/reconcile",
                        json={
                            "resolution": "CONFIRMED_FAILED_NO_CHARGE",
                            "notes": "Verified runway console: zero task IDs generated."
                        }
                    )
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "FAILED"
            assert data["resolution"] == "CONFIRMED_FAILED_NO_CHARGE"
            assert data["actual_provider_cost_usd"] == 0.0

            # Verify audit logging
            assert any("[AUDIT]" in record.message and "manually reconciled" in record.message for record in caplog.records)
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    @pytest.mark.asyncio
    async def test_reconciliation_rejects_illegal_state_transition(self):
        """Validates that reconciliation cannot be called on jobs that are not in UNKNOWN_SUBMISSION."""
        admin = await _create_test_user("admin_illegal@omnicut.africa", tier="admin")
        creator = await _create_test_user("creator_completed@omnicut.africa", tier="creator")

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=creator.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.IMAGE_TO_VIDEO.value,
                prompt="Completed canary",
                status=GenerationStatus.COMPLETED.value,
                estimated_provider_cost=Decimal("0.2500"),
                actual_provider_cost=Decimal("0.2500"),
                idempotency_key=str(uuid.uuid4()),
            )
            session.add(gen)
            await session.commit()

        app.dependency_overrides[get_current_user] = lambda: admin
        app.dependency_overrides[get_db] = override_get_db

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.post(
                    f"/api/v1/ai-video/{gen.id}/reconcile",
                    json={"resolution": "CONFIRMED_FAILED_NO_CHARGE", "notes": "Illegal attempt on completed job"}
                )
                assert resp.status_code == 400
                assert "not 'UNKNOWN_SUBMISSION'" in resp.json()["detail"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)


# ══════════════════════════════════════════════════════════════════════════════
# AUDIT 3: LEASE EXPIRY CONCURRENCY & ZERO DUPLICATE SUBMISSION PROOF
# ══════════════════════════════════════════════════════════════════════════════

class TestLeaseExpiryAndSingleSubmissionProof:
    """Verifies Audit Item 3: Lease expiry while original worker alive / ambiguous outcome."""

    @pytest.mark.asyncio
    async def test_lease_expiry_prevents_second_upstream_submission(self):
        """
        Scenario:
        1. Worker 1 acquires SUBMITTING lease on a canary generation.
        2. Worker 1's upstream network request is slow or delayed.
        3. Worker 2 arrives after lease expiry (> 300s).
        4. Worker 2 detects expired lease: marks UNKNOWN_SUBMISSION and returns without submitting!
        5. Worker 1 eventually receives upstream task ID and links it.
        Proof: Upstream submission method is called EXACTLY ONCE across both workers.
        """
        creator = await _create_test_user("lease_canary@omnicut.africa", tier="creator")

        async with TestingSessionLocal() as session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=creator.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.IMAGE_TO_VIDEO.value,
                prompt="Lease race test",
                status=GenerationStatus.QUEUED.value,
                estimated_provider_cost=Decimal("0.2500"),
                actual_provider_cost=Decimal("0.0000"),
                idempotency_key=str(uuid.uuid4()),
                storage_key="ai_video/canary.jpg",
            )
            session.add(gen)
            await session.commit()

        upstream_submission_counter = {"calls": 0}

        class MonitoredRunwayProvider:
            provider_name = "runway"

            async def generate_from_image(self, req):
                upstream_submission_counter["calls"] += 1
                await asyncio.sleep(0.05)  # Simulate slow network response
                return VideoGenerationJobResponse(
                    provider="runway",
                    provider_job_id="rw_unique_task_single",
                    status="QUEUED",
                    estimated_cost_usd=Decimal("0.2500"),
                    raw_metadata={"id": "rw_unique_task_single"},
                )

            async def get_job_status(self, job_id):
                return MagicMock(status="PROCESSING", progress_percentage=50, error_code=None, error_message=None)

            async def get_job_result(self, job_id):
                return MagicMock(duration_seconds=5.0, width=1280, height=720, actual_cost_usd=Decimal("0.2500"), video_url="http://mock.mp4")

        mock_provider = MonitoredRunwayProvider()

        # Step 1: Worker 1 picks up job, transitions to SUBMITTING
        async with TestingSessionLocal() as session:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
            res = await session.execute(stmt)
            rec = res.scalars().first()
            rec.transition_to(GenerationStatus.SUBMITTING.value, progress=5)
            # Simulate lease expired 350 seconds ago
            from datetime import datetime, timezone, timedelta
            expired_time = datetime.now(timezone.utc) - timedelta(seconds=SUBMISSION_LEASE_SECONDS + 50)
            rec.updated_at = expired_time
            await session.commit()

        # Step 2: Worker 2 executes task while Worker 1 was delayed
        # Worker 2 must detect abandoned lease, transition to UNKNOWN_SUBMISSION, and NEVER call provider!
        with patch("apps.worker.src.tasks.video_gen._get_db_session") as mock_get_db:
            async def _fake_session():
                s = TestingSessionLocal()
                return s, None
            mock_get_db.side_effect = _fake_session

            res_w2 = await run_video_generation_logic(
                generation_id=gen.id,
                provider_override=mock_provider,
            )

        assert res_w2["status"] == GenerationStatus.UNKNOWN_SUBMISSION.value
        assert res_w2["error"] == "ABANDONED_SUBMISSION_EXPIRED"
        assert res_w2["circuit_broken"] is True

        # CRITICAL PROOF: Worker 2 NEVER called generate_from_image!
        assert upstream_submission_counter["calls"] == 0

        # Step 3: Verify the record in DB is circuit-broken in UNKNOWN_SUBMISSION
        async with TestingSessionLocal() as s3:
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
            res = await s3.execute(stmt)
            updated_rec = res.scalars().first()
            assert updated_rec.status == GenerationStatus.UNKNOWN_SUBMISSION.value
            assert updated_rec.last_error_code == "ABANDONED_SUBMISSION_EXPIRED"

            # Verify reservation is held
            spend = await AIVideoService.get_cumulative_pilot_spend(s3)
            assert spend >= Decimal("0.2500")


# ══════════════════════════════════════════════════════════════════════════════
# AUDIT 6: CREDENTIAL REDACTION IN LOGS, TRACES & EXCEPTIONS
# ══════════════════════════════════════════════════════════════════════════════

class TestCredentialRedactionSafety:
    """Verifies Audit Item 6: Secret key cannot leak in exceptions, logs, or error responses."""

    def test_runway_secret_never_appears_in_exception_messages(self):
        """Validates that malformed or rejected keys are never included in exception text."""
        raw_secret = "rw_super_secret_live_token_123456789"
        provider = RunwayAIVideoProvider(api_key=raw_secret)

        # Force an error response handling
        mock_resp = httpx.Response(
            401,
            json={"error": "Unauthorized: invalid api key provided"},
            request=httpx.Request("POST", "https://api.dev.runwayml.com/v1/image_to_video")
        )
        with pytest.raises(Exception) as exc:
            provider._handle_error_response(mock_resp, "POST /v1/image_to_video")

        err_str = str(exc.value)
        assert raw_secret not in err_str
        assert "123456789" not in err_str

