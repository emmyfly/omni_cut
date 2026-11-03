import os
import uuid
import time
import asyncio
import subprocess
import tempfile
import multiprocessing
from decimal import Decimal
from typing import List, Dict, Any, Tuple

import pytest
from sqlalchemy import select, text, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from apps.api.src.core.config import settings, load_runtime_secret
from apps.api.src.db.models.user import User
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
)
from apps.api.src.services.ai_video_service import (
    AIVideoService,
    PilotBudgetExceededError,
    EmergencyShutdownActiveError,
    IdempotencyConflictError,
    PILOT_BUDGET_ADVISORY_LOCK_ID,
)
from apps.api.src.ai.providers.runway_video_provider import RunwayAIVideoProvider
from apps.api.src.ai.video_base_provider import VideoProviderAuthenticationError
from apps.api.tests.conftest import override_get_db

from apps.worker.src.tasks.video_gen import (
    get_video_provider,
    run_video_generation_logic,
)
from apps.api.src.core.logging_sanitizer import redact_secrets

POSTGRES_STAGING_URL = "postgresql+asyncpg://postgres:postgres@localhost:5439/test_omnicut"


async def check_staging_postgres_available() -> bool:
    try:
        engine = create_async_engine(POSTGRES_STAGING_URL, connect_args={"timeout": 3})
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1;"))
        await engine.dispose()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture
async def pg_staging_session():
    """Provides an isolated AsyncSession bound to the real PostgreSQL container on port 5439."""
    if not await check_staging_postgres_available():
        pytest.skip("PostgreSQL staging container not reachable at localhost:5439")

    engine = create_async_engine(POSTGRES_STAGING_URL, pool_size=10, max_overflow=20)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    # Clean existing test data before fixture run
    async with session_factory() as session:
        await session.execute(text("DELETE FROM ai_video_generations;"))
        await session.execute(text("DELETE FROM users WHERE email LIKE '%staging_test_%';"))
        await session.commit()

    async with session_factory() as session:
        yield session

    # Cleanup after test
    async with session_factory() as session:
        await session.execute(text("DELETE FROM ai_video_generations;"))
        await session.execute(text("DELETE FROM users WHERE email LIKE '%staging_test_%';"))
        await session.commit()
    await engine.dispose()


@pytest.fixture
async def staging_test_user(pg_staging_session: AsyncSession):
    user_id = str(uuid.uuid4())
    user = User(
        id=user_id,
        email=f"staging_test_{user_id[:8]}@example.com",
        hashed_password="staging_test_hashed_password",
        is_active=True,
        is_superuser=False,
        tier="pro",
    )
    pg_staging_session.add(user)
    await pg_staging_session.commit()
    await pg_staging_session.refresh(user)
    return user


class TestPostgresAdvisoryLockConcurrency:
    """
    TASK 2 — POSTGRESQL CONCURRENCY VERIFICATION
    Validates PostgreSQL advisory-lock concurrency and serialization using real containerized PostgreSQL 16.
    """

    @pytest.mark.asyncio
    async def test_pg_advisory_lock_mutual_exclusion(self):
        """Verifies that pg_advisory_xact_lock(849204819) blocks a second session until the first transaction finishes."""
        if not await check_staging_postgres_available():
            pytest.skip("PostgreSQL staging container not reachable at localhost:5439")

        engine = create_async_engine(POSTGRES_STAGING_URL)
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        order_events: List[str] = []
        lock_times: Dict[str, float] = {}

        async def worker_1():
            async with session_factory() as s1:
                await s1.execute(text(f"SELECT pg_advisory_xact_lock({PILOT_BUDGET_ADVISORY_LOCK_ID});"))
                order_events.append("worker_1_locked")
                lock_times["worker_1_acquired"] = time.monotonic()
                await asyncio.sleep(0.3)
                order_events.append("worker_1_before_commit")
                lock_times["worker_1_commit_start"] = time.monotonic()
                await s1.commit()
                order_events.append("worker_1_committed")

        async def worker_2():
            await asyncio.sleep(0.05)  # Ensure worker 1 acquires lock first
            async with session_factory() as s2:
                order_events.append("worker_2_attempting_lock")
                lock_times["worker_2_attempt"] = time.monotonic()
                await s2.execute(text(f"SELECT pg_advisory_xact_lock({PILOT_BUDGET_ADVISORY_LOCK_ID});"))
                order_events.append("worker_2_acquired_lock")
                lock_times["worker_2_acquired"] = time.monotonic()
                await s2.commit()

        await asyncio.gather(worker_1(), worker_2())
        await engine.dispose()

        # Worker 2 must not acquire lock while worker 1 holds it
        w1_before_commit = order_events.index("worker_1_before_commit")
        w2_acquire_idx = order_events.index("worker_2_acquired_lock")
        assert w1_before_commit < w2_acquire_idx, f"Lock concurrency violated: events were {order_events}"
        assert lock_times["worker_2_acquired"] >= lock_times["worker_1_commit_start"]

    @pytest.mark.asyncio
    async def test_concurrent_budget_reservations_real_postgres(self, staging_test_user: User):
        """
        Validates that under concurrent database sessions, total reservations cannot exceed PILOT_MAX_BUDGET_USD ($10.00).
        Fires 8 concurrent requests each requesting $2.50 ($20.00 total attempted).
        Exactly 4 must succeed ($10.00), and 4 must fail with PilotBudgetExceededError.
        """
        if not await check_staging_postgres_available():
            pytest.skip("PostgreSQL staging container not reachable at localhost:5439")

        engine = create_async_engine(POSTGRES_STAGING_URL, pool_size=15, max_overflow=20)
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        num_requests = 8
        cost_per_request = Decimal("2.5000")  # 4 * $2.50 = $10.00 (ceiling)

        success_count = 0
        budget_exceeded_count = 0
        errors = []

        async def run_reservation(idx: int):
            nonlocal success_count, budget_exceeded_count
            async with session_factory() as session:
                try:
                    gen, created = await AIVideoService.reserve_and_create_generation(
                        session=session,
                        user_id=staging_test_user.id,
                        user_tier="pro",
                        project_id=None,
                        provider="mock",
                        model="mock-v1",
                        generation_mode=GenerationMode.TEXT_TO_VIDEO,
                        prompt=f"Staging concurrent reservation test {idx}",
                        idempotency_key=f"staging_concurrent_idemp_{idx}_{uuid.uuid4()}",
                        requested_duration=5.0,
                        estimated_cost_usd=cost_per_request,
                    )
                    if created:
                        success_count += 1
                except PilotBudgetExceededError:
                    budget_exceeded_count += 1
                except Exception as ex:
                    errors.append(str(ex))

        # Launch all 8 reservations concurrently
        tasks = [run_reservation(i) for i in range(num_requests)]
        await asyncio.gather(*tasks)

        # Verify results
        assert len(errors) == 0, f"Unexpected errors during concurrent reservation: {errors}"
        assert success_count == 4, f"Expected exactly 4 successful reservations, got {success_count}"
        assert budget_exceeded_count == 4, f"Expected exactly 4 budget-exceeded rejections, got {budget_exceeded_count}"

        # Verify final cumulative spend in real PostgreSQL container
        async with session_factory() as session:
            final_spend = await AIVideoService.get_cumulative_pilot_spend(session)
            assert final_spend == Decimal("10.0000"), f"Expected cumulative spend to be exactly 10.0000, got {final_spend}"

        await engine.dispose()

    @pytest.mark.asyncio
    async def test_transaction_rollback_releases_lock_and_preserves_budget(self, staging_test_user: User):
        """
        Validates that if a transaction encounters an error and rolls back:
        1. The advisory lock is released immediately by PostgreSQL.
        2. Uncommitted reservations do NOT consume budget.
        3. A subsequent transaction can reserve budget normally.
        """
        if not await check_staging_postgres_available():
            pytest.skip("PostgreSQL staging container not reachable at localhost:5439")

        engine = create_async_engine(POSTGRES_STAGING_URL)
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        # 1. Simulate an aborted transaction
        async with session_factory() as session:
            await session.execute(text(f"SELECT pg_advisory_xact_lock({PILOT_BUDGET_ADVISORY_LOCK_ID});"))
            fake_gen = AIVideoGeneration(
                id=str(uuid.uuid4()),
                user_id=staging_test_user.id,
                provider="mock",
                model="mock-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
                prompt="Rollback test prompt",
                aspect_ratio="16:9",
                requested_duration=5.0,
                requested_resolution="1080p",
                status=GenerationStatus.QUEUED.value,
                idempotency_key=f"rollback_idemp_{uuid.uuid4()}",
                estimated_provider_cost=Decimal("5.0000"),
                exchange_rate=Decimal("1600.00"),
            )
            session.add(fake_gen)
            # Rollback without commit
            await session.rollback()

        # 2. Check cumulative spend: must be 0.00
        async with session_factory() as session:
            spend_after_rollback = await AIVideoService.get_cumulative_pilot_spend(session)
            assert spend_after_rollback == Decimal("0.0000")

        # 3. Next transaction can acquire lock and reserve cleanly
        async with session_factory() as session:
            gen, created = await AIVideoService.reserve_and_create_generation(
                session=session,
                user_id=staging_test_user.id,
                user_tier="pro",
                project_id=None,
                provider="mock",
                model="mock-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO,
                prompt="Valid reservation after rollback",
                idempotency_key=f"valid_after_rollback_{uuid.uuid4()}",
                requested_duration=5.0,
                estimated_cost_usd=Decimal("3.0000"),
            )
            assert created is True
            spend_now = await AIVideoService.get_cumulative_pilot_spend(session)
            assert spend_now == Decimal("3.0000")

        await engine.dispose()

    @pytest.mark.asyncio
    async def test_duplicate_idempotency_keys_concurrency_real_postgres(self, staging_test_user: User):
        """
        Validates that when multiple concurrent requests submit the same idempotency key:
        1. Exactly one generation is created.
        2. Other requests receive the existing generation (created=False).
        3. Budget is reserved only once.
        """
        if not await check_staging_postgres_available():
            pytest.skip("PostgreSQL staging container not reachable at localhost:5439")

        engine = create_async_engine(POSTGRES_STAGING_URL, pool_size=10, max_overflow=10)
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        shared_idempotency_key = f"staging_shared_idemp_{uuid.uuid4()}"
        results = []

        async def submit():
            async with session_factory() as session:
                res = await AIVideoService.reserve_and_create_generation(
                    session=session,
                    user_id=staging_test_user.id,
                    user_tier="pro",
                    project_id=None,
                    provider="mock",
                    model="mock-v1",
                    generation_mode=GenerationMode.TEXT_TO_VIDEO,
                    prompt="Duplicate idempotency concurrent test",
                    idempotency_key=shared_idempotency_key,
                    requested_duration=5.0,
                    estimated_cost_usd=Decimal("2.0000"),
                )
                results.append(res)

        # Run 5 concurrent submissions with the same idempotency key
        await asyncio.gather(*[submit() for _ in range(5)])

        created_flags = [r[1] for r in results]
        gen_ids = {r[0].id for r in results}

        # Exactly 1 created=True, 4 created=False
        assert created_flags.count(True) == 1, f"Expected exactly 1 creation, got {created_flags.count(True)}"
        assert created_flags.count(False) == 4, f"Expected 4 idempotent hits, got {created_flags.count(False)}"
        assert len(gen_ids) == 1, "All responses must return the identical generation ID"

        # Check total database records with this idempotency key
        async with session_factory() as session:
            stmt = select(func.count(AIVideoGeneration.id)).where(
                AIVideoGeneration.idempotency_key == shared_idempotency_key
            )
            count = (await session.execute(stmt)).scalar()
            assert count == 1, f"Database has {count} records for idempotency key, expected 1"

        await engine.dispose()


def _multiprocess_reservation_worker(
    worker_idx: int,
    user_id: str,
    cost: str,
    result_queue: multiprocessing.Queue
):
    """Standalone worker process targeting PostgreSQL on localhost:5439."""
    import asyncio
    from decimal import Decimal
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
    from apps.api.src.services.ai_video_service import AIVideoService, PilotBudgetExceededError
    from apps.api.src.db.models.ai_generation import GenerationMode

    async def _run():
        eng = create_async_engine(POSTGRES_STAGING_URL)
        session_factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)
        try:
            async with session_factory() as session:
                gen, created = await AIVideoService.reserve_and_create_generation(
                    session=session,
                    user_id=user_id,
                    user_tier="pro",
                    project_id=None,
                    provider="mock",
                    model="mock-v1",
                    generation_mode=GenerationMode.TEXT_TO_VIDEO,
                    prompt=f"Multiprocess worker {worker_idx}",
                    idempotency_key=f"mp_worker_{worker_idx}_{uuid.uuid4()}",
                    requested_duration=5.0,
                    estimated_cost_usd=Decimal(cost),
                )
                result_queue.put(("SUCCESS", worker_idx, str(gen.id)))
        except PilotBudgetExceededError:
            result_queue.put(("BUDGET_EXCEEDED", worker_idx, None))
        except Exception as e:
            result_queue.put(("ERROR", worker_idx, str(e)))
        finally:
            await eng.dispose()

    asyncio.run(_run())


class TestMultiProcessPostgresConcurrency:
    """Validates PostgreSQL advisory-lock concurrency across separate operating system processes."""

    def test_multiprocess_os_level_budget_exhaustion(self, pg_staging_session: AsyncSession, staging_test_user: User):
        """
        Spawns 6 independent OS processes simultaneously attempting to reserve $2.50 each ($15.00 total).
        Since PILOT_MAX_BUDGET_USD is $10.00:
        Exactly 4 processes must succeed ($10.00).
        Exactly 2 processes must receive BUDGET_EXCEEDED.
        Total committed spend in the PostgreSQL database must be exactly $10.00.
        """
        ctx = multiprocessing.get_context("spawn")
        result_queue = ctx.Queue()

        num_processes = 6
        processes = []
        for i in range(num_processes):
            p = ctx.Process(
                target=_multiprocess_reservation_worker,
                args=(i, staging_test_user.id, "2.5000", result_queue)
            )
            processes.append(p)

        # Start all processes simultaneously
        for p in processes:
            p.start()

        for p in processes:
            p.join(timeout=10.0)

        results = []
        while not result_queue.empty():
            results.append(result_queue.get())

        successes = [r for r in results if r[0] == "SUCCESS"]
        exceeded = [r for r in results if r[0] == "BUDGET_EXCEEDED"]
        errors = [r for r in results if r[0] == "ERROR"]

        assert len(errors) == 0, f"Encountered unexpected errors in multiprocess run: {errors}"
        assert len(successes) == 4, f"Expected 4 successes, got {len(successes)}"
        assert len(exceeded) == 2, f"Expected 2 budget exceeded, got {len(exceeded)}"


class TestRuntimeSecretInjectionMechanisms:
    """
    TASK 3 — RUNTIME SECRET PREPARATION
    Validates secret loading from environment, file mount, placeholder detection,
    and log redaction.
    """

    def test_secret_loaded_from_runtime_file(self, monkeypatch):
        """Validates that load_runtime_secret reads cleanly from a secret file (e.g. /run/secrets/runway_api_key)."""
        monkeypatch.delenv("RUNWAY_API_KEY", raising=False)

        with tempfile.NamedTemporaryFile("w+", delete=False) as tf:
            tf.write("rw_live_test_staging_secret_key_98765\n")
            tf.flush()
            temp_path = tf.name

        try:
            monkeypatch.setenv("RUNWAY_API_KEY_FILE", temp_path)
            loaded = load_runtime_secret("RUNWAY_API_KEY", "RUNWAY_API_KEY_FILE")
            assert loaded == "rw_live_test_staging_secret_key_98765"
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_missing_or_blank_secret_fails_closed(self, monkeypatch):
        """Verifies that missing or empty secrets fail closed."""
        monkeypatch.delenv("RUNWAY_API_KEY", raising=False)
        monkeypatch.delenv("RUNWAY_API_KEY_FILE", raising=False)

        provider = RunwayAIVideoProvider(api_key=None)
        with pytest.raises(VideoProviderAuthenticationError) as exc_info:
            provider.validate_credentials()
        assert "missing or unconfigured" in str(exc_info.value)

    def test_placeholder_secrets_fail_closed(self):
        """Verifies that common placeholders fail closed before dispatch."""
        placeholders = [
            "placeholder",
            "replace_me",
            "sk_runway_test_secret",
            "your_runway_api_key_here",
            "changeme",
        ]
        for ph in placeholders:
            provider = RunwayAIVideoProvider(api_key=ph)
            with pytest.raises(VideoProviderAuthenticationError) as exc:
                provider.validate_credentials()
            assert "disallowed placeholder" in str(exc.value)

    def test_secret_redaction_prevents_log_leakage(self):
        """Verifies that secret redaction masks raw API keys from log records."""
        sample_key = "key_998877665544332211aabbcc"
        raw_msg = f"Connecting to provider with Bearer {sample_key} for task"
        sanitized = redact_secrets(raw_msg)
        assert sample_key not in sanitized
        assert "[REDACTED]" in sanitized


class TestProviderIsolationAndSafetyGuards:
    """
    TASK 4 — PROVIDER ISOLATION
    Validates that live pilot switches remain strictly disabled and fail closed.
    """

    def test_default_isolation_settings(self):
        """Verifies required isolation flags match specifications."""
        assert settings.AI_VIDEO_LIVE_PILOT_ENABLED is False
        assert settings.AI_VIDEO_ACTIVATED_PROVIDER in ("none", "mock")
        assert settings.RUNWAY_API_KEY is None

    def test_live_provider_activation_forbidden_when_pilot_disabled(self, monkeypatch):
        """Setting AI_VIDEO_ACTIVATED_PROVIDER=runway while AI_VIDEO_LIVE_PILOT_ENABLED=false must raise ValueError."""
        from apps.api.src.core.config import Settings
        monkeypatch.setenv("AI_VIDEO_LIVE_PILOT_ENABLED", "false")
        monkeypatch.setenv("AI_VIDEO_ACTIVATED_PROVIDER", "runway")
        with pytest.raises(ValueError) as exc:
            Settings()
        assert "CRITICAL CONFIGURATION ERROR" in str(exc.value)
        assert "cannot be activated when AI_VIDEO_LIVE_PILOT_ENABLED is False" in str(exc.value)

    @pytest.mark.asyncio
    async def test_emergency_shutdown_precedence(self, staging_test_user: User, pg_staging_session: AsyncSession, monkeypatch):
        """When AI_VIDEO_EMERGENCY_SHUTDOWN=true, all generation creation is blocked immediately."""
        monkeypatch.setattr(settings, "AI_VIDEO_EMERGENCY_SHUTDOWN", True)
        with pytest.raises(EmergencyShutdownActiveError) as exc:
            await AIVideoService.reserve_and_create_generation(
                session=pg_staging_session,
                user_id=staging_test_user.id,
                user_tier="pro",
                project_id=None,
                provider="mock",
                model="mock-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO,
                prompt="Emergency test",
                idempotency_key=f"emerg_{uuid.uuid4()}",
                requested_duration=5.0,
            )
        assert "emergency shutdown" in str(exc.value).lower()


class TestMockGenerationAndMediaValidation:
    """
    TASK 5 — TESTING & VERIFICATION
    Validates end-to-end mock generation, media ingestion, and FFmpeg/ffprobe inspection.
    """

    @pytest.mark.asyncio
    async def test_mock_video_generation_and_ffprobe_export(self, staging_test_user: User, pg_staging_session: AsyncSession):
        """
        Validates mock video generation pipeline, disk artifact writing,
        and real ffprobe verification of the output container and stream properties.
        """
        gen_id = str(uuid.uuid4())
        gen = AIVideoGeneration(
            id=gen_id,
            user_id=staging_test_user.id,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Staging E2E Lekki sunrise timelapse",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="1080p",
            status=GenerationStatus.QUEUED.value,
            idempotency_key=f"staging_ffprobe_test_{uuid.uuid4()}",
            estimated_provider_cost=Decimal("0.2500"),
            exchange_rate=Decimal("1600.00"),
        )
        pg_staging_session.add(gen)
        await pg_staging_session.commit()

        from apps.api.src.main import app
        from apps.api.src.db.session import get_db

        engine = create_async_engine(POSTGRES_STAGING_URL)
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def override_staging_db():
            async with session_factory() as s:
                yield s

        app.dependency_overrides[get_db] = override_staging_db

        try:
            # Run worker logic
            res = await run_video_generation_logic(
                generation_id=gen_id,
                poll_interval_seconds=0.01,
                max_poll_seconds=10.0,
                task_id="staging-test-task-001"
            )

            assert res["status"] == "COMPLETED"
            storage_key = res["video_url"]
            assert storage_key.startswith("ai_video/")

            # Verify output file exists on disk
            artifact_path = os.path.join(settings.LOCAL_STORAGE_DIR, storage_key)
            assert os.path.exists(artifact_path), f"Expected artifact at {artifact_path}"

            # Verify with real ffprobe
            probe_cmd = [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration,format_name:stream=codec_name,width,height",
                "-of", "json",
                artifact_path
            ]
            probe_res = subprocess.run(probe_cmd, capture_output=True, text=True)
            assert probe_res.returncode == 0, f"ffprobe failed: {probe_res.stderr}"
            import json
            probe_data = json.loads(probe_res.stdout)

            # Confirm MP4 container
            assert "mp4" in probe_data.get("format", {}).get("format_name", "")
            # Confirm video stream present
            streams = probe_data.get("streams", [])
            assert len(streams) >= 1
            video_stream = next((s for s in streams if s.get("codec_name") == "h264"), None)
            assert video_stream is not None, "Expected H.264 video stream in generated MP4"
        finally:
            app.dependency_overrides[get_db] = override_get_db
            await engine.dispose()



class TestPostRenderFailureFinancialAccountingC02:
    """
    FINANCIAL ACCOUNTING GAP (C-02) VERIFICATION
    Ensures provider charges remain recorded and counted against PILOT_MAX_BUDGET_USD
    when generation succeeds upstream but downloading, media validation, or FFmpeg fails.
    """

    @pytest.mark.asyncio
    async def test_post_render_ingestion_failure_records_actual_cost_in_spend(
        self, staging_test_user: User, pg_staging_session: AsyncSession, monkeypatch
    ):
        """
        Validates that when upstream rendering completes with actual provider cost,
        but downstream media ingestion fails:
        1. Job transitions to FAILED with OUTPUT_INGESTION_FAILED.
        2. actual_provider_cost is settled with the provider fee.
        3. get_cumulative_pilot_spend includes this fee against PILOT_MAX_BUDGET_USD.
        """
        gen_id = str(uuid.uuid4())
        gen = AIVideoGeneration(
            id=gen_id,
            user_id=staging_test_user.id,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Ingestion failure cost tracking test",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="1080p",
            status=GenerationStatus.QUEUED.value,
            idempotency_key=f"ingest_fail_idemp_{uuid.uuid4()}",
            estimated_provider_cost=Decimal("0.2500"),
            exchange_rate=Decimal("1600.00"),
        )
        pg_staging_session.add(gen)
        await pg_staging_session.commit()

        from apps.api.src.main import app
        from apps.api.src.db.session import get_db

        engine = create_async_engine(POSTGRES_STAGING_URL)
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def override_staging_db():
            async with session_factory() as s:
                yield s

        app.dependency_overrides[get_db] = override_staging_db

        # Simulate provider charging $0.3500 upstream
        from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider
        provider = MockAIVideoProvider(default_polls_to_complete=1, cost_per_second_usd=Decimal("0.0700"))

        # Simulate downstream ingestion failure
        async def mock_fail_ingest(*args, **kwargs):
            raise IOError("Simulated disk error or downstream network drop")

        monkeypatch.setattr("apps.worker.src.tasks.video_gen.ingest_provider_video", mock_fail_ingest)

        try:
            res = await run_video_generation_logic(
                generation_id=gen_id,
                poll_interval_seconds=0.01,
                max_poll_seconds=5.0,
                provider_override=provider,
                task_id="ingest-fail-task-001"
            )
            assert res["status"] == "FAILED"
            assert "Simulated disk error" in res["error"]

            # Query real PostgreSQL staging DB
            async with session_factory() as session:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id)
                saved_gen = (await session.execute(stmt)).scalars().first()

                assert saved_gen.status == GenerationStatus.FAILED.value
                assert saved_gen.last_error_code == "OUTPUT_INGESTION_FAILED"
                # Provider fee must be settled (not 0.0000!)
                assert saved_gen.actual_provider_cost == Decimal("0.3500")

                # Cumulative pilot spend must include this $0.3500 charge
                cum_spend = await AIVideoService.get_cumulative_pilot_spend(session)
                assert cum_spend == Decimal("0.3500")
        finally:
            app.dependency_overrides[get_db] = override_get_db
            await engine.dispose()


    @pytest.mark.asyncio
    async def test_post_render_validation_failure_records_actual_cost_in_spend(
        self, staging_test_user: User, pg_staging_session: AsyncSession, monkeypatch
    ):
        """
        Validates that when upstream rendering completes with actual provider cost,
        but downstream media validation fails (corrupted container or invalid parameters):
        1. Job transitions to FAILED with OUTPUT_VALIDATION_FAILED.
        2. actual_provider_cost is recorded.
        3. get_cumulative_pilot_spend reflects this provider charge.
        """
        gen_id = str(uuid.uuid4())
        gen = AIVideoGeneration(
            id=gen_id,
            user_id=staging_test_user.id,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Validation failure cost tracking test",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="1080p",
            status=GenerationStatus.QUEUED.value,
            idempotency_key=f"val_fail_idemp_{uuid.uuid4()}",
            estimated_provider_cost=Decimal("0.2500"),
            exchange_rate=Decimal("1600.00"),
        )
        pg_staging_session.add(gen)
        await pg_staging_session.commit()

        from apps.api.src.main import app
        from apps.api.src.db.session import get_db

        engine = create_async_engine(POSTGRES_STAGING_URL)
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def override_staging_db():
            async with session_factory() as s:
                yield s

        app.dependency_overrides[get_db] = override_staging_db

        from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider
        provider = MockAIVideoProvider(default_polls_to_complete=1, cost_per_second_usd=Decimal("0.0500"))

        # Simulate media validation failure
        def mock_fail_validation(result):
            return False, "Corrupt MP4 container or missing moov atom"

        monkeypatch.setattr("apps.worker.src.tasks.video_gen.validate_mock_output", mock_fail_validation)

        try:
            res = await run_video_generation_logic(
                generation_id=gen_id,
                poll_interval_seconds=0.01,
                max_poll_seconds=5.0,
                provider_override=provider,
                task_id="val-fail-task-001"
            )
            assert res["status"] == "FAILED"
            assert "Corrupt MP4 container" in res["error"]

            async with session_factory() as session:
                stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id)
                saved_gen = (await session.execute(stmt)).scalars().first()

                assert saved_gen.status == GenerationStatus.FAILED.value
                assert saved_gen.last_error_code == "OUTPUT_VALIDATION_FAILED"
                # Provider fee of $0.2500 must be recorded
                assert saved_gen.actual_provider_cost == Decimal("0.2500")

                # Cumulative spend reflects this charge
                cum_spend = await AIVideoService.get_cumulative_pilot_spend(session)
                assert cum_spend == Decimal("0.2500")
        finally:
            app.dependency_overrides[get_db] = override_get_db
            await engine.dispose()

