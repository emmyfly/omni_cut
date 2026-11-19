import uuid
import logging
import asyncio
from threading import Lock
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone
from typing import Optional, Dict, Any, Tuple

from sqlalchemy import select, func, or_, case, and_, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.src.core.config import settings
from apps.api.src.db.models.ai_generation import (
    AIVideoGeneration,
    GenerationStatus,
    GenerationMode,
    VALID_STATE_TRANSITIONS,
    TERMINAL_STATES,
    InvalidStateTransitionError,
)
from apps.api.src.db.base import get_utc_now
from apps.api.src.ai.capability_registry import (
    estimate_generation_cost,
    validate_generation_parameters,
    calculate_required_credits,
    get_model_capability,
    MAX_GENERATION_COST_USD,
    DAILY_USER_SPEND_CAP_USD,
)

logger = logging.getLogger(__name__)

# Configurable tier quotas in video generation seconds / base credits
DEFAULT_TIER_QUOTAS = {
    "free": 10.0,
    "creator": 60.0,
    "creator_pro": 60.0,
    "pro": 300.0,
    "studio": 300.0,
    "admin": 3600.0,
}

ACTIVE_RESERVATION_STATES = (
    GenerationStatus.QUEUED.value,
    GenerationStatus.SUBMITTING.value,
    GenerationStatus.SUBMITTED.value,
    GenerationStatus.PROCESSING.value,
    GenerationStatus.DOWNLOADING.value,
    GenerationStatus.VALIDATING.value,
    GenerationStatus.CANCELLING.value,
    GenerationStatus.UNKNOWN_SUBMISSION.value,
)

_USER_LOCKS: Dict[Tuple[str, int], asyncio.Lock] = {}
_USER_LOCK_MUTEX = Lock()

# Global pilot budget synchronization controls
PILOT_BUDGET_ADVISORY_LOCK_ID = 849204819
_BUDGET_LOCKS: Dict[int, asyncio.Lock] = {}
_BUDGET_LOCK_MUTEX = Lock()


def _get_budget_lock() -> asyncio.Lock:
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        loop_id = 0
    with _BUDGET_LOCK_MUTEX:
        if loop_id not in _BUDGET_LOCKS:
            _BUDGET_LOCKS[loop_id] = asyncio.Lock()
        return _BUDGET_LOCKS[loop_id]


class _BudgetMutexProxy:
    """Event-loop-aware proxy allowing async with _PILOT_BUDGET_MUTEX across multi-test harnesses."""
    async def __aenter__(self):
        return await _get_budget_lock().__aenter__()

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return await _get_budget_lock().__aexit__(exc_type, exc_val, exc_tb)


_PILOT_BUDGET_MUTEX = _BudgetMutexProxy()


async def _lock_pilot_budget(session, user_id: str, *, lock_user_row: bool = True) -> None:
    """
    Serialises budget and quota checks across API and worker processes: a PostgreSQL advisory lock, plus a
    row lock on the user. SQLite (tests, local development) has neither, so nothing is attempted there. On
    PostgreSQL a failure is raised: swallowing it would let the check run unlocked and overspend the budget.
    """
    if session.get_bind().dialect.name != "postgresql":
        return
    await session.execute(text(f"SELECT pg_advisory_xact_lock({PILOT_BUDGET_ADVISORY_LOCK_ID})"))
    if lock_user_row:
        from apps.api.src.db.models.user import User
        await session.execute(select(User.id).where(User.id == user_id).with_for_update())


def _get_user_lock(user_id: str) -> asyncio.Lock:
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        loop_id = 0
    key = (user_id, loop_id)
    with _USER_LOCK_MUTEX:
        if key not in _USER_LOCKS:
            _USER_LOCKS[key] = asyncio.Lock()
        return _USER_LOCKS[key]


class IdempotencyConflictError(Exception):
    """Raised when an idempotency key was previously used by a different user or with mismatched parameters."""
    pass


class QuotaExceededError(Exception):
    """Raised when an authenticated user has exhausted their tier generation quota."""
    pass


class DailySpendingCapExceededError(Exception):
    """Raised when the platform-wide daily spend ceiling is exceeded."""
    pass


class PilotBudgetExceededError(Exception):
    """Raised when cumulative platform spend ceiling (PILOT_MAX_BUDGET_USD) would be exceeded."""
    pass


class EmergencyShutdownActiveError(Exception):
    """Raised when emergency shutdown is active and generation is blocked."""
    pass


class AIVideoService:
    """
    Core service coordinating AI video generation lifecycle state transitions,
    idempotent request deduplication, currency conversions, concurrency-safe quota
    accounting, and worker cancellation.
    """

    @staticmethod
    def calculate_cost_in_ngn(cost_usd: Decimal, exchange_rate: Decimal) -> Decimal:
        """
        Safely computes NGN cost from USD using exact Decimal arithmetic,
        quantized to 2 decimal places with standard financial rounding (ROUND_HALF_UP).
        """
        if cost_usd < Decimal("0"):
            raise ValueError("Cost cannot be negative")
        if exchange_rate <= Decimal("0"):
            raise ValueError("Exchange rate must be positive")
        return (cost_usd * exchange_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @classmethod
    async def get_by_idempotency_key(
        cls,
        session: AsyncSession,
        idempotency_key: str
    ) -> Optional[AIVideoGeneration]:
        """Queries an existing generation job by its idempotency key."""
        stmt = select(AIVideoGeneration).where(AIVideoGeneration.idempotency_key == idempotency_key)
        result = await session.execute(stmt)
        return result.scalars().first()

    @classmethod
    async def get_cumulative_pilot_spend(cls, session: AsyncSession) -> Decimal:
        """
        Computes the platform-wide cumulative pilot spend in USD across all creators:
        - Any job with actual_provider_cost > 0 (COMPLETED, or FAILED/CANCELLED post-render): actual_provider_cost
        - Completed jobs without explicit actual cost: estimated_provider_cost
        - Active reservations (QUEUED, SUBMITTING, SUBMITTED, PROCESSING, DOWNLOADING,
          VALIDATING, CANCELLING, UNKNOWN_SUBMISSION): estimated_provider_cost
        - Released jobs without provider charges (FAILED, CANCELLED with actual_provider_cost == 0): $0.00
        """
        spend_case = case(
            # 1. Any record where actual provider cost was incurred must count towards spend (AI-V6 C-02)
            (
                and_(
                    AIVideoGeneration.actual_provider_cost.isnot(None),
                    AIVideoGeneration.actual_provider_cost > 0
                ),
                AIVideoGeneration.actual_provider_cost
            ),
            # 2. Completed jobs without explicit actual_provider_cost fall back to estimated_provider_cost
            (
                AIVideoGeneration.status == GenerationStatus.COMPLETED.value,
                func.coalesce(AIVideoGeneration.estimated_provider_cost, 0.0)
            ),
            # 3. Active in-flight reservations
            (
                AIVideoGeneration.status.in_(ACTIVE_RESERVATION_STATES),
                func.coalesce(AIVideoGeneration.estimated_provider_cost, 0.0)
            ),
            else_=0.0
        )
        stmt = select(func.coalesce(func.sum(spend_case), 0.0))
        result = await session.execute(stmt)
        total = result.scalar()
        if total is None:
            return Decimal("0.0000")
        return Decimal(str(total)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    @classmethod
    async def get_user_quota(
        cls,
        session: AsyncSession,
        user_id: str,
        tier: str = "free"
    ) -> Dict[str, Any]:
        """
        Computes the current quota and model-weighted credit metrics for a creator:
        - Reserved credits/seconds: in-flight jobs in ACTIVE_RESERVATION_STATES
        - Used credits/seconds: COMPLETED jobs
        - Released credits/seconds: FAILED / CANCELLED jobs (do not consume quota)
        - Remaining credits/seconds: total quota - (reserved + used)
        """
        normalized_tier = (tier or "free").lower()
        total_quota = float(DEFAULT_TIER_QUOTAS.get(normalized_tier, DEFAULT_TIER_QUOTAS["free"]))

        # Query in-flight jobs for model-weighted credit calculation
        in_flight_stmt = select(AIVideoGeneration).where(
            AIVideoGeneration.user_id == user_id,
            AIVideoGeneration.status.in_(ACTIVE_RESERVATION_STATES)
        )
        in_flight_res = await session.execute(in_flight_stmt)
        in_flight_jobs = in_flight_res.scalars().all()

        reserved_seconds = 0.0
        reserved_credits = Decimal("0.0")
        for job in in_flight_jobs:
            reserved_seconds += float(job.requested_duration)
            job_params = job.parameters or {}
            if "reserved_credits" in job_params:
                job_cr = Decimal(str(job_params["reserved_credits"]))
            else:
                job_cr = calculate_required_credits(job.provider, job.model, job.requested_duration)
            reserved_credits += job_cr
        active_jobs_count = len(in_flight_jobs)

        # Query completed jobs for actual credit consumption
        used_stmt = select(AIVideoGeneration).where(
            AIVideoGeneration.user_id == user_id,
            AIVideoGeneration.status == GenerationStatus.COMPLETED.value
        )
        used_res = await session.execute(used_stmt)
        completed_jobs = used_res.scalars().all()

        used_seconds = 0.0
        used_credits = Decimal("0.0")
        for job in completed_jobs:
            dur = float(job.output_duration or job.requested_duration)
            used_seconds += dur
            used_credits += calculate_required_credits(job.provider, job.model, dur)

        # Total jobs count
        total_stmt = select(func.count(AIVideoGeneration.id)).where(AIVideoGeneration.user_id == user_id)
        total_res = await session.execute(total_stmt)
        total_jobs_count = int(total_res.scalar() or 0)

        total_credits_dec = Decimal(str(total_quota))
        consumed_credits = used_credits + reserved_credits
        remaining_credits_dec = max(Decimal("0.0"), total_credits_dec - consumed_credits)

        consumed_seconds = used_seconds + reserved_seconds
        remaining_seconds = max(0.0, total_quota - consumed_seconds)

        return {
            "tier": normalized_tier,
            "total_quota_seconds": round(total_quota, 2),
            "used_seconds": round(used_seconds, 2),
            "reserved_seconds": round(reserved_seconds, 2),
            "remaining_seconds": round(remaining_seconds, 2),
            "total_credits": float(round(total_credits_dec, 2)),
            "used_credits": float(round(used_credits, 2)),
            "reserved_credits": float(round(reserved_credits, 2)),
            "remaining_credits": float(round(remaining_credits_dec, 2)),
            "active_jobs_count": active_jobs_count,
            "total_jobs_count": total_jobs_count,
        }

    @classmethod
    async def reserve_and_create_generation(
        cls,
        session: AsyncSession,
        *,
        user_id: str,
        user_tier: str,
        project_id: Optional[str],
        provider: str,
        model: str,
        generation_mode: GenerationMode,
        prompt: str,
        idempotency_key: str,
        negative_prompt: Optional[str] = None,
        source_image_asset_id: Optional[str] = None,
        input_asset_references: Optional[list] = None,
        parameters: Optional[Dict[str, Any]] = None,
        aspect_ratio: str = "16:9",
        requested_duration: float = 5.0,
        requested_resolution: str = "1080p",
        estimated_cost_usd: Decimal = Decimal("0.0000"),
        exchange_rate: Decimal = Decimal("1600.00"),
    ) -> Tuple[AIVideoGeneration, bool]:
        """
        Concurrency-safe entrypoint that:
        1. Checks emergency shutdown safeguards first (fails closed).
        2. Checks idempotency.
           - If duplicate key by different user -> IdempotencyConflictError
           - If duplicate key by same user with different parameters -> IdempotencyConflictError
           - If duplicate key by same user with identical parameters -> returns existing record without re-charging quota/budget (created=False).
        3. Serializes concurrent submissions via global in-process mutex and PostgreSQL advisory xact lock.
        4. Computes platform-wide cumulative pilot spend against PILOT_MAX_BUDGET_USD. If exceeded -> PilotBudgetExceededError.
        5. Computes active and used tier quota. If remaining quota < requested_credits -> QuotaExceededError.
        6. Persists the new record in QUEUED status (created=True).
        """
        # Step 0: Emergency shutdown precedence (fails closed before any DB work or reservations)
        if getattr(settings, "AI_VIDEO_EMERGENCY_SHUTDOWN", False):
            raise EmergencyShutdownActiveError(
                "AI video generation is temporarily disabled due to emergency shutdown."
            )

        user_lock = _get_user_lock(user_id)
        async with user_lock:
            # Step 1: Fast idempotency lookup
            existing = await cls.get_by_idempotency_key(session, idempotency_key)
            mode_val = generation_mode.value if isinstance(generation_mode, GenerationMode) else generation_mode

            if existing:
                if existing.user_id != user_id:
                    raise IdempotencyConflictError(
                        f"Idempotency key '{idempotency_key}' is already bound to a different user."
                    )
                # Verify parameter parity
                if (
                    existing.prompt != prompt or
                    existing.generation_mode != mode_val or
                    existing.aspect_ratio != aspect_ratio or
                    abs(float(existing.requested_duration) - float(requested_duration)) > 0.01 or
                    existing.source_image_asset_id != source_image_asset_id
                ):
                    raise IdempotencyConflictError(
                        "Idempotency key reused with different request data."
                    )
                # Safe Recovery from Ambiguous Celery Dispatch Failure:
                # If a previous submission experienced DISPATCH_FAILED, its quota was released
                # and worker never ran. When the client retries with the same idempotency key:
                if existing.status == GenerationStatus.FAILED.value and existing.last_error_code == "DISPATCH_FAILED":
                    logger.info("Retrying generation %s after prior DISPATCH_FAILED", existing.id)
                    async with _PILOT_BUDGET_MUTEX:
                        await _lock_pilot_budget(session, user_id, lock_user_row=False)

                        max_budget = getattr(settings, "PILOT_MAX_BUDGET_USD", Decimal("10.00"))
                        current_spend = await cls.get_cumulative_pilot_spend(session)
                        if (current_spend + existing.estimated_provider_cost) > max_budget:
                            raise PilotBudgetExceededError(
                                f"Cumulative pilot budget exceeded. Current spend: ${current_spend:.4f}, "
                                f"estimated cost: ${existing.estimated_provider_cost:.4f}, max budget: ${max_budget:.2f}."
                            )

                        quota_info = await cls.get_user_quota(session, user_id, user_tier)
                        if quota_info["remaining_seconds"] < requested_duration:
                            raise QuotaExceededError(
                                f"AI video generation quota exceeded. Remaining: {quota_info['remaining_seconds']:.1f}s, requested: {requested_duration:.1f}s."
                            )
                        existing.status = GenerationStatus.QUEUED.value
                        existing.last_error_code = None
                        existing.last_error_message = None
                        existing.attempt_count += 1
                        await session.commit()
                        await session.refresh(existing)
                        return existing, True

                logger.info("Idempotent request detected. Returning existing generation job %s without new budget reservation", existing.id)
                return existing, False

            # Step 2: Atomic Concurrency-Safe Budget and Quota Check
            async with _PILOT_BUDGET_MUTEX:
                # Distributed synchronization across worker and API processes (PostgreSQL only)
                await _lock_pilot_budget(session, user_id)

                if estimated_cost_usd == Decimal("0.0000"):
                    estimated_cost_usd = estimate_generation_cost(provider, model, requested_duration)

                if estimated_cost_usd > MAX_GENERATION_COST_USD:
                    raise ValueError(
                        f"Estimated generation cost (${estimated_cost_usd:.2f}) exceeds maximum single-generation cap (${MAX_GENERATION_COST_USD:.2f})."
                    )

                # Platform-wide cumulative pilot budget cap enforcement
                max_budget = getattr(settings, "PILOT_MAX_BUDGET_USD", Decimal("10.00"))
                current_spend = await cls.get_cumulative_pilot_spend(session)
                if (current_spend + estimated_cost_usd) > max_budget:
                    raise PilotBudgetExceededError(
                        f"Cumulative pilot budget exceeded. Current spend: ${current_spend:.4f}, "
                        f"estimated cost: ${estimated_cost_usd:.4f}, max budget: ${max_budget:.2f}."
                    )

                required_credits = float(calculate_required_credits(provider, model, requested_duration))
                quota_info = await cls.get_user_quota(session, user_id, user_tier)

                if quota_info["remaining_credits"] < required_credits:
                    raise QuotaExceededError(
                        f"AI video generation quota exceeded. Required: {required_credits:.1f} credits, remaining: {quota_info['remaining_credits']:.1f} credits."
                    )

                # Step 3: Insert new generation in QUEUED state
                converted_ngn = cls.calculate_cost_in_ngn(estimated_cost_usd, exchange_rate)
                now = get_utc_now()

                cap = get_model_capability(provider, model)
                pricing_version = cap.pricing_version if cap else "2026-11-01-v1"
                credit_weight = float(cap.credit_weight) if cap else 1.0

                merged_parameters = dict(parameters or {})
                merged_parameters.update({
                    "pricing_version": pricing_version,
                    "credit_weight": credit_weight,
                    "reserved_credits": required_credits,
                })

                generation = AIVideoGeneration(
                    id=str(uuid.uuid4()),
                    user_id=user_id,
                    project_id=project_id,
                    provider=provider,
                    model=model,
                    generation_mode=mode_val,
                    prompt=prompt,
                    negative_prompt=negative_prompt,
                    source_image_asset_id=source_image_asset_id,
                    input_asset_references=input_asset_references or [],
                    parameters=merged_parameters,
                    aspect_ratio=aspect_ratio,
                    requested_duration=requested_duration,
                    requested_resolution=requested_resolution,
                    status=GenerationStatus.QUEUED.value,
                    progress_percentage=0,
                    estimated_provider_cost=estimated_cost_usd,
                    actual_provider_cost=Decimal("0.0000"),
                    original_billing_currency="USD",
                    exchange_rate=exchange_rate,
                    conversion_timestamp=now,
                    converted_amount=converted_ngn,
                    converted_currency="NGN",
                    idempotency_key=idempotency_key,
                    attempt_count=1,
                    output_metadata={}
                )

                session.add(generation)
                await session.commit()
                await session.refresh(generation)
                return generation, True

    @classmethod
    async def create_or_get_generation(
        cls,
        session: AsyncSession,
        *,
        user_id: str,
        project_id: Optional[str],
        provider: str,
        model: str,
        generation_mode: GenerationMode,
        prompt: str,
        idempotency_key: str,
        negative_prompt: Optional[str] = None,
        source_image_asset_id: Optional[str] = None,
        input_asset_references: Optional[list] = None,
        parameters: Optional[Dict[str, Any]] = None,
        aspect_ratio: str = "16:9",
        requested_duration: float = 5.0,
        requested_resolution: str = "1080p",
        estimated_cost_usd: Decimal = Decimal("0.0000"),
        exchange_rate: Decimal = Decimal("1600.00"),
    ) -> Tuple[AIVideoGeneration, bool]:
        """
        Backwards-compatible wrapper without tier check (defaults to 'admin' unlimited tier).
        """
        return await cls.reserve_and_create_generation(
            session,
            user_id=user_id,
            user_tier="admin",
            project_id=project_id,
            provider=provider,
            model=model,
            generation_mode=generation_mode,
            prompt=prompt,
            idempotency_key=idempotency_key,
            negative_prompt=negative_prompt,
            source_image_asset_id=source_image_asset_id,
            input_asset_references=input_asset_references,
            parameters=parameters,
            aspect_ratio=aspect_ratio,
            requested_duration=requested_duration,
            requested_resolution=requested_resolution,
            estimated_cost_usd=estimated_cost_usd,
            exchange_rate=exchange_rate,
        )

    @classmethod
    async def cancel_generation(
        cls,
        session: AsyncSession,
        generation_id: str,
        user_id: str
    ) -> Tuple[Optional[AIVideoGeneration], str]:
        """
        Cancels a generation job respecting terminal-state protection and concurrency locks.
        - If not found or owned by different user: returns (None, "Not found")
        - If job is in terminal state (COMPLETED, FAILED, CANCELLED): does not alter state, returns (job, "Terminal")
        - If active (QUEUED, SUBMITTED, PROCESSING, DOWNLOADING, VALIDATING): transitions to CANCELLED,
          releasing reserved quota immediately.
        """
        user_lock = _get_user_lock(user_id)
        async with user_lock:
            stmt = select(AIVideoGeneration).where(
                AIVideoGeneration.id == generation_id,
                AIVideoGeneration.user_id == user_id
            ).with_for_update()
            res = await session.execute(stmt)
            generation = res.scalars().first()

            if not generation:
                return None, "AI video generation job not found."

            if generation.status in TERMINAL_STATES:
                return generation, f"Job is already in terminal state '{generation.status}' and cannot be cancelled."

            if generation.status == GenerationStatus.QUEUED.value:
                generation.transition_to(GenerationStatus.CANCELLED.value)
                await session.commit()
                await session.refresh(generation)
                logger.info("Queued job %s cancelled directly before provider submission.", generation_id)
                return generation, "Job successfully cancelled. Quota reservation released."

            try:
                # In-flight jobs transition to CANCELLING; quota is held until provider confirms
                generation.transition_to(GenerationStatus.CANCELLING.value)
                await session.commit()
                await session.refresh(generation)
                logger.info("Job %s transitioned to CANCELLING. Awaiting provider confirmation.", generation_id)
                return generation, "Cancellation initiated. Awaiting provider confirmation."
            except InvalidStateTransitionError:
                return generation, f"Job is currently in phase '{generation.status}' and can no longer be cancelled."

    @classmethod
    def transition_status(
        cls,
        generation: AIVideoGeneration,
        target_status: GenerationStatus,
        *,
        progress: Optional[int] = None,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        provider_job_id: Optional[str] = None,
        output_asset_id: Optional[str] = None,
        storage_key: Optional[str] = None,
        output_duration: Optional[float] = None,
        output_resolution: Optional[str] = None,
        output_file_size: Optional[int] = None,
        actual_cost_usd: Optional[Decimal] = None,
        output_metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Applies a state transition to an existing generation record with strict validation.
        Updates associated metadata, outputs, or error logs accordingly.
        """
        new_status_val = target_status.value if isinstance(target_status, GenerationStatus) else target_status
        
        # Enforce transition rules via the model method
        generation.transition_to(
            new_status_val,
            error_code=error_code,
            error_message=error_message,
            progress=progress
        )

        if provider_job_id:
            generation.provider_job_id = provider_job_id
        if output_asset_id:
            generation.output_asset_id = output_asset_id
        if storage_key:
            generation.storage_key = storage_key
        if output_duration is not None:
            generation.output_duration = output_duration
        if output_resolution:
            generation.output_resolution = output_resolution
        if output_file_size is not None:
            generation.output_file_size = output_file_size
        if actual_cost_usd is not None:
            generation.actual_provider_cost = actual_cost_usd
            if generation.exchange_rate:
                generation.converted_amount = cls.calculate_cost_in_ngn(
                    actual_cost_usd, generation.exchange_rate
                )
        if output_metadata:
            generation.output_metadata = {**generation.output_metadata, **output_metadata}

    @classmethod
    async def reconcile_unknown_submission(
        cls,
        session: AsyncSession,
        generation_id: str,
        *,
        admin_user_id: str,
        resolution: str,
        provider_task_id: Optional[str] = None,
        actual_cost_usd: Optional[Decimal] = None,
        notes: Optional[str] = None,
    ) -> AIVideoGeneration:
        """
        Manual operator reconciliation procedure for jobs in UNKNOWN_SUBMISSION state.
        NEVER automatically resubmits ambiguous jobs.

        Permitted resolutions:
        1. 'CONFIRMED_FAILED_NO_CHARGE': Operator verified on provider dashboard that no task was created
           and no charges occurred. Transitions to FAILED with actual_provider_cost = $0.00, releasing reservation.
        2. 'CONFIRMED_BILLED_UPSTREAM': Operator verified that provider accepted task and charged credits.
           Settles actual_provider_cost (e.g. $0.25) against budget ceiling and marks FAILED.
        3. 'CONFIRMED_FOUND_IN_FLIGHT': Operator located upstream task ID. Transitions to SUBMITTED
           with provider_job_id, allowing worker polling loop to resume without re-submitting.
        """
        stmt = select(AIVideoGeneration).where(AIVideoGeneration.id == generation_id).with_for_update()
        res = await session.execute(stmt)
        record = res.scalars().first()
        if not record:
            raise ValueError(f"Generation '{generation_id}' not found.")

        if record.status != GenerationStatus.UNKNOWN_SUBMISSION.value:
            raise ValueError(
                f"Generation '{generation_id}' is in status '{record.status}', not 'UNKNOWN_SUBMISSION'. "
                f"Manual reconciliation is only permitted for ambiguous UNKNOWN_SUBMISSION jobs."
            )

        norm_res = (resolution or "").strip().upper()
        now_iso = datetime.now(timezone.utc).isoformat()
        params = dict(record.parameters or {})
        params["reconciled_by"] = admin_user_id
        params["reconciled_at"] = now_iso
        params["reconciliation_notes"] = notes or ""
        params["reconciliation_resolution"] = norm_res

        logger.warning(
            "[AUDIT] Generation %s manually reconciled by admin %s with resolution '%s'. Notes: %s",
            generation_id, admin_user_id, norm_res, notes or "None"
        )

        if norm_res == "CONFIRMED_FAILED_NO_CHARGE":
            record.transition_to(
                GenerationStatus.FAILED.value,
                error_code="MANUALLY_RECONCILED_NO_CHARGE",
                error_message=notes or "Operator confirmed no upstream task created. Quota released.",
            )
            record.actual_provider_cost = Decimal("0.0000")
            record.settled_at = datetime.now(timezone.utc)
            params["circuit_broken"] = False
            record.parameters = params
            await session.commit()
            return record

        elif norm_res == "CONFIRMED_BILLED_UPSTREAM":
            settled_cost = actual_cost_usd if actual_cost_usd is not None else record.estimated_provider_cost
            record.transition_to(
                GenerationStatus.FAILED.value,
                error_code="MANUALLY_RECONCILED_BILLED",
                error_message=notes or "Operator confirmed upstream charges occurred. Cost settled.",
            )
            record.actual_provider_cost = settled_cost
            record.settled_at = datetime.now(timezone.utc)
            if provider_task_id:
                record.provider_job_id = provider_task_id
            params["circuit_broken"] = False
            record.parameters = params
            await session.commit()
            return record

        elif norm_res == "CONFIRMED_FOUND_IN_FLIGHT":
            if not provider_task_id or not str(provider_task_id).strip():
                raise ValueError("Resolution 'CONFIRMED_FOUND_IN_FLIGHT' requires a valid provider_task_id.")
            record.provider_job_id = provider_task_id.strip()
            record.transition_to(GenerationStatus.SUBMITTED.value, progress=10)
            params["circuit_broken"] = False
            record.parameters = params
            await session.commit()
            return record

        else:
            raise ValueError(
                f"Invalid reconciliation resolution '{resolution}'. Must be one of: "
                f"CONFIRMED_FAILED_NO_CHARGE, CONFIRMED_BILLED_UPSTREAM, CONFIRMED_FOUND_IN_FLIGHT. "
                f"Automatic resubmission is strictly prohibited."
            )
