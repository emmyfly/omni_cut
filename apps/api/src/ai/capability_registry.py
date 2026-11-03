from decimal import Decimal
from enum import Enum
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field


class AudioCapability(str, Enum):
    NATIVE_SYNCHRONIZED = "NATIVE_SYNCHRONIZED"  # Generates synchronized video + audio natively (Google Gemini Omni Flash)
    SILENT_ONLY = "SILENT_ONLY"                  # Video only, no audio track (Runway Gen-4)
    OPTIONAL_ADDON = "OPTIONAL_ADDON"            # Audio available at extra cost (Kling via Runway)


class ModelCapability(BaseModel):
    provider_id: str = Field(..., description="Provider identifier: 'mock', 'runway', 'google_gemini'")
    model_id: str = Field(..., description="Model identifier: 'mock-video-v1', 'gen4_turbo', 'gemini-omni-1.1-flash'")
    display_name: str = Field(..., description="User-facing label")
    description: str
    enabled: bool = Field(default=True, description="Master enable/disable switch for this model")
    tier_access: List[str] = Field(default=["free", "creator", "creator_pro", "pro", "studio", "admin"])
    
    # Supported generation modes
    supports_text_to_video: bool = True
    supports_image_to_video: bool = True
    supports_video_editing: bool = False
    
    # Input bounds
    max_prompt_length: int = 1000
    supports_negative_prompt: bool = True
    
    # Output parameter bounds
    duration_options: List[float] = Field(..., description="Supported fixed durations: [5.0, 10.0]")
    default_duration: float = 5.0
    aspect_ratios: List[str] = Field(..., description="Supported ratios: ['16:9', '9:16', '1:1']")
    resolutions: List[str] = Field(..., description="Supported resolutions: ['720p', '1080p']")
    default_resolution: str = "720p"
    
    # Audio handling
    audio_capability: AudioCapability = AudioCapability.SILENT_ONLY
    
    # Pricing rules
    pricing_version: str = Field(..., description="Date-stamped pricing version: '2026-11-01'")
    cost_per_second_usd: Decimal = Field(..., description="Base generation price per second in USD")
    audio_cost_per_second_usd: Decimal = Field(default=Decimal("0.0000"), description="Additional audio fee if applicable")
    credit_weight: Decimal = Field(default=Decimal("1.0"), description="Quota credit multiplier per second relative to standard base model")
    minimum_billable_seconds: float = 5.0
    
    # Reliability & limits
    max_concurrent_provider_jobs: int = 5
    estimated_latency_seconds: int = 60
    whitelisted_download_domains: List[str] = Field(..., description="Allowed CDN domains for media download")
    
    # Governance metadata
    last_verified_date: str = "2026-11-01"
    official_doc_reference: str


# ── Canonical Declarative Registry ──────────────────────────────────────────

CAPABILITY_REGISTRY: Dict[str, ModelCapability] = {
    # 1. Deterministic Mock Provider (Dev & Testing)
    "mock:mock-video-v1": ModelCapability(
        provider_id="mock",
        model_id="mock-video-v1",
        display_name="Mock Video Generator (Offline Testing)",
        description="Fast synthetic mock video generation for offline tests and development.",
        enabled=True,
        tier_access=["free", "creator", "creator_pro", "pro", "studio", "admin"],
        supports_text_to_video=True,
        supports_image_to_video=True,
        supports_video_editing=False,
        max_prompt_length=1000,
        supports_negative_prompt=True,
        duration_options=[5.0, 10.0, 15.0, 30.0],
        default_duration=5.0,
        aspect_ratios=["16:9", "9:16", "1:1", "4:5"],
        resolutions=["720p", "1080p", "4k"],
        default_resolution="1080p",
        audio_capability=AudioCapability.SILENT_ONLY,
        pricing_version="2026-11-01-v1",
        cost_per_second_usd=Decimal("0.0000"),
        audio_cost_per_second_usd=Decimal("0.0000"),
        credit_weight=Decimal("1.0"),
        max_concurrent_provider_jobs=50,
        estimated_latency_seconds=1,
        whitelisted_download_domains=["omnicut-tests", "localhost", "127.0.0.1"],
        official_doc_reference="OmniCut Internal Architecture",
    ),

    # 2. Runway Gen-4 Turbo (Cost-Optimized Standard - Image-to-Video Only)
    "runway:gen4_turbo": ModelCapability(
        provider_id="runway",
        model_id="gen4_turbo",
        display_name="Runway Gen-4 Turbo",
        description="High-speed, cost-optimized video generation ($0.05/sec). Image-to-video only.",
        enabled=True,
        tier_access=["creator", "creator_pro", "pro", "studio", "admin"],
        supports_text_to_video=False,
        supports_image_to_video=True,
        supports_video_editing=False,
        max_prompt_length=1000,
        supports_negative_prompt=True,
        duration_options=[5.0, 10.0],
        default_duration=5.0,
        aspect_ratios=["16:9", "9:16", "1:1"],
        resolutions=["720p", "1080p"],
        default_resolution="720p",
        audio_capability=AudioCapability.SILENT_ONLY,
        pricing_version="2026-11-01-v1",
        cost_per_second_usd=Decimal("0.0500"),
        audio_cost_per_second_usd=Decimal("0.0000"),
        credit_weight=Decimal("1.0"),
        max_concurrent_provider_jobs=5,
        estimated_latency_seconds=45,
        whitelisted_download_domains=["runwayml.com", "runway-api-prod.s3.amazonaws.com"],
        official_doc_reference="https://docs.dev.runwayml.com/guides/models/",
    ),

    # 3. Runway Gen-4.5 (High Fidelity Standard)
    "runway:gen4.5": ModelCapability(
        provider_id="runway",
        model_id="gen4.5",
        display_name="Runway Gen-4.5 (High Fidelity)",
        description="Flagship visual fidelity video generation ($0.12/sec). Silent video stream.",
        enabled=True,
        tier_access=["pro", "studio", "admin"],
        supports_text_to_video=True,
        supports_image_to_video=True,
        supports_video_editing=False,
        max_prompt_length=1000,
        supports_negative_prompt=True,
        duration_options=[5.0, 10.0],
        default_duration=5.0,
        aspect_ratios=["16:9", "9:16", "1:1"],
        resolutions=["720p", "1080p"],
        default_resolution="1080p",
        audio_capability=AudioCapability.SILENT_ONLY,
        pricing_version="2026-11-01-v1",
        cost_per_second_usd=Decimal("0.1200"),
        audio_cost_per_second_usd=Decimal("0.0000"),
        credit_weight=Decimal("2.4"),
        max_concurrent_provider_jobs=5,
        estimated_latency_seconds=90,
        whitelisted_download_domains=["runwayml.com", "runway-api-prod.s3.amazonaws.com"],
        official_doc_reference="https://docs.dev.runwayml.com/guides/models/",
    ),

    # 4. Google Gemini Omni Flash (Multimodal with Native Synchronized Audio)
    "google_gemini:gemini-omni-1.1-flash": ModelCapability(
        provider_id="google_gemini",
        model_id="gemini-omni-1.1-flash",
        display_name="Google Gemini Omni Flash (Audiovisual)",
        description="Cinematic multimodal video with synchronized native audio (~$0.10/sec at 720p).",
        enabled=True,
        tier_access=["pro", "studio", "admin"],
        supports_text_to_video=True,
        supports_image_to_video=True,
        supports_video_editing=True,
        max_prompt_length=2000,
        supports_negative_prompt=True,
        duration_options=[3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0],
        default_duration=5.0,
        aspect_ratios=["16:9", "9:16", "1:1", "4:5"],
        resolutions=["360p", "720p", "1080p", "4k"],
        default_resolution="720p",
        audio_capability=AudioCapability.NATIVE_SYNCHRONIZED,
        pricing_version="2026-11-01-v1",
        cost_per_second_usd=Decimal("0.1000"),
        audio_cost_per_second_usd=Decimal("0.0000"),
        credit_weight=Decimal("2.0"),
        max_concurrent_provider_jobs=10,
        estimated_latency_seconds=75,
        whitelisted_download_domains=["storage.googleapis.com", "generativelanguage.googleapis.com"],
        official_doc_reference="https://ai.google.dev/gemini-api/docs/omni",
    ),
}


# ── Registry Helper Functions ───────────────────────────────────────────────

def get_model_capability(provider_id: str, model_id: str) -> Optional[ModelCapability]:
    """Retrieves capability descriptor by composite key or fallback lookup."""
    key = f"{provider_id.lower()}:{model_id.lower()}"
    if key in CAPABILITY_REGISTRY:
        return CAPABILITY_REGISTRY[key]
    
    # Fallback search by model_id alone
    for cap in CAPABILITY_REGISTRY.values():
        if cap.model_id.lower() == model_id.lower():
            return cap
    return None


def list_active_models(user_tier: Optional[str] = None) -> List[ModelCapability]:
    """Lists all enabled models, optionally filtered by user tier."""
    norm_tier = (user_tier or "").lower()
    models = []
    for cap in CAPABILITY_REGISTRY.values():
        if not cap.enabled:
            continue
        if norm_tier and norm_tier not in cap.tier_access:
            continue
        models.append(cap)
    return models


def validate_generation_parameters(
    provider_id: str,
    model_id: str,
    duration: float,
    aspect_ratio: str,
    resolution: str,
    user_tier: str = "creator",
    generation_mode: Optional[str] = None,
) -> ModelCapability:
    """
    Validates generation parameters against server capability registry.
    Raises ValueError with descriptive guidance if any constraint is violated.
    """
    cap = get_model_capability(provider_id, model_id)
    if not cap:
        raise ValueError(f"Unknown or unsupported provider/model combination: '{provider_id}/{model_id}'")
    
    if not cap.enabled:
        raise ValueError(f"Model '{cap.display_name}' ({model_id}) is temporarily disabled for maintenance.")

    if generation_mode:
        norm_mode = str(generation_mode).lower().replace("-", "_")
        if norm_mode in ("text_to_video", "text") and not cap.supports_text_to_video:
            raise ValueError(
                f"Model '{cap.display_name}' ({model_id}) does not support text-to-video. "
                f"It is strictly restricted to image-to-video (POST /v1/image_to_video) and requires a promptImage."
            )
        if norm_mode in ("image_to_video", "image") and not cap.supports_image_to_video:
            raise ValueError(
                f"Model '{cap.display_name}' ({model_id}) does not support image-to-video."
            )
    
    norm_tier = (user_tier or "free").lower()
    if norm_tier not in cap.tier_access:
        raise ValueError(
            f"Model '{cap.display_name}' is restricted to '{', '.join(cap.tier_access)}' tiers. "
            f"Your current tier is '{norm_tier}'."
        )
    
    if duration not in cap.duration_options:
        raise ValueError(
            f"Duration {duration:.1f}s is not supported by {cap.display_name}. "
            f"Allowed durations: {cap.duration_options}"
        )
    
    if aspect_ratio not in cap.aspect_ratios:
        raise ValueError(
            f"Aspect ratio '{aspect_ratio}' is not supported by {cap.display_name}. "
            f"Allowed ratios: {cap.aspect_ratios}"
        )
    
    if resolution.lower() not in [r.lower() for r in cap.resolutions]:
        raise ValueError(
            f"Resolution '{resolution}' is not supported by {cap.display_name}. "
            f"Allowed resolutions: {cap.resolutions}"
        )
    
    return cap


def estimate_generation_cost(
    provider_id: str,
    model_id: str,
    duration_seconds: float,
    with_audio: bool = False,
) -> Decimal:
    """
    Calculates the estimated provider cost in USD based on model registry pricing rules.
    """
    cap = get_model_capability(provider_id, model_id)
    if not cap:
        return Decimal("0.0000")
    
    duration = max(Decimal(str(duration_seconds)), Decimal(str(cap.minimum_billable_seconds)))
    base_cost = duration * cap.cost_per_second_usd
    
    if with_audio and cap.audio_capability == AudioCapability.OPTIONAL_ADDON:
        base_cost += duration * cap.audio_cost_per_second_usd
        
    return base_cost.quantize(Decimal("0.0001"))


# ── Financial Limits & Credit Weights ───────────────────────────────────────

MAX_GENERATION_COST_USD = Decimal("5.0000")
DAILY_USER_SPEND_CAP_USD = Decimal("20.0000")


def calculate_required_credits(
    provider_id: str,
    model_id: str,
    duration_seconds: float,
) -> Decimal:
    """
    Computes required quota credits based on server-controlled model pricing weights.
    Base reference is 1.0 credit per second on standard models ($0.05/s on Runway Turbo).
    High-fidelity models consume higher weighted credits (e.g. 2.4x for Runway Gen-4.5).
    """
    cap = get_model_capability(provider_id, model_id)
    weight = cap.credit_weight if cap else Decimal("1.0")
    duration = Decimal(str(duration_seconds))
    return (duration * weight).quantize(Decimal("0.1"))


