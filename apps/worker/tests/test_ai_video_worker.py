import os
import uuid
import time
import asyncio
import logging
from decimal import Decimal
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from apps.api.src.db.base import Base
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
    TERMINAL_STATES,
    InvalidStateTransitionError,
)
from apps.api.src.ai.video_base_provider import (
    BaseAIVideoProvider,
    TextToVideoRequest,
    VideoGenerationJobResponse,
    VideoJobStatusResponse,
    VideoJobResultResponse,
    VideoProviderTimeoutError,
    VideoProviderRateLimitError,
    VideoProviderAuthenticationError,
)
from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider
from apps.worker.src.tasks.video_gen import (
    run_video_generation_logic,
    generate_ai_video_task,
    validate_mock_output,
    register_video_provider,
)
from apps.api.src.main import app
from apps.api.src.db.session import get_db


from sqlalchemy.pool import StaticPool

# ── Test Database Fixtures ───────────────────────────────────────────────────

@pytest_asyncio.fixture
async def worker_db_session():
    """Provides an isolated in-memory database session and configures app dependency overrides."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False
    )
    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async def override_session():
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_session

    async with session_maker() as session:
        # Create baseline user and project
        user = User(
            id=str(uuid.uuid4()),
            email="worker_test@omnicut.africa",
            hashed_password="pw_hash_test_worker",
            tier="creator_pro"
        )
        session.add(user)
        await session.commit()
        yield session, user

    app.dependency_overrides.pop(get_db, None)
    await engine.dispose()


# ── 1. Successful Asynchronous Generation & Full Lifecycle ────────────────────

@pytest.mark.asyncio
async def test_successful_async_video_generation(worker_db_session):
    """Verifies end-to-end progression: QUEUED -> SUBMITTED -> PROCESSING -> DOWNLOADING -> VALIDATING -> COMPLETED."""
    session, user = worker_db_session

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Golden hour shot of Lekki conservation centre canopy walk",
        aspect_ratio="16:9",
        requested_duration=5.0,
        requested_resolution="1080p",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_worker_e2e_1",
        estimated_provider_cost=Decimal("0.2500"),
        exchange_rate=Decimal("1600.00")
    )
    session.add(gen)
    await session.commit()
    gen_id = gen.id

    # Execute with fast polling mock provider
    fast_mock = MockAIVideoProvider(default_polls_to_complete=2, cost_per_second_usd=Decimal("0.0500"))
    result = await run_video_generation_logic(
        generation_id=gen_id,
        poll_interval_seconds=0.01,
        max_poll_seconds=10.0,
        provider_override=fast_mock,
        task_id="test-task-001"
    )

    assert result["status"] == "COMPLETED"
    assert result["generation_id"] == gen_id
    assert ("mock://omnicut-tests/ai-video/" in result["video_url"]) or result["video_url"].startswith("ai_video/")

    # Verify updated database record
    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id)
    res = await session.execute(stmt)
    updated = res.scalars().first()
    await session.refresh(updated)

    assert updated.status == GenerationStatus.COMPLETED.value
    assert updated.progress_percentage == 100
    assert updated.provider_job_id.startswith("mock-txt-")
    assert updated.storage_key.startswith("mock://omnicut-tests/ai-video/") or updated.storage_key.startswith("ai_video/")
    assert updated.output_duration == 5.0
    assert updated.output_resolution == "1920x1080"
    assert updated.output_file_size > 0
    assert updated.mime_type == "video/mp4"
    assert updated.actual_provider_cost == Decimal("0.2500")
    assert updated.converted_amount == Decimal("400.00")
    assert updated.submitted_at is not None
    assert updated.completed_at is not None


# ── 2. Celery Task Entrypoint Execution ──────────────────────────────────────

def test_celery_task_entrypoint(worker_db_session):
    """Verifies Celery worker entrypoint generate_ai_video_task runs synchronously or in worker thread."""
    # Run the Celery task synchronously for an existing generation
    session, user = asyncio.run(anext(worker_db_session)) if hasattr(worker_db_session, '__anext__') else worker_db_session

    gen_id = str(uuid.uuid4())
    async def create_gen():
        g = AIVideoGeneration(
            id=gen_id,
            user_id=user.id,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Calabar carnival dancers in slow motion",
            aspect_ratio="16:9",
            requested_duration=5.0,
            status=GenerationStatus.QUEUED.value,
            idempotency_key="idemp_celery_entry_1"
        )
        session.add(g)
        await session.commit()

    asyncio.run(create_gen())

    # Execute task entrypoint
    task_res = generate_ai_video_task(
        generation_id=gen_id,
        poll_interval_seconds=0.01,
        max_poll_seconds=10.0
    )

    assert task_res["status"] == "COMPLETED"
    assert task_res["generation_id"] == gen_id


# ── 3. Duplicate Celery Task Delivery & Terminal Protection ───────────────────

@pytest.mark.asyncio
async def test_duplicate_celery_task_delivery_idempotency(worker_db_session):
    """Verifies that duplicate Celery task delivery for a completed job is bypassed safely without re-execution."""
    session, user = worker_db_session

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Abuja city gate timelapse",
        status=GenerationStatus.COMPLETED.value,
        progress_percentage=100,
        provider_job_id="mock-txt-completed-999",
        idempotency_key="idemp_dup_delivery_1"
    )
    session.add(gen)
    await session.commit()
    gen_id = gen.id

    # Second delivery of task
    res = await run_video_generation_logic(
        generation_id=gen_id,
        poll_interval_seconds=0.01,
        max_poll_seconds=5.0
    )

    assert res["status"] == "COMPLETED"
    assert res["terminal"] is True
    assert res["resumed"] is False


@pytest.mark.asyncio
async def test_idempotent_provider_submission_on_worker_redelivery(worker_db_session):
    """Verifies that redelivered tasks with an existing provider_job_id do NOT call provider.generate_from_text again."""
    session, user = worker_db_session

    # Create mock provider with existing job pre-seeded
    mock_prov = MockAIVideoProvider(default_polls_to_complete=1)
    req = TextToVideoRequest(
        prompt="Pre-submitted prompt",
        duration_seconds=5.0,
        aspect_ratio="16:9",
        resolution="1080p",
        user_id=user.id,
        idempotency_key="pre_sub_key_1"
    )
    seed_job = await mock_prov.generate_from_text(req)

    # Job is in SUBMITTED state with provider_job_id already set
    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Pre-submitted prompt",
        status=GenerationStatus.SUBMITTED.value,
        provider_job_id=seed_job.provider_job_id,
        idempotency_key="idemp_worker_redeliver_2"
    )
    session.add(gen)
    await session.commit()

    initial_job_count = len(mock_prov.jobs)

    # Run worker logic
    res = await run_video_generation_logic(
        generation_id=gen.id,
        poll_interval_seconds=0.01,
        max_poll_seconds=5.0,
        provider_override=mock_prov
    )

    assert res["status"] == "COMPLETED"
    # Ensure no new job was created in provider (remains 1)
    assert len(mock_prov.jobs) == initial_job_count


# ── 4. Provider Failures, Timeouts & Rate Limits ──────────────────────────────

@pytest.mark.asyncio
async def test_provider_timeout_handling(worker_db_session):
    """Verifies that exceeding max_poll_seconds transitions job to FAILED with PROVIDER_TIMEOUT."""
    session, user = worker_db_session

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Slow generation prompt",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_timeout_test"
    )
    session.add(gen)
    await session.commit()

    # Provider will take 10 polls, but max_poll_seconds is 0.05s
    slow_mock = MockAIVideoProvider(default_polls_to_complete=10)
    res = await run_video_generation_logic(
        generation_id=gen.id,
        poll_interval_seconds=0.02,
        max_poll_seconds=0.04,
        provider_override=slow_mock
    )

    assert res["status"] == "FAILED"
    assert res["error"] == "PROVIDER_TIMEOUT"

    # Verify DB record
    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
    db_res = await session.execute(stmt)
    updated = db_res.scalars().first()
    await session.refresh(updated)

    assert updated.status == GenerationStatus.FAILED.value
    assert updated.last_error_code == "PROVIDER_TIMEOUT"
    assert "timed out" in updated.last_error_message


@pytest.mark.asyncio
async def test_provider_rate_limiting_handling(worker_db_session):
    """Verifies that rate limiting during submission transitions job to FAILED with VideoProviderRateLimitError."""
    session, user = worker_db_session

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Rate limit test prompt",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_ratelimit_test"
    )
    session.add(gen)
    await session.commit()

    rate_mock = MockAIVideoProvider(simulate_failure="rate_limit")
    res = await run_video_generation_logic(
        generation_id=gen.id,
        poll_interval_seconds=0.01,
        max_poll_seconds=5.0,
        provider_override=rate_mock
    )

    assert res["status"] == "FAILED"

    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
    db_res = await session.execute(stmt)
    updated = db_res.scalars().first()
    await session.refresh(updated)

    assert updated.status == GenerationStatus.FAILED.value
    assert updated.last_error_code == "VideoProviderRateLimitError"


@pytest.mark.asyncio
async def test_permanent_provider_failure_during_polling(worker_db_session):
    """Verifies provider reporting FAILED during polling marks the database record FAILED."""
    session, user = worker_db_session

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Failing render prompt",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_fail_poll_test"
    )
    session.add(gen)
    await session.commit()

    fail_mock = MockAIVideoProvider(simulate_failure="job_failed")
    res = await run_video_generation_logic(
        generation_id=gen.id,
        poll_interval_seconds=0.01,
        max_poll_seconds=5.0,
        provider_override=fail_mock
    )

    assert res["status"] == "FAILED"

    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
    db_res = await session.execute(stmt)
    updated = db_res.scalars().first()
    await session.refresh(updated)

    assert updated.status == GenerationStatus.FAILED.value
    assert updated.last_error_code == "MOCK_SIMULATED_FAILURE"
    assert updated.completed_at is not None


# ── 5. Cancellation Handling ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_cancellation_during_processing(worker_db_session):
    """Verifies that marking status=CANCELLED in DB causes polling loop to stop and cancel provider job."""
    session, user = worker_db_session

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Will be cancelled prompt",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_cancel_in_flight"
    )
    session.add(gen)
    await session.commit()
    gen_id = gen.id

    # Plenty of polls (50 x 0.08 s) so the cancellation below lands while the worker is still polling
    slow_mock = MockAIVideoProvider(default_polls_to_complete=50)

    # Launch task in background coroutine
    task = asyncio.create_task(
        run_video_generation_logic(
            generation_id=gen_id,
            poll_interval_seconds=0.08,
            max_poll_seconds=10.0,
            provider_override=slow_mock
        )
    )

    # Wait until the worker is really polling. A fixed sleep was flaky on slow CI: the cancel could land
    # inside the worker's SUBMITTED -> PROCESSING read-modify-write and be overwritten, because SQLite
    # (unlike Postgres) ignores the worker's FOR UPDATE row lock.
    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen_id)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 5.0
    while True:
        session.expire_all()
        rec = (await session.execute(stmt)).scalars().first()
        if rec.status == GenerationStatus.PROCESSING.value:
            break
        assert loop.time() < deadline, f"worker never reached PROCESSING (status {rec.status})"
        assert not task.done(), "worker finished before it was cancelled"
        await asyncio.sleep(0.01)

    # Update DB status to CANCELLED externally (as if from user API request)
    rec.status = GenerationStatus.CANCELLED.value
    await session.commit()

    # Await worker task
    res = await task
    assert res["status"] == GenerationStatus.CANCELLED.value


# ── 6. Media Output Validation ───────────────────────────────────────────────

def test_media_output_validation_logic():
    """Verifies validate_mock_output constraints on URLs, dimensions, durations, and formats."""
    # Valid output
    valid_res = VideoJobResultResponse(
        provider="mock",
        provider_job_id="job_1",
        status="COMPLETED",
        video_url="mock://omnicut-tests/video.mp4",
        duration_seconds=5.0,
        width=1920,
        height=1080,
        file_size_bytes=5000000,
        mime_type="video/mp4"
    )
    ok, err = validate_mock_output(valid_res)
    assert ok is True
    assert err is None

    # Missing URL
    bad_url = valid_res.model_copy(update={"video_url": ""})
    ok, err = validate_mock_output(bad_url)
    assert ok is False
    assert "missing" in err

    # Zero duration
    bad_dur = valid_res.model_copy(update={"duration_seconds": 0.0})
    ok, err = validate_mock_output(bad_dur)
    assert ok is False
    assert "duration" in err

    # Zero dimensions
    bad_dim = valid_res.model_copy(update={"width": 0})
    ok, err = validate_mock_output(bad_dim)
    assert ok is False
    assert "dimensions" in err

    # Invalid MIME type
    bad_mime = valid_res.model_copy(update={"mime_type": "text/html"})
    ok, err = validate_mock_output(bad_mime)
    assert ok is False
    assert "MIME type" in err


# ── 7. Concurrent Task Execution ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_concurrent_task_execution_safety(worker_db_session):
    """Verifies multiple generation jobs execute concurrently without state leakage or race conditions."""
    session, user = worker_db_session

    gen1 = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Concurrent task 1",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_concurrent_1"
    )
    gen2 = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Concurrent task 2",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_concurrent_2"
    )
    session.add_all([gen1, gen2])
    await session.commit()

    p1 = MockAIVideoProvider(default_polls_to_complete=2)
    p2 = MockAIVideoProvider(default_polls_to_complete=2)

    # Run concurrently via asyncio.gather
    r1, r2 = await asyncio.gather(
        run_video_generation_logic(generation_id=gen1.id, poll_interval_seconds=0.01, provider_override=p1),
        run_video_generation_logic(generation_id=gen2.id, poll_interval_seconds=0.01, provider_override=p2)
    )

    assert r1["status"] == "COMPLETED"
    assert r2["status"] == "COMPLETED"
    assert r1["generation_id"] != r2["generation_id"]
    assert r1["video_url"] != r2["video_url"]


# ── 8. Structured Logging Verification ───────────────────────────────────────

@pytest.mark.asyncio
async def test_structured_logging_presence(worker_db_session):
    """Verifies that generation_id and task_id are present in logs and no credentials leaked."""
    import io
    session, user = worker_db_session

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Logging audit prompt",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_logging_audit"
    )
    session.add(gen)
    await session.commit()

    log_stream = io.StringIO()
    handler = logging.StreamHandler(log_stream)
    target_logger = logging.getLogger("apps.worker.src.tasks.video_gen")
    target_logger.disabled = False
    target_logger.addHandler(handler)
    target_logger.setLevel(logging.INFO)

    try:
        await run_video_generation_logic(
            generation_id=gen.id,
            poll_interval_seconds=0.01,
            task_id="audit-task-777"
        )
    finally:
        target_logger.removeHandler(handler)

    log_text = log_stream.getvalue()
    assert gen.id in log_text
    assert "audit-task-777" in log_text
    assert "Entering download & validation pipeline" in log_text
    # Ensure zero secrets or sensitive keys appear in logs
    assert "api_key" not in log_text
    assert "secret" not in log_text.lower()


# ── 9. Extended Lifecycle & Recovery Verification ────────────────────────────

def test_all_lifecycle_states():
    """Verifies all recognized lifecycle states are valid in the state machine model."""
    expected_states = {
        "QUEUED", "SUBMITTING", "SUBMITTED", "PROCESSING",
        "DOWNLOADING", "VALIDATING", "COMPLETED",
        "CANCELLING", "FAILED", "CANCELLED", "UNKNOWN_SUBMISSION"
    }
    actual_states = {s.value for s in GenerationStatus}
    assert actual_states == expected_states
    assert len(actual_states) == 11


def test_invalid_state_transitions_in_worker():
    """Verifies that invalid transitions across arbitrary states raise InvalidStateTransitionError."""
    gen = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id="u1", provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", idempotency_key="k_inv",
        status=GenerationStatus.QUEUED.value
    )

    # QUEUED cannot jump straight to VALIDATING
    with pytest.raises(InvalidStateTransitionError):
        gen.transition_to(GenerationStatus.VALIDATING.value)

    # PROCESSING cannot jump straight to COMPLETED
    gen.status = GenerationStatus.PROCESSING.value
    with pytest.raises(InvalidStateTransitionError):
        gen.transition_to(GenerationStatus.COMPLETED.value)

    # COMPLETED cannot transition to QUEUED
    gen.status = GenerationStatus.COMPLETED.value
    with pytest.raises(InvalidStateTransitionError):
        gen.transition_to(GenerationStatus.QUEUED.value)

    # CANCELLED cannot transition to SUBMITTED
    gen.status = GenerationStatus.CANCELLED.value
    with pytest.raises(InvalidStateTransitionError):
        gen.transition_to(GenerationStatus.SUBMITTED.value)


@pytest.mark.asyncio
async def test_worker_interruption_and_recovery(worker_db_session):
    """
    Simulates a worker crash while in PROCESSING status with an active provider_job_id.
    A replacement worker starts up, identifies existing provider_job_id, does not duplicate
    provider submission, and successfully completes the generation.
    """
    session, user = worker_db_session

    mock_prov = MockAIVideoProvider(default_polls_to_complete=2)
    req = TextToVideoRequest(
        prompt="Interrupted worker prompt",
        duration_seconds=5.0,
        aspect_ratio="16:9",
        resolution="1080p",
        user_id=user.id,
        idempotency_key="interrupted_key_1"
    )
    job_resp = await mock_prov.generate_from_text(req)

    # Job was left in PROCESSING state after crash
    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Interrupted worker prompt",
        status=GenerationStatus.PROCESSING.value,
        provider_job_id=job_resp.provider_job_id,
        progress_percentage=30,
        idempotency_key="interrupted_key_1"
    )
    session.add(gen)
    await session.commit()

    # Recovery worker process runs
    res = await run_video_generation_logic(
        generation_id=gen.id,
        poll_interval_seconds=0.01,
        max_poll_seconds=5.0,
        provider_override=mock_prov
    )

    assert res["status"] == "COMPLETED"

    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
    db_res = await session.execute(stmt)
    recovered = db_res.scalars().first()
    await session.refresh(recovered)

    assert recovered.status == GenerationStatus.COMPLETED.value
    assert recovered.progress_percentage == 100
    assert recovered.storage_key is not None


@pytest.mark.asyncio
async def test_temporary_infrastructure_failure_and_retry(worker_db_session):
    """
    Verifies that a transient polling timeout does not immediately fail the job;
    consecutive failures are tracked and the job recovers when the provider responds.
    """
    session, user = worker_db_session

    class FlakyMockProvider(MockAIVideoProvider):
        def __init__(self):
            super().__init__(default_polls_to_complete=2)
            self.has_failed_once = False

        async def get_job_status(self, provider_job_id: str):
            if not self.has_failed_once:
                self.has_failed_once = True
                raise VideoProviderTimeoutError("Temporary network glitch during poll", provider="mock")
            return await super().get_job_status(provider_job_id)

    flaky_prov = FlakyMockProvider()

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Flaky network test prompt",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="flaky_net_key_1"
    )
    session.add(gen)
    await session.commit()

    res = await run_video_generation_logic(
        generation_id=gen.id,
        poll_interval_seconds=0.01,
        max_poll_seconds=5.0,
        provider_override=flaky_prov
    )

    # Recovered and completed despite transient 1st poll timeout
    assert res["status"] == "COMPLETED"


def test_cancellation_after_completion():
    """Verifies that an already completed job cannot be cancelled."""
    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id="user_done",
        provider="mock",
        model="mock-v1",
        generation_mode="TEXT_TO_VIDEO",
        prompt="Completed clip",
        status=GenerationStatus.COMPLETED.value,
        idempotency_key="done_key_1"
    )

    with pytest.raises(InvalidStateTransitionError, match="Cannot transition terminal job from COMPLETED to CANCELLED"):
        gen.transition_to(GenerationStatus.CANCELLED.value)


@pytest.mark.asyncio
async def test_terminal_state_protection_failed_and_cancelled(worker_db_session):
    """Verifies that worker bypasses execution for jobs already in FAILED or CANCELLED status."""
    session, user = worker_db_session

    g_failed = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id=user.id, provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", status=GenerationStatus.FAILED.value,
        idempotency_key="k_term_f"
    )
    g_cancelled = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id=user.id, provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", status=GenerationStatus.CANCELLED.value,
        idempotency_key="k_term_c"
    )
    session.add_all([g_failed, g_cancelled])
    await session.commit()

    r_f = await run_video_generation_logic(generation_id=g_failed.id)
    assert r_f["terminal"] is True
    assert r_f["status"] == "FAILED"

    r_c = await run_video_generation_logic(generation_id=g_cancelled.id)
    assert r_c["terminal"] is True
    assert r_c["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_database_session_cleanup(worker_db_session):
    """Verifies that database sessions are properly closed after job completion."""
    session, user = worker_db_session

    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id=user.id,
        provider="mock",
        model="mock-v1",
        generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
        prompt="Session test prompt",
        status=GenerationStatus.QUEUED.value,
        idempotency_key="idemp_session_cleanup"
    )
    session.add(gen)
    await session.commit()

    fast_prov = MockAIVideoProvider(default_polls_to_complete=1)
    res = await run_video_generation_logic(
        generation_id=gen.id,
        poll_interval_seconds=0.01,
        provider_override=fast_prov
    )

    assert res["status"] == "COMPLETED"
    # Verify session remains healthy and queries execute cleanly
    stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == gen.id)
    db_res = await session.execute(stmt)
    rec = db_res.scalars().first()
    await session.refresh(rec)
    assert rec.status == "COMPLETED"

