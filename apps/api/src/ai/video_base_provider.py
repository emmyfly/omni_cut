from abc import ABC, abstractmethod
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, Dict, Any, List
from pydantic import BaseModel, Field, field_validator


# ── Standardized Exceptions ──────────────────────────────────────────────────

class VideoProviderError(Exception):
    """Base exception for all AI video provider errors."""
    def __init__(self, message: str, provider: str = "unknown", raw_response: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.raw_response = raw_response or {}


class VideoProviderAuthenticationError(VideoProviderError):
    """Raised when authentication or API credentials fail with the video provider."""
    pass


class VideoProviderRateLimitError(VideoProviderError):
    """Raised when provider rate limits or concurrency quotas are exceeded."""
    pass


class VideoProviderTimeoutError(VideoProviderError):
    """Raised when provider API requests or polling operations exceed configured deadlines."""
    pass


class VideoProviderInvalidInputError(VideoProviderError):
    """Raised when inputs (prompts, aspect ratio, source image) fail provider constraints."""
    pass


class VideoProviderInsufficientCreditsError(VideoProviderError):
    """Raised when provider balance or billing credits are insufficient to execute the generation."""
    pass


class VideoProviderJobNotFoundError(VideoProviderError):
    """Raised when a queried provider task or job ID is not recognized by the provider."""
    pass


# ── Request Data Models ──────────────────────────────────────────────────────

ALLOWED_ASPECT_RATIOS = {"16:9", "9:16", "1:1", "4:5"}
ALLOWED_RESOLUTIONS = {"720p", "1080p", "4k"}


class TextToVideoRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000, description="Text prompt describing the desired video clip.")
    model: str = Field(default="mock-video-v1", description="Provider model identifier.")
    negative_prompt: Optional[str] = Field(default=None, max_length=1000, description="Attributes to explicitly avoid.")
    duration_seconds: float = Field(default=5.0, ge=1.0, le=30.0, description="Length of requested clip in seconds.")
    aspect_ratio: str = Field(default="16:9", description="Aspect ratio: 16:9, 9:16, 1:1, or 4:5.")
    resolution: str = Field(default="1080p", description="Output resolution: 720p, 1080p, or 4k.")
    audio_enabled: bool = Field(default=False, description="Whether to request native synchronized audio synthesis.")
    style_preset: Optional[str] = Field(default=None, description="Visual style preset (e.g. cinematic, anime, documentary).")
    seed: Optional[int] = Field(default=None, ge=0, description="Deterministic generation seed.")
    user_id: str = Field(..., min_length=1, description="OmniCut user identifier requesting the generation.")
    idempotency_key: str = Field(..., min_length=1, description="Unique client idempotency token.")
    extra_params: Dict[str, Any] = Field(default_factory=dict, description="Provider-specific advanced parameters.")

    @field_validator("aspect_ratio")
    @classmethod
    def validate_aspect_ratio(cls, v: str) -> str:
        if v not in ALLOWED_ASPECT_RATIOS:
            raise ValueError(f"Invalid aspect_ratio '{v}'. Allowed options: {sorted(list(ALLOWED_ASPECT_RATIOS))}")
        return v

    @field_validator("resolution")
    @classmethod
    def validate_resolution(cls, v: str) -> str:
        if v.lower() not in ALLOWED_RESOLUTIONS:
            raise ValueError(f"Invalid resolution '{v}'. Allowed options: {sorted(list(ALLOWED_RESOLUTIONS))}")
        return v.lower()


class ImageToVideoRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000, description="Guidance prompt for animating the image.")
    model: str = Field(default="mock-video-v1", description="Provider model identifier.")
    image_url: Optional[str] = Field(default=None, description="Publicly accessible or presigned URL of the source image.")
    image_storage_key: Optional[str] = Field(default=None, description="Storage object key of the source image in R2/S3.")
    source_image_asset_id: Optional[str] = Field(default=None, description="OmniCut asset identifier of source image.")
    negative_prompt: Optional[str] = Field(default=None, max_length=1000)
    duration_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    aspect_ratio: str = Field(default="16:9")
    resolution: str = Field(default="1080p")
    audio_enabled: bool = Field(default=False)
    motion_bucket_id: Optional[int] = Field(default=None, ge=1, le=255, description="Provider motion intensity parameter.")
    seed: Optional[int] = Field(default=None, ge=0)
    user_id: str = Field(..., min_length=1)
    idempotency_key: str = Field(..., min_length=1)
    extra_params: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("aspect_ratio")
    @classmethod
    def validate_aspect_ratio(cls, v: str) -> str:
        if v not in ALLOWED_ASPECT_RATIOS:
            raise ValueError(f"Invalid aspect_ratio '{v}'. Allowed options: {sorted(list(ALLOWED_ASPECT_RATIOS))}")
        return v

    @field_validator("resolution")
    @classmethod
    def validate_resolution(cls, v: str) -> str:
        if v.lower() not in ALLOWED_RESOLUTIONS:
            raise ValueError(f"Invalid resolution '{v}'. Allowed options: {sorted(list(ALLOWED_RESOLUTIONS))}")
        return v.lower()


# ── Response Data Models ─────────────────────────────────────────────────────

class VideoGenerationJobResponse(BaseModel):
    provider: str
    provider_job_id: str
    status: str
    estimated_cost_usd: Decimal
    submitted_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    raw_metadata: Dict[str, Any] = Field(default_factory=dict)


class VideoJobStatusResponse(BaseModel):
    provider: str
    provider_job_id: str
    status: str  # QUEUED, SUBMITTED, PROCESSING, DOWNLOADING, VALIDATING, COMPLETED, FAILED, CANCELLED
    progress_percentage: int = Field(default=0, ge=0, le=100)
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    raw_metadata: Dict[str, Any] = Field(default_factory=dict)


class VideoJobCancelResponse(BaseModel):
    provider: str
    provider_job_id: str
    cancelled: bool
    cancellation_outcome: str = Field(default="CONFIRMED", description="Outcome: CONFIRMED, REJECTED_TOO_LATE, or AMBIGUOUS")
    message: Optional[str] = None
    raw_metadata: Dict[str, Any] = Field(default_factory=dict)


class VideoJobResultResponse(BaseModel):
    provider: str
    provider_job_id: str
    status: str
    video_url: Optional[str] = None
    duration_seconds: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None
    file_size_bytes: Optional[int] = None
    mime_type: str = "video/mp4"
    actual_cost_usd: Optional[Decimal] = None
    raw_metadata: Dict[str, Any] = Field(default_factory=dict)


# ── Abstract Base Class ──────────────────────────────────────────────────────

class BaseAIVideoProvider(ABC):
    """
    Abstract interface for AI video generation providers (e.g. Runway, Google Veo, Mock).
    Enforces typed request/response structures, error normalization, and lifecycle operations.
    """

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Unique provider identifier (e.g. 'runway', 'google_veo', 'mock')."""
        pass

    @abstractmethod
    async def generate_from_text(self, request: TextToVideoRequest) -> VideoGenerationJobResponse:
        """
        Dispatches a text-to-video generation job to the provider.
        Returns initial submission metadata and provider job identifier.
        """
        pass

    @abstractmethod
    async def generate_from_image(self, request: ImageToVideoRequest) -> VideoGenerationJobResponse:
        """
        Dispatches an image-to-video animation job to the provider.
        Returns initial submission metadata and provider job identifier.
        """
        pass

    @abstractmethod
    async def get_job_status(self, provider_job_id: str) -> VideoJobStatusResponse:
        """
        Queries the current status and progress percentage of a generation job.
        """
        pass

    @abstractmethod
    async def cancel_job(self, provider_job_id: str) -> VideoJobCancelResponse:
        """
        Attempts to cancel an active in-flight generation task at the provider.
        """
        pass

    @abstractmethod
    async def get_job_result(self, provider_job_id: str) -> VideoJobResultResponse:
        """
        Retrieves the completed video artifact download URL, dimensions, and actual cost.
        """
        pass

    async def reconcile_cost(self, provider_job_id: str) -> Optional[Decimal]:
        """
        Retrieves actual billed cost when the provider supports post-hoc cost reconciliation.
        Default implementation returns None.
        """
        return None

