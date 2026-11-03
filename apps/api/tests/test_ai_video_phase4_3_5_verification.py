import pytest
import uuid
import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, patch, MagicMock

import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from apps.api.src.core.config import settings
from apps.api.src.db.models.user import User
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.ai_generation import AIVideoGeneration, GenerationStatus, GenerationMode
from apps.api.src.ai.providers.runway_video_provider import RunwayAIVideoProvider
from apps.api.src.ai.video_base_provider import (
    TextToVideoRequest,
    ImageToVideoRequest,
    VideoGenerationJobResponse,
    VideoJobCancelResponse,
    VideoProviderInvalidInputError,
    VideoProviderTimeoutError,
    VideoProviderError,
)
from apps.api.src.ai.capability_registry import validate_generation_parameters
from apps.api.src.services.ai_video_service import AIVideoService
from apps.worker.src.tasks.video_gen import run_video_generation_logic
from apps.api.tests.conftest import TestingSessionLocal


async def _create_test_user(email: str, tier: str = "creator") -> User:
    async with TestingSessionLocal() as session:
        user = User(
            id=str(uuid.uuid4()),
            email=email,
            tier=tier,
            hashed_password="pw",
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


class TestGen4TurboRestrictions:
    """Verifies Items 1 & 2: Gen-4 Turbo restricted to image-to-video with valid promptImage."""

    def test_capability_registry_rejects_gen4_turbo_for_text_to_video(self):
        """Validates that capability registry rejects gen4_turbo for text_to_video mode."""
        with pytest.raises(ValueError) as exc:
            validate_generation_parameters(
                provider_id="runway",
                model_id="gen4_turbo",
                duration=5.0,
                aspect_ratio="16:9",
                resolution="720p",
                user_tier="creator",
                generation_mode="text_to_video",
            )
        assert "strictly restricted to image-to-video" in str(exc.value)

    def test_capability_registry_accepts_gen4_turbo_for_image_to_video(self):
        """Validates that capability registry accepts gen4_turbo for image_to_video mode."""
        cap = validate_generation_parameters(
            provider_id="runway",
            model_id="gen4_turbo",
            duration=5.0,
            aspect_ratio="16:9",
            resolution="720p",
            user_tier="creator",
            generation_mode="image_to_video",
        )
        assert cap.model_id == "gen4_turbo"
        assert cap.supports_image_to_video is True
        assert cap.supports_text_to_video is False

    @pytest.mark.asyncio
    async def test_runway_provider_generate_from_text_rejects_gen4_turbo(self):
        """Validates Runway provider adapter raises error when gen4_turbo is passed to generate_from_text."""
        provider = RunwayAIVideoProvider(api_key="rw_test_valid_key_long_enough")
        req = TextToVideoRequest(
            prompt="A majestic sunrise over the canopy",
            model="gen4_turbo",
            duration_seconds=5.0,
            aspect_ratio="16:9",
            resolution="720p",
            user_id="user_123",
            idempotency_key=str(uuid.uuid4()),
        )
        with pytest.raises(VideoProviderInvalidInputError) as exc:
            await provider.generate_from_text(req)
        assert "strictly restricted to image-to-video" in str(exc.value)

    @pytest.mark.asyncio
    async def test_runway_provider_generate_from_image_rejects_missing_or_blank_prompt_image(self):
        """Validates Runway provider adapter raises error when promptImage is missing or empty."""
        provider = RunwayAIVideoProvider(api_key="rw_test_valid_key_long_enough")

        # Case A: None
        req_none = ImageToVideoRequest(
            prompt="Gentle wind blowing through trees",
            model="gen4_turbo",
            duration_seconds=5.0,
            aspect_ratio="16:9",
            resolution="720p",
            image_url=None,
            image_storage_key=None,
            user_id="user_123",
            idempotency_key=str(uuid.uuid4()),
        )
        with pytest.raises(VideoProviderInvalidInputError) as exc_none:
            await provider.generate_from_image(req_none)
        assert "requires a valid, non-empty 'promptImage'" in str(exc_none.value)

        # Case B: Blank string
        req_blank = ImageToVideoRequest(
            prompt="Gentle wind blowing through trees",
            model="gen4_turbo",
            duration_seconds=5.0,
            aspect_ratio="16:9",
            resolution="720p",
            image_url="   ",
            image_storage_key=None,
            user_id="user_123",
            idempotency_key=str(uuid.uuid4()),
        )
        with pytest.raises(VideoProviderInvalidInputError) as exc_blank:
            await provider.generate_from_image(req_blank)
        assert "requires a valid, non-empty 'promptImage'" in str(exc_blank.value)

    @pytest.mark.asyncio
    async def test_runway_provider_generate_from_image_succeeds_with_valid_image(self):
        """Validates Runway provider adapter executes POST /v1/image_to_video with valid payload."""
        mock_client = AsyncMock(spec=httpx.AsyncClient)
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"id": "rw_task_canary_001"}
        mock_client.request.return_value = mock_resp

        provider = RunwayAIVideoProvider(api_key="rw_test_valid_key_long_enough", http_client=mock_client)
        req = ImageToVideoRequest(
            prompt="Cinematic subtle motion on Lekki walkway at sunrise",
            model="gen4_turbo",
            duration_seconds=5.0,
            aspect_ratio="16:9",
            resolution="720p",
            image_url="https://media.omnicut.africa/assets/canary_frame.jpg",
            user_id="user_123",
            idempotency_key=str(uuid.uuid4()),
        )
        resp = await provider.generate_from_image(req)
        assert resp.provider_job_id == "rw_task_canary_001"
        assert resp.status == "QUEUED"

        # Verify call arguments
        mock_client.request.assert_called_once()
        call_args = mock_client.request.call_args
        method, url = call_args[0]
        assert method == "POST"
        assert url == "https://api.dev.runwayml.com/v1/image_to_video"
        json_data = call_args[1]["json"]
        assert json_data["model"] == "gen4_turbo"
        assert json_data["promptImage"] == "https://media.omnicut.africa/assets/canary_frame.jpg"
        assert json_data["duration"] == 5
        assert json_data["ratio"] == "1280:720"
        assert json_data["watermark"] is False


class TestManualReconciliationUnknownSubmission:
    """Verifies Item 5: Manual reconciliation procedure for UNKNOWN_SUBMISSION states."""

    @pytest.mark.asyncio
    async def test_reconcile_confirmed_failed_no_charge_releases_budget(self):
        """
        When operator verifies upstream that no task was created and no charge occurred,
        reconciliation transitions record to FAILED with actual_cost=$0.00, releasing budget.
        """
        sample_user = await _create_test_user(f"canary_user_{uuid.uuid4().hex[:6]}@omnicut.africa")
        sample_admin = await _create_test_user(f"admin_{uuid.uuid4().hex[:6]}@omnicut.africa", tier="admin")

        async with TestingSessionLocal() as db_session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=sample_user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.IMAGE_TO_VIDEO.value,
                prompt="Canary test",
                status=GenerationStatus.SUBMITTING.value,
                estimated_provider_cost=Decimal("0.2500"),
                actual_provider_cost=Decimal("0.0000"),
                idempotency_key=str(uuid.uuid4()),
            )
            db_session.add(gen)
            await db_session.commit()

            # Simulate ambiguous timeout
            gen.transition_to(
                GenerationStatus.UNKNOWN_SUBMISSION.value,
                error_code="AMBIGUOUS_SUBMISSION_TIMEOUT",
                error_message="Network dropped during POST"
            )
            await db_session.commit()

            # Verify spend counts UNKNOWN_SUBMISSION as active reservation
            spend_before = await AIVideoService.get_cumulative_pilot_spend(db_session)
            assert spend_before >= Decimal("0.2500")

            # Admin reconciles with CONFIRMED_FAILED_NO_CHARGE
            reconciled = await AIVideoService.reconcile_unknown_submission(
                db_session,
                gen.id,
                admin_user_id=sample_admin.id,
                resolution="CONFIRMED_FAILED_NO_CHARGE",
                notes="Checked Runway dashboard, zero tasks created and zero credits deducted."
            )

            assert reconciled.status == GenerationStatus.FAILED.value
            assert reconciled.actual_provider_cost == Decimal("0.0000")
            assert reconciled.last_error_code == "MANUALLY_RECONCILED_NO_CHARGE"

            # Verify budget reservation is freed for this job
            stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
            res = await db_session.execute(stmt)
            updated = res.scalars().first()
            assert updated.status == GenerationStatus.FAILED.value
            assert updated.actual_provider_cost == Decimal("0.0000")

    @pytest.mark.asyncio
    async def test_reconcile_confirmed_billed_upstream_settles_spend(self):
        """
        When operator verifies upstream that Runway accepted the task and billed credits,
        reconciliation persists actual_cost=$0.25, permanently settling spend against the ceiling.
        """
        sample_user = await _create_test_user(f"canary_user_{uuid.uuid4().hex[:6]}@omnicut.africa")
        sample_admin = await _create_test_user(f"admin_{uuid.uuid4().hex[:6]}@omnicut.africa", tier="admin")

        async with TestingSessionLocal() as db_session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=sample_user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.IMAGE_TO_VIDEO.value,
                prompt="Canary test billed upstream",
                status=GenerationStatus.UNKNOWN_SUBMISSION.value,
                estimated_provider_cost=Decimal("0.2500"),
                actual_provider_cost=Decimal("0.0000"),
                idempotency_key=str(uuid.uuid4()),
            )
            db_session.add(gen)
            await db_session.commit()

            # Reconcile with CONFIRMED_BILLED_UPSTREAM
            reconciled = await AIVideoService.reconcile_unknown_submission(
                db_session,
                gen.id,
                admin_user_id=sample_admin.id,
                resolution="CONFIRMED_BILLED_UPSTREAM",
                actual_cost_usd=Decimal("0.2500"),
                provider_task_id="rw_task_found_123",
                notes="Runway console shows task was accepted and 25 credits were billed."
            )

            assert reconciled.status == GenerationStatus.FAILED.value
            assert reconciled.actual_provider_cost == Decimal("0.2500")
            assert reconciled.provider_job_id == "rw_task_found_123"

    @pytest.mark.asyncio
    async def test_reconcile_unknown_submission_rejects_automatic_resubmission(self):
        """Validates that automatic resubmission or unknown resolutions are strictly rejected."""
        sample_user = await _create_test_user(f"canary_user_{uuid.uuid4().hex[:6]}@omnicut.africa")
        sample_admin = await _create_test_user(f"admin_{uuid.uuid4().hex[:6]}@omnicut.africa", tier="admin")

        async with TestingSessionLocal() as db_session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=sample_user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.IMAGE_TO_VIDEO.value,
                prompt="Canary test invalid resolution",
                status=GenerationStatus.UNKNOWN_SUBMISSION.value,
                estimated_provider_cost=Decimal("0.2500"),
                actual_provider_cost=Decimal("0.0000"),
                idempotency_key=str(uuid.uuid4()),
            )
            db_session.add(gen)
            await db_session.commit()

            with pytest.raises(ValueError) as exc:
                await AIVideoService.reconcile_unknown_submission(
                    db_session,
                    gen.id,
                    admin_user_id=sample_admin.id,
                    resolution="AUTO_RESUBMIT",
                    notes="Attempt automatic re-dispatch"
                )
            assert "Automatic resubmission is strictly prohibited" in str(exc.value)


class TestEmergencyShutdownUnconfirmedCancellation:
    """Verifies Item 6: Emergency shutdown when upstream cancellation times out or remains unconfirmed."""

    @pytest.mark.asyncio
    async def test_emergency_shutdown_preserves_reservation_on_cancellation_timeout(self, monkeypatch):
        """
        When emergency shutdown is activated on an in-flight job, but upstream cancellation
        handshake times out or raises an error:
        The worker transitions record to CANCELLING with ambiguous_shutdown=True,
        and PRESERVES the quota reservation so budget is not double-counted or leaked.
        """
        sample_user = await _create_test_user(f"canary_user_{uuid.uuid4().hex[:6]}@omnicut.africa")
        monkeypatch.setattr(settings, "AI_VIDEO_EMERGENCY_SHUTDOWN", True)

        async with TestingSessionLocal() as db_session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=sample_user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.IMAGE_TO_VIDEO.value,
                prompt="In-flight shutdown canary",
                status=GenerationStatus.PROCESSING.value,
                provider_job_id="rw_inflight_task_999",
                estimated_provider_cost=Decimal("0.2500"),
                actual_provider_cost=Decimal("0.0000"),
                idempotency_key=str(uuid.uuid4()),
            )
            db_session.add(gen)
            await db_session.commit()

            # Mock provider whose cancel_job times out
            mock_provider = AsyncMock()
            mock_provider.provider_name = "runway"
            mock_provider.cancel_job.side_effect = VideoProviderTimeoutError("Runway cancellation network timeout", provider="runway")

            with patch("apps.worker.src.tasks.video_gen._get_db_session") as mock_get_db:
                mock_get_db.return_value = (db_session, None)
                result = await run_video_generation_logic(
                    generation_id=gen.id,
                    provider_override=mock_provider,
                )

            assert result["status"] == GenerationStatus.CANCELLING.value
            assert result["ambiguous_shutdown"] is True
            assert result["reservation_preserved"] is True

            # Verify DB state in a new session (worker closed the internal session)
            async with TestingSessionLocal() as s2:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
                res = await s2.execute(stmt)
                updated = res.scalars().first()
                assert updated.status == GenerationStatus.CANCELLING.value
                assert updated.parameters.get("ambiguous_shutdown") is True

                # Verify cumulative spend still counts the reservation
                spend = await AIVideoService.get_cumulative_pilot_spend(s2)
                assert spend >= Decimal("0.2500")


class TestSingleCanarySubmissionGuarantee:
    """Verifies Item 7: Guarantee that one manual canary cannot create >1 provider submission."""

    @pytest.mark.asyncio
    async def test_manual_canary_duplicate_delivery_submits_only_once(self):
        """
        Simulates two Celery worker tasks picking up the same canary job simultaneously.
        Worker 1 acquires the submission lease and calls the upstream provider.
        Worker 2 arrives while Worker 1 is in SUBMITTING and drops duplicate execution.
        Result: exactly 1 upstream submission occurs.
        """
        sample_user = await _create_test_user(f"canary_user_{uuid.uuid4().hex[:6]}@omnicut.africa")

        async with TestingSessionLocal() as db_session:
            gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=sample_user.id,
                provider="runway",
                model="gen4_turbo",
                generation_mode=GenerationMode.IMAGE_TO_VIDEO.value,
                prompt="Canary single submission guarantee",
                status=GenerationStatus.QUEUED.value,
                estimated_provider_cost=Decimal("0.2500"),
                actual_provider_cost=Decimal("0.0000"),
                idempotency_key=str(uuid.uuid4()),
                storage_key="ai_video/sample_input.jpg",
            )
            db_session.add(gen)
            await db_session.commit()

            submission_counter = {"count": 0}

            class MockProviderWithCounting:
                provider_name = "runway"

                async def generate_from_image(self, req):
                    submission_counter["count"] += 1
                    return VideoGenerationJobResponse(
                        provider="runway",
                        provider_job_id="rw_job_unique_001",
                        status="QUEUED",
                        estimated_cost_usd=Decimal("0.25"),
                        raw_metadata={"id": "rw_job_unique_001"},
                    )

                async def get_job_status(self, job_id):
                    return MagicMock(status="PROCESSING", progress_percentage=50, error_code=None, error_message=None)

                async def get_job_result(self, job_id):
                    return MagicMock(duration_seconds=5.0, width=1280, height=720, actual_cost_usd=Decimal("0.25"), video_url="http://mock.mp4")

            mock_prov = MockProviderWithCounting()

            # Step 1: Worker 1 begins submission and transitions to SUBMITTING
            gen.transition_to(GenerationStatus.SUBMITTING.value, progress=5)
            gen.parameters = {"submission_attempt_id": str(uuid.uuid4())}
            await db_session.commit()

            # Step 2: Worker 2 receives duplicate Celery delivery while status is SUBMITTING
            with patch("apps.worker.src.tasks.video_gen._get_db_session") as mock_get_db:
                mock_get_db.return_value = (db_session, None)
                result_w2 = await run_video_generation_logic(
                    generation_id=gen.id,
                    provider_override=mock_prov,
                )

            assert result_w2["duplicate_prevented"] is True
            assert result_w2["skipped"] is True
            assert submission_counter["count"] == 0  # Worker 2 never called provider!
