from typing import Optional, Dict, Any, List
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class TextToVideoSubmitRequest(BaseModel):
    """Payload for submitting text-to-video generation requests."""
    prompt: str = Field(..., min_length=3, max_length=2000, description="Creative prompt describing desired video")
    negative_prompt: Optional[str] = Field(None, max_length=500, description="Optional negative prompt")
    aspect_ratio: str = Field("16:9", pattern=r"^(16:9|9:16|1:1|4:5)$", description="Aspect ratio")
    duration_seconds: float = Field(5.0, ge=1.0, le=30.0, description="Requested duration in seconds")
    resolution: str = Field("1080p", pattern=r"^(360p|720p|1080p|4k)$", description="Requested video resolution")
    audio_enabled: bool = Field(False, description="Whether to request synchronized native audio generation")
    project_id: Optional[str] = Field(None, description="Optional project association")
    idempotency_key: str = Field(..., min_length=8, max_length=128, description="Unique client idempotency token")
    model: str = Field("mock-video-v1", pattern=r"^(mock-video-v1|gen4_turbo|gen4.5|kling3.0_standard|gemini-omni-1.1-flash)$", description="AI video model identifier")
    provider: str = Field("mock", pattern=r"^(mock|runway|google_gemini)$", description="AI video provider name")
    parameters: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Additional model parameters")


class ImageToVideoSubmitRequest(BaseModel):
    """Payload for submitting image-to-video generation requests."""
    image_asset_id: str = Field(..., min_length=1, max_length=64, description="ID of verified user image asset")
    prompt: str = Field(..., min_length=3, max_length=2000, description="Motion prompt guiding animation")
    negative_prompt: Optional[str] = Field(None, max_length=500, description="Optional negative prompt")
    aspect_ratio: str = Field("16:9", pattern=r"^(16:9|9:16|1:1|4:5)$", description="Aspect ratio")
    duration_seconds: float = Field(5.0, ge=1.0, le=30.0, description="Requested duration in seconds")
    resolution: str = Field("1080p", pattern=r"^(360p|720p|1080p|4k)$", description="Requested video resolution")
    audio_enabled: bool = Field(False, description="Whether to request synchronized native audio generation")
    project_id: Optional[str] = Field(None, description="Optional project association")
    idempotency_key: str = Field(..., min_length=8, max_length=128, description="Unique client idempotency token")
    model: str = Field("mock-video-v1", pattern=r"^(mock-video-v1|gen4_turbo|gen4.5|kling3.0_standard|gemini-omni-1.1-flash)$", description="AI video model identifier")
    provider: str = Field("mock", pattern=r"^(mock|runway|google_gemini)$", description="AI video provider name")
    parameters: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Additional model parameters")


class AIVideoGenerationResponse(BaseModel):
    """Response representation of an AI Video Generation record."""
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    project_id: Optional[str] = None
    provider: str
    model: str
    generation_mode: str
    prompt: str
    negative_prompt: Optional[str] = None
    source_image_asset_id: Optional[str] = None
    aspect_ratio: str
    requested_duration: float
    requested_resolution: str
    status: str
    progress_percentage: int
    storage_key: Optional[str] = None
    output_duration: Optional[float] = None
    output_resolution: Optional[str] = None
    output_file_size: Optional[int] = None
    mime_type: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    idempotency_key: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    estimated_provider_cost: float
    actual_provider_cost: float
    converted_amount: float
    converted_currency: str


class AIVideoJobListResponse(BaseModel):
    """Paginated list of AI video generation jobs."""
    items: List[AIVideoGenerationResponse]
    total: int
    limit: int
    offset: int


class AIVideoQuotaResponse(BaseModel):
    """User AI generation quota metrics."""
    tier: str
    total_quota_seconds: float
    used_seconds: float
    reserved_seconds: float
    remaining_seconds: float
    total_credits: Optional[float] = None
    used_credits: Optional[float] = None
    reserved_credits: Optional[float] = None
    remaining_credits: Optional[float] = None
    active_jobs_count: int
    total_jobs_count: int


class AIVideoCancelResponse(BaseModel):
    """Response representation for cancellation requests."""
    generation_id: str
    status: str
    message: str


class ModelCapabilityResponse(BaseModel):
    """Capability specification for a registered video generation model."""
    provider_id: str
    model_id: str
    display_name: str
    description: str
    enabled: bool
    tier_access: List[str]
    supports_text_to_video: bool
    supports_image_to_video: bool
    supports_video_editing: bool
    duration_options: List[float]
    default_duration: float
    aspect_ratios: List[str]
    resolutions: List[str]
    default_resolution: str
    audio_capability: str
    pricing_version: str
    cost_per_second_usd: float
    credit_weight: float = 1.0
    estimated_latency_seconds: int
    official_doc_reference: str


class ModelCapabilityListResponse(BaseModel):
    """List of active AI video generation models."""
    models: List[ModelCapabilityResponse]
    total_count: int
    default_provider: str = "runway"
    default_model: str = "gen4_turbo"


class ReconciliationRequest(BaseModel):
    """Payload for manual reconciliation of an UNKNOWN_SUBMISSION job."""
    resolution: str = Field(..., description="CONFIRMED_FAILED_NO_CHARGE, CONFIRMED_BILLED_UPSTREAM, or CONFIRMED_FOUND_IN_FLIGHT")
    provider_task_id: Optional[str] = Field(None, description="Runway task ID if found upstream")
    actual_cost_usd: Optional[float] = Field(None, description="Actual provider cost incurred in USD")
    notes: Optional[str] = Field(None, description="Operator audit notes")


class ReconciliationResponse(BaseModel):
    """Response returned after manual reconciliation."""
    generation_id: str
    status: str
    resolution: str
    actual_provider_cost_usd: float
    reconciled_by: str
    reconciled_at: str
    message: str


