import os
import uuid
import pytest
from decimal import Decimal
from datetime import datetime, timezone
import pytest_asyncio
from sqlalchemy import select, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from alembic.config import Config
from alembic import command

from apps.api.src.db.base import Base
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
    VALID_STATE_TRANSITIONS,
    TERMINAL_STATES,
    InvalidStateTransitionError,
)
from apps.api.src.services.ai_video_service import (
    AIVideoService,
    IdempotencyConflictError,
)
from apps.api.src.ai.video_base_provider import (
    BaseAIVideoProvider,
    TextToVideoRequest,
    ImageToVideoRequest,
    VideoGenerationJobResponse,
    VideoJobStatusResponse,
    VideoJobCancelResponse,
    VideoJobResultResponse,
    VideoProviderError,
    VideoProviderAuthenticationError,
    VideoProviderRateLimitError,
    VideoProviderTimeoutError,
    VideoProviderInvalidInputError,
    VideoProviderInsufficientCreditsError,
    VideoProviderJobNotFoundError,
)
from apps.api.src.ai.providers.mock_video_provider import MockAIVideoProvider


# ── 1. Database Model & Schema Constraints ───────────────────────────────────

@pytest.mark.asyncio
async def test_ai_video_generation_model_crud_and_precision():
    """Verifies creation, relational foreign keys, exact Decimal financial precision, and defaults."""
    test_db_url = "sqlite+aiosqlite:///:memory:"
    engine = create_async_engine(test_db_url, echo=False)
    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with session_maker() as session:
        user = User(
            id=str(uuid.uuid4()),
            email="creator_gen@omnicut.africa",
            hashed_password="pw_hash_test_123",
            tier="creator_pro"
        )
        project = Project(
            id=str(uuid.uuid4()),
            user_id=user.id,
            title="Lagos Drone Doc"
        )
        session.add_all([user, project])
        await session.commit()

        # Insert AIVideoGeneration with precise Decimal cost fields
        gen = AIVideoGeneration(
            id=str(uuid.uuid4()),
            user_id=user.id,
            project_id=project.id,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Aerial sunset shot over Lekki-Ikoyi Link Bridge in 4k",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="1080p",
            status=GenerationStatus.QUEUED.value,
            estimated_provider_cost=Decimal("0.2500"),
            actual_provider_cost=Decimal("0.2500"),
            exchange_rate=Decimal("1650.5000"),
            converted_amount=Decimal("412.63"),
            converted_currency="NGN",
            idempotency_key="idemp_unique_test_001"
        )
        session.add(gen)
        await session.commit()
        gen_id = gen.id

    # Verify query and precision preservation
    async with session_maker() as session:
        fetched = await session.get(AIVideoGeneration, gen_id)
        assert fetched is not None
        assert fetched.user_id == user.id
        assert fetched.project_id == project.id
        assert fetched.status == GenerationStatus.QUEUED.value
        assert fetched.estimated_provider_cost == Decimal("0.2500")
        assert fetched.actual_provider_cost == Decimal("0.2500")
        assert fetched.exchange_rate == Decimal("1650.5000")
        assert fetched.converted_amount == Decimal("412.63")
        assert fetched.converted_currency == "NGN"
        assert fetched.attempt_count == 1
        assert fetched.progress_percentage == 0

    await engine.dispose()


@pytest.mark.asyncio
async def test_ai_video_generation_idempotency_key_uniqueness():
    """Verifies that duplicate idempotency keys violate the unique constraint."""
    test_db_url = "sqlite+aiosqlite:///:memory:"
    engine = create_async_engine(test_db_url, echo=False)
    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with session_maker() as session:
        user = User(
            id=str(uuid.uuid4()),
            email="unique_idemp@omnicut.africa",
            hashed_password="pw_hash_test_123",
            tier="creator_pro"
        )
        session.add(user)
        await session.commit()

        shared_idempotency_key = "idemp_dup_check_key_999"

        gen1 = AIVideoGeneration(
            id=str(uuid.uuid4()),
            user_id=user.id,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Prompt 1",
            idempotency_key=shared_idempotency_key
        )
        session.add(gen1)
        await session.commit()

        gen2 = AIVideoGeneration(
            id=str(uuid.uuid4()),
            user_id=user.id,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO.value,
            prompt="Prompt 2 (duplicate key)",
            idempotency_key=shared_idempotency_key
        )
        session.add(gen2)
        with pytest.raises(IntegrityError):
            await session.commit()

    await engine.dispose()


# ── 2. State Machine Transitions & Validation ─────────────────────────────────

def test_state_machine_valid_full_lifecycle():
    """Tests the full progressive lifecycle: QUEUED -> SUBMITTED -> PROCESSING -> DOWNLOADING -> VALIDATING -> COMPLETED."""
    gen = AIVideoGeneration(
        id=str(uuid.uuid4()),
        user_id="user_123",
        provider="mock",
        model="mock-v1",
        generation_mode="TEXT_TO_VIDEO",
        prompt="Test lifecycle prompt",
        idempotency_key="idemp_lifecycle_1",
        status=GenerationStatus.QUEUED.value
    )

    assert gen.status == "QUEUED"
    assert gen.submitted_at is None
    assert gen.completed_at is None

    # QUEUED -> SUBMITTED
    gen.transition_to(GenerationStatus.SUBMITTED.value, progress=10)
    assert gen.status == "SUBMITTED"
    assert gen.progress_percentage == 10
    assert gen.submitted_at is not None

    # SUBMITTED -> PROCESSING
    gen.transition_to(GenerationStatus.PROCESSING.value, progress=45)
    assert gen.status == "PROCESSING"
    assert gen.progress_percentage == 45

    # PROCESSING -> DOWNLOADING
    gen.transition_to(GenerationStatus.DOWNLOADING.value, progress=85)
    assert gen.status == "DOWNLOADING"
    assert gen.progress_percentage == 85

    # DOWNLOADING -> VALIDATING
    gen.transition_to(GenerationStatus.VALIDATING.value, progress=95)
    assert gen.status == "VALIDATING"
    assert gen.progress_percentage == 95

    # VALIDATING -> COMPLETED
    gen.transition_to(GenerationStatus.COMPLETED.value)
    assert gen.status == "COMPLETED"
    assert gen.progress_percentage == 100
    assert gen.completed_at is not None


def test_state_machine_cancellations():
    """Tests valid cancellations from non-terminal states and rejects cancellation from downstream states."""
    # Cancellation from QUEUED
    g1 = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id="u1", provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", idempotency_key="k1",
        status=GenerationStatus.QUEUED.value
    )
    g1.transition_to(GenerationStatus.CANCELLED.value)
    assert g1.status == "CANCELLED"
    assert g1.completed_at is not None

    # Cancellation from SUBMITTED
    g2 = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id="u1", provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", idempotency_key="k2",
        status=GenerationStatus.SUBMITTED.value
    )
    g2.transition_to(GenerationStatus.CANCELLED.value)
    assert g2.status == "CANCELLED"

    # Cancellation from PROCESSING
    g3 = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id="u1", provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", idempotency_key="k3",
        status=GenerationStatus.PROCESSING.value
    )
    g3.transition_to(GenerationStatus.CANCELLED.value)
    assert g3.status == "CANCELLED"

    # Cannot cancel from DOWNLOADING or VALIDATING
    g4 = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id="u1", provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", idempotency_key="k4",
        status=GenerationStatus.DOWNLOADING.value
    )
    with pytest.raises(InvalidStateTransitionError):
        g4.transition_to(GenerationStatus.CANCELLED.value)


def test_state_machine_failures_and_terminal_enforcement():
    """Tests failures from active states and ensures terminal jobs cannot restart or change."""
    # Failure from PROCESSING
    gen = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id="u1", provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", idempotency_key="k_fail_1",
        status=GenerationStatus.PROCESSING.value
    )
    gen.transition_to(
        GenerationStatus.FAILED.value,
        error_code="PROVIDER_OOM",
        error_message="GPU memory exhausted"
    )
    assert gen.status == "FAILED"
    assert gen.last_error_code == "PROVIDER_OOM"
    assert gen.last_error_message == "GPU memory exhausted"
    assert gen.completed_at is not None

    # Terminal state FAILED cannot transition anywhere
    with pytest.raises(InvalidStateTransitionError, match="Cannot transition terminal job from FAILED"):
        gen.transition_to(GenerationStatus.QUEUED.value)
    with pytest.raises(InvalidStateTransitionError, match="Cannot transition terminal job from FAILED"):
        gen.transition_to(GenerationStatus.PROCESSING.value)
    with pytest.raises(InvalidStateTransitionError, match="Cannot transition terminal job from FAILED"):
        gen.transition_to(GenerationStatus.COMPLETED.value)

    # Terminal state COMPLETED cannot transition anywhere
    completed_gen = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id="u1", provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", idempotency_key="k_comp",
        status=GenerationStatus.COMPLETED.value
    )
    with pytest.raises(InvalidStateTransitionError, match="Cannot transition terminal job from COMPLETED"):
        completed_gen.transition_to(GenerationStatus.QUEUED.value)


def test_state_machine_illegal_skips():
    """Verifies illegal jumps across non-adjacent states are rejected."""
    gen = AIVideoGeneration(
        id=str(uuid.uuid4()), user_id="u1", provider="mock", model="m1",
        generation_mode="TEXT_TO_VIDEO", prompt="p", idempotency_key="k_skip",
        status=GenerationStatus.QUEUED.value
    )
    # Cannot jump straight from QUEUED to COMPLETED
    with pytest.raises(InvalidStateTransitionError, match="Illegal state transition from QUEUED to COMPLETED"):
        gen.transition_to(GenerationStatus.COMPLETED.value)

    # Cannot jump straight from QUEUED to DOWNLOADING
    with pytest.raises(InvalidStateTransitionError, match="Illegal state transition from QUEUED to DOWNLOADING"):
        gen.transition_to(GenerationStatus.DOWNLOADING.value)


# ── 3. AIVideoService & Idempotency Enforcement ──────────────────────────────

@pytest.mark.asyncio
async def test_ai_video_service_idempotent_creation():
    """Verifies that duplicate requests with the same idempotency key return the existing record without duplicate DB rows."""
    test_db_url = "sqlite+aiosqlite:///:memory:"
    engine = create_async_engine(test_db_url, echo=False)
    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with session_maker() as session:
        user = User(id=str(uuid.uuid4()), email="idemp_srv@omnicut.africa", hashed_password="pw", tier="pro")
        session.add(user)
        await session.commit()

        # First submission: creates new job
        job1, created1 = await AIVideoService.create_or_get_generation(
            session=session,
            user_id=user.id,
            project_id=None,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO,
            prompt="Sunset in Abuja",
            idempotency_key="idemp_service_token_123",
            estimated_cost_usd=Decimal("0.5000"),
            exchange_rate=Decimal("1600.00")
        )
        await session.commit()
        assert created1 is True
        assert job1.status == "QUEUED"
        assert job1.converted_amount == Decimal("800.00")

        # Second submission with identical key and same user: returns original job
        job2, created2 = await AIVideoService.create_or_get_generation(
            session=session,
            user_id=user.id,
            project_id=None,
            provider="mock",
            model="mock-v1",
            generation_mode=GenerationMode.TEXT_TO_VIDEO,
            prompt="Sunset in Abuja",
            idempotency_key="idemp_service_token_123",
            estimated_cost_usd=Decimal("0.5000"),
            exchange_rate=Decimal("1600.00")
        )
        assert created2 is False
        assert job2.id == job1.id
        assert job2.idempotency_key == "idemp_service_token_123"

        # Third submission with identical key but DIFFERENT user: raises IdempotencyConflictError
        diff_user = User(id=str(uuid.uuid4()), email="attacker@omnicut.africa", hashed_password="pw", tier="free")
        session.add(diff_user)
        await session.commit()

        with pytest.raises(IdempotencyConflictError, match="bound to a different user"):
            await AIVideoService.create_or_get_generation(
                session=session,
                user_id=diff_user.id,
                project_id=None,
                provider="mock",
                model="mock-v1",
                generation_mode=GenerationMode.TEXT_TO_VIDEO,
                prompt="Stolen key prompt",
                idempotency_key="idemp_service_token_123"
            )

    await engine.dispose()


def test_financial_precision_currency_calculation():
    """Verifies currency conversion avoids floating-point inaccuracies and adheres to ROUND_HALF_UP."""
    # Exact calculation: 0.25 * 1600 = 400.00
    res1 = AIVideoService.calculate_cost_in_ngn(Decimal("0.2500"), Decimal("1600.00"))
    assert res1 == Decimal("400.00")

    # Rounding calculation: 0.3333 * 1600 = 533.28
    res2 = AIVideoService.calculate_cost_in_ngn(Decimal("0.3333"), Decimal("1600.00"))
    assert res2 == Decimal("533.28")

    # Rejection of invalid inputs
    with pytest.raises(ValueError, match="Cost cannot be negative"):
        AIVideoService.calculate_cost_in_ngn(Decimal("-1.00"), Decimal("1600.00"))
    with pytest.raises(ValueError, match="Exchange rate must be positive"):
        AIVideoService.calculate_cost_in_ngn(Decimal("1.00"), Decimal("0.00"))


# ── 4. Provider Abstraction & Pydantic Validation ────────────────────────────

def test_base_provider_abstract_enforcement():
    """Verifies that BaseAIVideoProvider cannot be instantiated directly."""
    with pytest.raises(TypeError, match="Can't instantiate abstract class"):
        BaseAIVideoProvider()  # type: ignore


def test_text_to_video_request_validation():
    """Verifies Pydantic validations on prompt length, aspect ratio, duration, and resolution."""
    # Valid request
    req = TextToVideoRequest(
        prompt="A bustling market in Victoria Island, Lagos",
        duration_seconds=10.0,
        aspect_ratio="9:16",
        resolution="1080p",
        user_id="u_001",
        idempotency_key="idemp_val_1"
    )
    assert req.aspect_ratio == "9:16"
    assert req.resolution == "1080p"

    # Invalid aspect ratio
    with pytest.raises(ValueError, match="Invalid aspect_ratio"):
        TextToVideoRequest(
            prompt="Test",
            aspect_ratio="21:9",
            user_id="u_001",
            idempotency_key="idemp_val_2"
        )

    # Invalid duration (< 1.0 or > 30.0)
    with pytest.raises(ValueError):
        TextToVideoRequest(
            prompt="Test",
            duration_seconds=0.5,
            user_id="u_001",
            idempotency_key="idemp_val_3"
        )
    with pytest.raises(ValueError):
        TextToVideoRequest(
            prompt="Test",
            duration_seconds=35.0,
            user_id="u_001",
            idempotency_key="idemp_val_4"
        )


def test_image_to_video_request_validation():
    """Verifies ImageToVideoRequest requires an image reference and prompt."""
    req = ImageToVideoRequest(
        prompt="Pan camera left across the savanna",
        image_url="https://storage.omnicut.africa/sample.png",
        user_id="u_002",
        idempotency_key="idemp_img_1"
    )
    assert req.duration_seconds == 5.0
    assert req.aspect_ratio == "16:9"


# ── 5. Mock Provider Lifecycle & Determinism ─────────────────────────────────

@pytest.mark.asyncio
async def test_mock_provider_full_lifecycle_and_polling():
    """Verifies deterministic polling steps: SUBMITTED -> PROCESSING -> COMPLETED with valid mock results."""
    provider = MockAIVideoProvider(default_polls_to_complete=3, cost_per_second_usd=Decimal("0.0500"))
    assert provider.provider_name == "mock"

    req = TextToVideoRequest(
        prompt="Cinematic shot of Calabar carnival dancers",
        duration_seconds=5.0,
        aspect_ratio="16:9",
        resolution="1080p",
        user_id="user_carnival",
        idempotency_key="idemp_carnival_1"
    )

    # 1. Job submission
    job_resp = await provider.generate_from_text(req)
    assert job_resp.provider == "mock"
    assert job_resp.status == "SUBMITTED"
    assert job_resp.estimated_cost_usd == Decimal("0.2500")
    job_id = job_resp.provider_job_id

    # 2. Poll 1 -> PROCESSING (35%)
    poll1 = await provider.get_job_status(job_id)
    assert poll1.status == "PROCESSING"
    assert poll1.progress_percentage == 35

    # 3. Poll 2 -> PROCESSING (75%)
    poll2 = await provider.get_job_status(job_id)
    assert poll2.status == "PROCESSING"
    assert poll2.progress_percentage == 75

    # 4. Poll 3 -> COMPLETED (100%)
    poll3 = await provider.get_job_status(job_id)
    assert poll3.status == "COMPLETED"
    assert poll3.progress_percentage == 100

    # 5. Subsequent poll stays COMPLETED
    poll4 = await provider.get_job_status(job_id)
    assert poll4.status == "COMPLETED"
    assert poll4.progress_percentage == 100

    # 6. Retrieve job result
    result = await provider.get_job_result(job_id)
    assert result.status == "COMPLETED"
    assert result.video_url.startswith("mock://omnicut-tests/ai-video/")
    assert result.width == 1920
    assert result.height == 1080
    assert result.duration_seconds == 5.0
    assert result.actual_cost_usd == Decimal("0.2500")


@pytest.mark.asyncio
async def test_mock_provider_image_to_video():
    """Verifies Image-to-Video generation using MockAIVideoProvider."""
    provider = MockAIVideoProvider(default_polls_to_complete=1)

    req = ImageToVideoRequest(
        prompt="Gentle wind blowing through trees",
        image_storage_key="raw/users/u1/photo.jpg",
        user_id="u_img",
        idempotency_key="idemp_img_mock",
        duration_seconds=4.0,
        aspect_ratio="9:16"
    )

    job_resp = await provider.generate_from_image(req)
    assert job_resp.status == "SUBMITTED"
    assert job_resp.estimated_cost_usd == Decimal("0.2000")

    poll = await provider.get_job_status(job_resp.provider_job_id)
    assert poll.status == "COMPLETED"

    res = await provider.get_job_result(job_resp.provider_job_id)
    assert res.width == 1080
    assert res.height == 1920


@pytest.mark.asyncio
async def test_mock_provider_simulated_failures():
    """Verifies all simulated failure modes and error normalization."""
    # Auth error
    p_auth = MockAIVideoProvider(simulate_failure="auth_error")
    with pytest.raises(VideoProviderAuthenticationError, match="simulated authentication failure"):
        await p_auth.generate_from_text(TextToVideoRequest(prompt="x", user_id="u", idempotency_key="k1"))

    # Rate limit error
    p_rate = MockAIVideoProvider(simulate_failure="rate_limit")
    with pytest.raises(VideoProviderRateLimitError, match="rate limit reached"):
        await p_rate.generate_from_text(TextToVideoRequest(prompt="x", user_id="u", idempotency_key="k2"))

    # Timeout error
    p_timeout = MockAIVideoProvider(simulate_failure="timeout")
    with pytest.raises(VideoProviderTimeoutError, match="simulated request timeout"):
        await p_timeout.generate_from_text(TextToVideoRequest(prompt="x", user_id="u", idempotency_key="k3"))

    # Invalid input
    p_inv = MockAIVideoProvider(simulate_failure="invalid_input")
    with pytest.raises(VideoProviderInvalidInputError, match="invalid input rejection"):
        await p_inv.generate_from_text(TextToVideoRequest(prompt="x", user_id="u", idempotency_key="k4"))

    # Insufficient credits
    p_cred = MockAIVideoProvider(simulate_failure="insufficient_credits")
    with pytest.raises(VideoProviderInsufficientCreditsError, match="insufficient account balance"):
        await p_cred.generate_from_text(TextToVideoRequest(prompt="x", user_id="u", idempotency_key="k5"))

    # In-job failure during polling
    p_fail = MockAIVideoProvider(simulate_failure="job_failed")
    job_resp = await p_fail.generate_from_text(TextToVideoRequest(prompt="Fail prompt", user_id="u", idempotency_key="k6"))
    status_resp = await p_fail.get_job_status(job_resp.provider_job_id)
    assert status_resp.status == "FAILED"
    assert status_resp.error_code == "MOCK_SIMULATED_FAILURE"
    assert "simulated GPU rendering failure" in status_resp.error_message


@pytest.mark.asyncio
async def test_mock_provider_cancellation_and_missing_job():
    """Verifies job cancellation behavior and unknown job querying."""
    provider = MockAIVideoProvider(default_polls_to_complete=5)

    # Unknown job
    with pytest.raises(VideoProviderJobNotFoundError):
        await provider.get_job_status("nonexistent-job-999")

    # Cancel in-flight job
    job = await provider.generate_from_text(TextToVideoRequest(prompt="To cancel", user_id="u", idempotency_key="k_c"))
    cancel_resp = await provider.cancel_job(job.provider_job_id)
    assert cancel_resp.cancelled is True

    status_resp = await provider.get_job_status(job.provider_job_id)
    assert status_resp.status == "CANCELLED"

    # Cannot cancel completed job
    fast_prov = MockAIVideoProvider(default_polls_to_complete=1)
    fast_job = await fast_prov.generate_from_text(TextToVideoRequest(prompt="Quick", user_id="u", idempotency_key="k_q"))
    await fast_prov.get_job_status(fast_job.provider_job_id)  # advances to COMPLETED
    late_cancel = await fast_prov.cancel_job(fast_job.provider_job_id)
    assert late_cancel.cancelled is False


# ── 6. Alembic Migration Upgrade / Downgrade / Re-upgrade ─────────────────────

def test_alembic_migration_upgrade_downgrade_reupgrade():
    """
    Verifies that Alembic migration d4e5f6a1b2c3 upgrades, downgrades, and re-upgrades cleanly
    without damaging unrelated database tables or leaving orphaned schema artifacts.
    """
    import tempfile
    from sqlalchemy import create_engine

    # Use a temporary SQLite database file for file-based migration round-tripping
    with tempfile.NamedTemporaryFile(suffix=".db") as tmp_db:
        db_path = tmp_db.name
        sqlite_url = f"sqlite:///{db_path}"

        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option("sqlalchemy.url", sqlite_url)

        # 1. Upgrade to head (should execute 001_initial_schema and 002_ai_video_generations)
        command.upgrade(alembic_cfg, "head")

        sync_engine = create_engine(sqlite_url)
        inspector = inspect(sync_engine)
        tables_after_upgrade = inspector.get_table_names()

        assert "users" in tables_after_upgrade
        assert "projects" in tables_after_upgrade
        assert "assets" in tables_after_upgrade
        assert "ai_video_generations" in tables_after_upgrade

        # Verify ai_video_generations columns and unique index
        columns = {col["name"]: col for col in inspector.get_columns("ai_video_generations")}
        assert "id" in columns
        assert "user_id" in columns
        assert "provider" in columns
        assert "status" in columns
        assert "estimated_provider_cost" in columns
        assert "idempotency_key" in columns

        indexes = {idx["name"]: idx for idx in inspector.get_indexes("ai_video_generations")}
        assert "ix_ai_video_generations_idempotency_key" in indexes
        assert bool(indexes["ix_ai_video_generations_idempotency_key"]["unique"]) is True

        # 2. Downgrade to 001_initial_schema (ceb13bba26b8)
        command.downgrade(alembic_cfg, "ceb13bba26b8")

        inspector_downgrade = inspect(sync_engine)
        tables_after_downgrade = inspector_downgrade.get_table_names()
        assert "ai_video_generations" not in tables_after_downgrade
        # Existing tables must be preserved!
        assert "users" in tables_after_downgrade
        assert "projects" in tables_after_downgrade
        assert "assets" in tables_after_downgrade

        # 3. Re-upgrade to head to verify migration idempotency
        command.upgrade(alembic_cfg, "head")

        inspector_reupgrade = inspect(sync_engine)
        tables_after_reupgrade = inspector_reupgrade.get_table_names()
        assert "ai_video_generations" in tables_after_reupgrade
        assert "users" in tables_after_reupgrade

        sync_engine.dispose()


@pytest.mark.asyncio
async def test_alembic_migration_postgres_disposable():
    """
    Verifies migration upgrade, downgrade, and re-upgrade against a live disposable PostgreSQL test database.
    Tests table existence, columns, foreign keys, indexes, and clean rollback.
    """
    pg_url = "postgresql+asyncpg://postgres:postgres@localhost:5439/test_omnicut"

    try:
        engine = create_async_engine(pg_url)
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1;"))
    except Exception:
        pytest.skip("Disposable PostgreSQL test database not reachable at localhost:5439")
    finally:
        await engine.dispose()

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", pg_url)

    # 1. Upgrade to head
    command.upgrade(alembic_cfg, "head")

    engine = create_async_engine(pg_url)
    async with engine.connect() as conn:
        def inspect_tables(sync_conn):
            insp = inspect(sync_conn)
            return (
                insp.get_table_names(),
                {col["name"]: col for col in insp.get_columns("ai_video_generations")},
                {idx["name"]: idx for idx in insp.get_indexes("ai_video_generations")}
            )

        tables, columns, indexes = await conn.run_sync(inspect_tables)
        assert "users" in tables
        assert "ai_video_generations" in tables
        assert "estimated_provider_cost" in columns
        assert "idempotency_key" in columns
        assert "ix_ai_video_generations_idempotency_key" in indexes
        assert bool(indexes["ix_ai_video_generations_idempotency_key"]["unique"]) is True

    # 2. Downgrade to 001_initial_schema (ceb13bba26b8)
    command.downgrade(alembic_cfg, "ceb13bba26b8")

    async with engine.connect() as conn:
        def inspect_tables_downgrade(sync_conn):
            insp = inspect(sync_conn)
            return insp.get_table_names()

        tables_downgrade = await conn.run_sync(inspect_tables_downgrade)
        assert "ai_video_generations" not in tables_downgrade
        assert "users" in tables_downgrade
        assert "projects" in tables_downgrade

    # 3. Re-upgrade to head (verify migration idempotency on PostgreSQL)
    command.upgrade(alembic_cfg, "head")

    async with engine.connect() as conn:
        tables_reupgrade = await conn.run_sync(inspect_tables_downgrade)
        assert "ai_video_generations" in tables_reupgrade
        assert "users" in tables_reupgrade

    await engine.dispose()

