import uuid
from decimal import Decimal
from enum import Enum
from typing import Optional, List, Dict, Any, Set
from datetime import datetime, timezone

from sqlalchemy import (
    String, Integer, Float, BigInteger, ForeignKey, JSON, 
    Numeric, DateTime, Index
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from apps.api.src.db.base import Base, TimestampMixin, get_utc_now


class GenerationStatus(str, Enum):
    QUEUED = "QUEUED"
    SUBMITTING = "SUBMITTING"
    SUBMITTED = "SUBMITTED"
    PROCESSING = "PROCESSING"
    DOWNLOADING = "DOWNLOADING"
    VALIDATING = "VALIDATING"
    CANCELLING = "CANCELLING"
    UNKNOWN_SUBMISSION = "UNKNOWN_SUBMISSION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class GenerationMode(str, Enum):
    TEXT_TO_VIDEO = "TEXT_TO_VIDEO"
    IMAGE_TO_VIDEO = "IMAGE_TO_VIDEO"
    ANIMATION = "ANIMATION"


TERMINAL_STATES: Set[str] = {
    GenerationStatus.COMPLETED.value,
    GenerationStatus.FAILED.value,
    GenerationStatus.CANCELLED.value,
}

VALID_STATE_TRANSITIONS: Dict[str, Set[str]] = {
    GenerationStatus.QUEUED.value: {
        GenerationStatus.SUBMITTING.value,
        GenerationStatus.SUBMITTED.value,
        GenerationStatus.CANCELLING.value,
        GenerationStatus.CANCELLED.value,
        GenerationStatus.FAILED.value,
    },
    GenerationStatus.SUBMITTING.value: {
        GenerationStatus.SUBMITTED.value,
        GenerationStatus.UNKNOWN_SUBMISSION.value,
        GenerationStatus.CANCELLING.value,
        GenerationStatus.CANCELLED.value,
        GenerationStatus.FAILED.value,
    },
    GenerationStatus.SUBMITTED.value: {
        GenerationStatus.PROCESSING.value,
        GenerationStatus.CANCELLING.value,
        GenerationStatus.CANCELLED.value,
        GenerationStatus.FAILED.value,
    },
    GenerationStatus.PROCESSING.value: {
        GenerationStatus.DOWNLOADING.value,
        GenerationStatus.CANCELLING.value,
        GenerationStatus.CANCELLED.value,
        GenerationStatus.FAILED.value,
    },
    GenerationStatus.DOWNLOADING.value: {
        GenerationStatus.VALIDATING.value,
        GenerationStatus.FAILED.value,
    },
    GenerationStatus.VALIDATING.value: {
        GenerationStatus.COMPLETED.value,
        GenerationStatus.FAILED.value,
    },
    GenerationStatus.CANCELLING.value: {
        GenerationStatus.CANCELLED.value,
        GenerationStatus.PROCESSING.value,
        GenerationStatus.DOWNLOADING.value,
        GenerationStatus.COMPLETED.value,
        GenerationStatus.FAILED.value,
    },
    GenerationStatus.UNKNOWN_SUBMISSION.value: {
        GenerationStatus.SUBMITTED.value,
        GenerationStatus.FAILED.value,
    },
    GenerationStatus.COMPLETED.value: set(),
    GenerationStatus.FAILED.value: set(),
    GenerationStatus.CANCELLED.value: set(),
}


class InvalidStateTransitionError(ValueError):
    """Raised when an illegal lifecycle state transition is attempted on AIVideoGeneration."""
    pass


class AIVideoGeneration(Base, TimestampMixin):
    __tablename__ = "ai_video_generations"

    # Identity and ownership
    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    project_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True
    )

    # Provider information
    provider: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    generation_mode: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    provider_job_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    provider_metadata: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    # Generation input
    prompt: Mapped[str] = mapped_column(String(2000), nullable=False)
    negative_prompt: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    source_image_asset_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True
    )
    input_asset_references: Mapped[List[Dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    parameters: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    aspect_ratio: Mapped[str] = mapped_column(String(20), default="16:9", nullable=False)
    requested_duration: Mapped[float] = mapped_column(Float, default=5.0, nullable=False)
    requested_resolution: Mapped[str] = mapped_column(String(20), default="1080p", nullable=False)

    # Job lifecycle: exactly 8 states
    status: Mapped[str] = mapped_column(
        String(50),
        default=GenerationStatus.QUEUED.value,
        index=True,
        nullable=False
    )
    progress_percentage: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Output information (R2/S3 storage details and asset reference)
    output_asset_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True
    )
    storage_key: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    output_duration: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    output_resolution: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    output_file_size: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    mime_type: Mapped[Optional[str]] = mapped_column(String(100), default="video/mp4", nullable=True)
    output_metadata: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    # Cost tracking: Financial values use Numeric (never float!)
    estimated_provider_cost: Mapped[Decimal] = mapped_column(
        Numeric(12, 4),
        default=Decimal("0.0000"),
        nullable=False
    )
    actual_provider_cost: Mapped[Decimal] = mapped_column(
        Numeric(12, 4),
        default=Decimal("0.0000"),
        nullable=False
    )
    original_billing_currency: Mapped[str] = mapped_column(String(10), default="USD", nullable=False)
    exchange_rate: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 4), nullable=True)
    conversion_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    converted_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2),
        default=Decimal("0.00"),
        nullable=False
    )
    converted_currency: Mapped[str] = mapped_column(String(10), default="NGN", nullable=False)

    # Reliability & Idempotency
    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        unique=True,
        index=True,
        nullable=False
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    last_error_code: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    last_error_message: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    user = relationship("User", backref="ai_video_generations")
    project = relationship("Project", backref="ai_video_generations")
    output_asset = relationship("Asset", foreign_keys=[output_asset_id], backref="generation_job")
    source_image_asset = relationship("Asset", foreign_keys=[source_image_asset_id])

    __table_args__ = (
        Index("ix_ai_video_user_status", "user_id", "status"),
        Index("ix_ai_video_created_at", "created_at"),
    )

    def transition_to(
        self,
        new_status: str,
        *,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        progress: Optional[int] = None
    ) -> None:
        """
        Transitions the generation job to a new state enforcing the 8-state machine rules.
        Raises InvalidStateTransitionError if the transition is illegal or attempts to restart
        a terminal job.
        """
        current_status = self.status

        # Disallow any transition out of terminal states
        if current_status in TERMINAL_STATES:
            raise InvalidStateTransitionError(
                f"Cannot transition terminal job from {current_status} to {new_status}. "
                "Terminal states (COMPLETED, FAILED, CANCELLED) cannot be changed."
            )

        valid_targets = VALID_STATE_TRANSITIONS.get(current_status, set())
        if new_status not in valid_targets:
            raise InvalidStateTransitionError(
                f"Illegal state transition from {current_status} to {new_status}. "
                f"Valid transitions are: {sorted(list(valid_targets))}"
            )

        self.status = new_status

        now = get_utc_now()
        if new_status == GenerationStatus.SUBMITTED.value and not self.submitted_at:
            self.submitted_at = now

        if new_status in TERMINAL_STATES:
            self.completed_at = now

        if progress is not None:
            self.progress_percentage = max(0, min(100, progress))
        elif new_status == GenerationStatus.COMPLETED.value:
            self.progress_percentage = 100

        if error_code:
            self.last_error_code = error_code
        if error_message:
            self.last_error_message = error_message

