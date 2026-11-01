import os
import io
import uuid
import json
import pytest
from decimal import Decimal
from unittest.mock import patch, MagicMock, AsyncMock
import httpx
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.security import get_current_user
from apps.api.src.db.models.user import User
from apps.api.tests.conftest import TestingSessionLocal
from apps.api.src.ai.capability_registry import (
    CAPABILITY_REGISTRY,
    AudioCapability,
    ModelCapability,
    get_model_capability,
    list_active_models,
    validate_generation_parameters,
    estimate_generation_cost,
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
from apps.api.src.ai.providers.runway_video_provider import RunwayAIVideoProvider
from apps.api.src.ai.providers.google_omni_provider import GoogleOmniVideoProvider
from apps.worker.src.media.ingestion import (
    validate_media_url_safety,
    ingest_provider_video,
    SSRFValidationError,
    MAX_ALLOWED_MEDIA_BYTES,
)
from apps.worker.src.tasks.video_gen import (
    get_video_provider,
    register_video_provider,
    _ACTIVE_PROVIDERS,
)
from apps.api.src.services.storage_service import BaseStorageService


class MockStorageService(BaseStorageService):
    def __init__(self):
        self._storage = {}

    async def generate_upload_url(self, key: str, content_type: str, expires_in: int = 3600):
        return {"upload_url": f"http://test/{key}", "method": "PUT", "key": key}

    async def get_download_url(self, key: str, expires_in: int = 3600):
        return f"http://test/{key}"

    async def save_file_bytes(self, key: str, data: bytes, content_type = None):
        self._storage[key] = data
        return key

    async def save_local_file(self, key: str, local_file_path: str, content_type = None):
        return key

    async def download_to_file(self, key: str, destination_path: str):
        return destination_path

    async def file_exists(self, key: str):
        return key in self._storage

    async def delete_file(self, key: str):
        return self._storage.pop(key, None) is not None

    async def get_file_bytes(self, key: str) -> bytes:
        return self._storage.get(key, b"")


from apps.api.src.core.config import settings


@pytest.fixture(autouse=True)
def scoped_rate_limit_setting():
    prev = settings.RATE_LIMIT_ENABLED
    settings.RATE_LIMIT_ENABLED = False
    yield
    settings.RATE_LIMIT_ENABLED = prev


async def _create_test_user(email: str, tier: str = "creator") -> User:
    async with TestingSessionLocal() as session:
        user = User(
            id=str(uuid.uuid4()),
            email=email,
            hashed_password="mockpasswordhash",
            full_name=f"Creator {email}",
            tier=tier,
            is_active=True,
            is_superuser=False,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


# ══════════════════════════════════════════════════════════════════════════════
# 1. CAPABILITY REGISTRY & COST MODEL TESTS
# ══════════════════════════════════════════════════════════════════════════════

def test_capability_registry_model_lookup():
    """Verifies retrieval of models by composite key and fallback model_id."""
    runway_cap = get_model_capability("runway", "gen4_turbo")
    assert runway_cap is not None
    assert runway_cap.provider_id == "runway"
    assert runway_cap.model_id == "gen4_turbo"
    assert runway_cap.cost_per_second_usd == Decimal("0.0500")
    assert runway_cap.audio_capability == AudioCapability.SILENT_ONLY

    # Fallback lookup by model_id
    fallback_cap = get_model_capability("unknown_provider", "gen4_turbo")
    assert fallback_cap is not None
    assert fallback_cap.model_id == "gen4_turbo"

    # Google Gemini Omni Flash lookup
    gemini_cap = get_model_capability("google_gemini", "gemini-omni-1.1-flash")
    assert gemini_cap is not None
    assert gemini_cap.provider_id == "google_gemini"
    assert gemini_cap.audio_capability == AudioCapability.NATIVE_SYNCHRONIZED

    # Nonexistent model
    assert get_model_capability("foo", "bar-nonexistent") is None


def test_capability_registry_tier_filtering():
    """Verifies that tier-based filtering restricts model visibility correctly."""
    free_models = list_active_models(user_tier="free")
    free_model_ids = {m.model_id for m in free_models}
    assert "mock-video-v1" in free_model_ids
    assert "gen4_turbo" not in free_model_ids  # Requires creator+

    creator_models = list_active_models(user_tier="creator")
    creator_model_ids = {m.model_id for m in creator_models}
    assert "gen4_turbo" in creator_model_ids
    assert "gen4.5" not in creator_model_ids  # Requires pro+

    pro_models = list_active_models(user_tier="pro")
    pro_model_ids = {m.model_id for m in pro_models}
    assert "gen4_turbo" in pro_model_ids
    assert "gen4.5" in pro_model_ids
    assert "gemini-omni-1.1-flash" in pro_model_ids


def test_capability_registry_parameter_validation():
    """Verifies parameter validation rules for duration, aspect ratio, resolution, and tier."""
    # Valid parameters for Runway Gen-4 Turbo
    cap = validate_generation_parameters(
        provider_id="runway",
        model_id="gen4_turbo",
        duration=5.0,
        aspect_ratio="16:9",
        resolution="720p",
        user_tier="creator",
    )
    assert cap.model_id == "gen4_turbo"

    # Invalid duration for Runway Gen-4 Turbo (allowed: [5.0, 10.0])
    with pytest.raises(ValueError, match="Duration 15.0s is not supported"):
        validate_generation_parameters(
            provider_id="runway",
            model_id="gen4_turbo",
            duration=15.0,
            aspect_ratio="16:9",
            resolution="720p",
            user_tier="creator",
        )

    # Invalid aspect ratio for Runway Gen-4 Turbo (allowed: ['16:9', '9:16', '1:1'])
    with pytest.raises(ValueError, match="Aspect ratio '4:5' is not supported"):
        validate_generation_parameters(
            provider_id="runway",
            model_id="gen4_turbo",
            duration=5.0,
            aspect_ratio="4:5",
            resolution="720p",
            user_tier="creator",
        )

    # Invalid tier access
    with pytest.raises(ValueError, match="restricted to"):
        validate_generation_parameters(
            provider_id="runway",
            model_id="gen4_turbo",
            duration=5.0,
            aspect_ratio="16:9",
            resolution="720p",
            user_tier="free",
        )


def test_estimate_generation_cost():
    """Verifies pricing computation according to provider specifications."""
    # Mock is always 0
    assert estimate_generation_cost("mock", "mock-video-v1", 10.0) == Decimal("0.0000")

    # Runway Gen-4 Turbo ($0.05/sec, min 5.0s)
    assert estimate_generation_cost("runway", "gen4_turbo", 5.0) == Decimal("0.2500")
    assert estimate_generation_cost("runway", "gen4_turbo", 10.0) == Decimal("0.5000")

    # Runway Gen-4.5 ($0.12/sec, min 5.0s)
    assert estimate_generation_cost("runway", "gen4.5", 10.0) == Decimal("1.2000")

    # Google Gemini Omni Flash ($0.10/sec)
    assert estimate_generation_cost("google_gemini", "gemini-omni-1.1-flash", 5.0, with_audio=True) == Decimal("0.5000")


# ══════════════════════════════════════════════════════════════════════════════
# 2. RUNWAY AI VIDEO PROVIDER CONTRACT TESTS (MOCK HTTP)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_runway_provider_generate_from_text():
    """Verifies Runway text-to-video request payload construction and queuing."""
    mock_response = httpx.Response(
        200,
        json={
            "id": "rw_task_abc123",
            "status": "PENDING",
            "createdAt": "2026-11-01T20:00:00Z",
        },
        request=httpx.Request("POST", "https://api.dev.runwayml.com/v1/text_to_video"),
    )
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = mock_response

    provider = RunwayAIVideoProvider(api_key="rw_test_key", http_client=mock_client)
    req = TextToVideoRequest(
        prompt="A soaring eagle over the Sahara dunes",
        model="gen4_turbo",
        duration_seconds=5.0,
        aspect_ratio="16:9",
        resolution="720p",
        seed=42,
        user_id="usr_test",
        idempotency_key="idemp_123",
    )

    result = await provider.generate_from_text(req)
    assert result.provider == "runway"
    assert result.provider_job_id == "rw_task_abc123"
    assert result.status == "QUEUED"
    assert result.estimated_cost_usd == Decimal("0.2500")

    # Verify HTTP request inspection
    mock_client.request.assert_called_once()
    method, url = mock_client.request.call_args[0]
    kwargs = mock_client.request.call_args[1]
    assert method == "POST"
    assert url == "https://api.dev.runwayml.com/v1/text_to_video"
    assert kwargs["headers"]["Authorization"] == "Bearer rw_test_key"
    assert kwargs["headers"]["X-Runway-Version"] == "2024-11-06"
    assert kwargs["json"]["promptText"] == "A soaring eagle over the Sahara dunes"
    assert kwargs["json"]["model"] == "gen4_turbo"
    assert kwargs["json"]["ratio"] == "1280:720"
    assert kwargs["json"]["duration"] == 5
    assert kwargs["json"]["seed"] == 42


@pytest.mark.asyncio
async def test_runway_provider_generate_from_image():
    """Verifies Runway image-to-video request payload construction."""
    mock_response = httpx.Response(
        200,
        json={"id": "rw_task_img_456", "status": "PENDING"},
        request=httpx.Request("POST", "https://api.dev.runwayml.com/v1/image_to_video"),
    )
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = mock_response

    provider = RunwayAIVideoProvider(api_key="rw_test_key", http_client=mock_client)
    req = ImageToVideoRequest(
        prompt="Camera zooms into the mountains",
        image_url="https://media.omnicut.africa/assets/base.jpg",
        model="gen4_turbo",
        duration_seconds=10.0,
        aspect_ratio="16:9",
        resolution="1080p",
        user_id="usr_test",
        idempotency_key="idemp_456",
    )

    result = await provider.generate_from_image(req)
    assert result.provider_job_id == "rw_task_img_456"
    assert result.status == "QUEUED"
    assert result.estimated_cost_usd == Decimal("0.5000")

    kwargs = mock_client.request.call_args[1]
    assert kwargs["json"]["promptImage"] == "https://media.omnicut.africa/assets/base.jpg"
    assert kwargs["json"]["ratio"] == "1920:1080"


@pytest.mark.asyncio
async def test_runway_provider_status_polling():
    """Verifies status mapping across RUNNING, SUCCEEDED, and FAILED states."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)

    # 1. RUNNING state
    mock_client.request.return_value = httpx.Response(
        200,
        json={"id": "task_1", "status": "RUNNING", "progressRatio": 0.55},
        request=httpx.Request("GET", "https://api.dev.runwayml.com/v1/tasks/task_1"),
    )
    st1 = await provider.get_job_status("task_1")
    assert st1.status == "PROCESSING"
    assert st1.progress_percentage == 55

    # 2. SUCCEEDED state
    mock_client.request.return_value = httpx.Response(
        200,
        json={"id": "task_1", "status": "SUCCEEDED", "progressRatio": 1.0},
        request=httpx.Request("GET", "https://api.dev.runwayml.com/v1/tasks/task_1"),
    )
    st2 = await provider.get_job_status("task_1")
    assert st2.status == "COMPLETED"
    assert st2.progress_percentage == 100

    # 3. FAILED state
    mock_client.request.return_value = httpx.Response(
        200,
        json={"id": "task_1", "status": "FAILED", "failure": "Safety policy violation", "failureCode": "CONTENT_FLAGGED"},
        request=httpx.Request("GET", "https://api.dev.runwayml.com/v1/tasks/task_1"),
    )
    st3 = await provider.get_job_status("task_1")
    assert st3.status == "FAILED"
    assert st3.error_code == "CONTENT_FLAGGED"
    assert "Safety policy violation" in st3.error_message


@pytest.mark.asyncio
async def test_runway_provider_cancellation():
    """Verifies successful cancellation and late cancellation handling."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)

    # 1. Successful cancellation
    mock_client.request.return_value = httpx.Response(
        200,
        json={"id": "task_can", "status": "CANCELLED"},
        request=httpx.Request("DELETE", "https://api.dev.runwayml.com/v1/tasks/task_can"),
    )
    can1 = await provider.cancel_job("task_can")
    assert can1.cancelled is True
    assert can1.cancellation_outcome == "CONFIRMED"

    # 2. Rejection (too late / already completed)
    mock_client.request.return_value = httpx.Response(
        400,
        json={"error": "Task already completed and cannot be cancelled"},
        request=httpx.Request("DELETE", "https://api.dev.runwayml.com/v1/tasks/task_can"),
    )
    can2 = await provider.cancel_job("task_can")
    assert can2.cancelled is False
    assert can2.cancellation_outcome == "REJECTED_TOO_LATE"


@pytest.mark.asyncio
async def test_runway_provider_get_job_result():
    """Verifies output metadata and cost reconciliation for finished Runway job."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = httpx.Response(
        200,
        json={
            "id": "task_fin",
            "status": "SUCCEEDED",
            "output": ["https://runway-api-prod.s3.amazonaws.com/outputs/final.mp4"],
            "duration": 5.0,
            "ratio": "1280:720",
            "fileSizeBytes": 8388608,
            "creditsUsed": 25,  # 25 credits = $0.25
        },
        request=httpx.Request("GET", "https://api.dev.runwayml.com/v1/tasks/task_fin"),
    )
    provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)
    res = await provider.get_job_result("task_fin")

    assert res.status == "COMPLETED"
    assert res.video_url == "https://runway-api-prod.s3.amazonaws.com/outputs/final.mp4"
    assert res.duration_seconds == 5.0
    assert res.width == 1280
    assert res.height == 720
    assert res.file_size_bytes == 8388608
    assert res.actual_cost_usd == Decimal("0.2500")


@pytest.mark.asyncio
async def test_runway_provider_error_translation():
    """Verifies HTTP status codes translate to specific VideoProviderError subclasses."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)

    # 401 Unauthorized
    mock_client.request.return_value = httpx.Response(
        401,
        json={"error": "Invalid API Key"},
        request=httpx.Request("GET", "https://api.dev.runwayml.com/v1/tasks/t1"),
    )
    with pytest.raises(VideoProviderAuthenticationError):
        await provider.get_job_status("t1")

    # 429 Rate Limit
    mock_client.request.return_value = httpx.Response(
        429,
        json={"error": "Concurrency limit reached"},
        request=httpx.Request("GET", "https://api.dev.runwayml.com/v1/tasks/t1"),
    )
    with pytest.raises(VideoProviderRateLimitError):
        await provider.get_job_status("t1")

    # 402 Insufficient credits
    mock_client.request.return_value = httpx.Response(
        402,
        json={"error": "Insufficient team credits balance"},
        request=httpx.Request("GET", "https://api.dev.runwayml.com/v1/tasks/t1"),
    )
    with pytest.raises(VideoProviderInsufficientCreditsError):
        await provider.get_job_status("t1")


# ══════════════════════════════════════════════════════════════════════════════
# 3. GOOGLE GEMINI OMNI FLASH PROVIDER CONTRACT TESTS (MOCK HTTP)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_google_omni_provider_generate_from_text():
    """Verifies Google Gemini Omni Flash interaction creation with audio enabled."""
    mock_response = httpx.Response(
        200,
        json={
            "id": "interactions/gemini_inter_789",
            "state": "QUEUED",
        },
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/interactions"),
    )
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = mock_response

    provider = GoogleOmniVideoProvider(api_key="goog_test_key", http_client=mock_client)
    req = TextToVideoRequest(
        prompt="A bustling market in Lagos with afrobeats sound and chatter",
        model="gemini-omni-1.1-flash",
        duration_seconds=5.0,
        aspect_ratio="16:9",
        resolution="720p",
        audio_enabled=True,
        user_id="usr_test",
        idempotency_key="idemp_789",
    )

    result = await provider.generate_from_text(req)
    assert result.provider == "google_gemini"
    assert result.provider_job_id == "interactions/gemini_inter_789"
    assert result.status == "QUEUED"
    assert result.estimated_cost_usd == Decimal("0.5000")

    kwargs = mock_client.request.call_args[1]
    assert kwargs["headers"]["x-goog-api-key"] == "goog_test_key"
    assert kwargs["json"]["model"] == "gemini-omni-1.1-flash"
    assert kwargs["json"]["parameters"]["includeAudio"] is True
    assert kwargs["json"]["parameters"]["durationSeconds"] == 5.0


@pytest.mark.asyncio
async def test_google_omni_provider_generate_from_image():
    """Verifies Google Gemini Omni Flash image-to-video interaction creation."""
    mock_response = httpx.Response(
        200,
        json={
            "id": "interactions/gemini_inter_img",
            "state": "QUEUED",
        },
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/interactions"),
    )
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = mock_response

    provider = GoogleOmniVideoProvider(api_key="goog_test_key", http_client=mock_client)
    req = ImageToVideoRequest(
        prompt="The portrait smiles warmly and waves",
        image_url="https://media.omnicut.africa/portrait.jpg",
        model="gemini-omni-1.1-flash",
        duration_seconds=5.0,
        aspect_ratio="16:9",
        resolution="720p",
        user_id="usr_test",
        idempotency_key="idemp_goog_img",
    )

    result = await provider.generate_from_image(req)
    assert result.provider == "google_gemini"
    assert result.provider_job_id == "interactions/gemini_inter_img"
    assert result.status == "QUEUED"

    kwargs = mock_client.request.call_args[1]
    assert kwargs["json"]["inputMedia"][0]["uri"] == "https://media.omnicut.africa/portrait.jpg"


@pytest.mark.asyncio
async def test_google_omni_provider_status_polling():
    """Verifies Google interaction status mapping."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    provider = GoogleOmniVideoProvider(api_key="goog_key", http_client=mock_client)

    # 1. RUNNING
    mock_client.request.return_value = httpx.Response(
        200,
        json={"id": "inter_1", "state": "PROCESSING"},
        request=httpx.Request("GET", "https://generativelanguage.googleapis.com/v1beta/interactions/inter_1"),
    )
    st = await provider.get_job_status("interactions/inter_1")
    assert st.status == "PROCESSING"
    assert st.progress_percentage == 50

    # 2. COMPLETED
    mock_client.request.return_value = httpx.Response(
        200,
        json={"id": "inter_1", "state": "COMPLETED"},
        request=httpx.Request("GET", "https://generativelanguage.googleapis.com/v1beta/interactions/inter_1"),
    )
    st = await provider.get_job_status("interactions/inter_1")
    assert st.status == "COMPLETED"
    assert st.progress_percentage == 100


@pytest.mark.asyncio
async def test_google_omni_provider_get_job_result():
    """Verifies token-based cost reconciliation and output extraction."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = httpx.Response(
        200,
        json={
            "id": "inter_fin",
            "state": "COMPLETED",
            "outputVideo": {"uri": "https://storage.googleapis.com/omnicut-gemini-renders/inter_fin.mp4"},
            "parameters": {"durationSeconds": 5.0},
            "usageMetadata": {
                "candidatesTokenCount": 28960  # ~5s * 5792 tokens/sec
            },
            "fileSizeBytes": 12582912,
        },
        request=httpx.Request("GET", "https://generativelanguage.googleapis.com/v1beta/interactions/inter_fin"),
    )
    provider = GoogleOmniVideoProvider(api_key="goog_key", http_client=mock_client)
    res = await provider.get_job_result("interactions/inter_fin")

    assert res.status == "COMPLETED"
    assert res.video_url == "https://storage.googleapis.com/omnicut-gemini-renders/inter_fin.mp4"
    # Cost = (28960 / 1_000_000) * 17.50 = 0.5068 USD
    assert res.actual_cost_usd == Decimal("0.5068")


# ══════════════════════════════════════════════════════════════════════════════
# 4. SSRF & MEDIA INGESTION SECURITY TESTS
# ══════════════════════════════════════════════════════════════════════════════

def test_ssrf_safety_validation():
    """Verifies rejection of dangerous target IPs, metadata endpoints, and untrusted domains."""
    # 1. Prohibited cloud metadata service (AWS/GCP/DigitalOcean metadata)
    with pytest.raises(SSRFValidationError, match="Target IP 169.254.169.254 is inside protected private network"):
        validate_media_url_safety("http://169.254.169.254/latest/meta-data/")

    # 2. Private IP ranges (RFC 1918)
    with pytest.raises(SSRFValidationError, match="inside protected private network"):
        validate_media_url_safety("http://10.0.0.5/secret.mp4")

    with pytest.raises(SSRFValidationError, match="inside protected private network"):
        validate_media_url_safety("http://192.168.1.100/video.mp4")

    # 3. Loopback IP in production mode
    with pytest.raises(SSRFValidationError, match="Loopback IP 127.0.0.1 is blocked"):
        validate_media_url_safety("http://127.0.0.1/video.mp4", allow_local_for_testing=False)

    # 4. Disallowed external domain
    with pytest.raises(SSRFValidationError, match="not in the approved provider download whitelist"):
        validate_media_url_safety("https://attacker-c2.com/video.mp4")

    # 5. Invalid protocol
    with pytest.raises(SSRFValidationError, match="Only HTTPS is permitted"):
        validate_media_url_safety("ftp://runwayml.com/video.mp4")

    # 6. Approved whitelist domains pass
    validate_media_url_safety("https://runwayml.com/outputs/test.mp4")
    validate_media_url_safety("https://runway-api-prod.s3.amazonaws.com/outputs/test.mp4")
    validate_media_url_safety("https://storage.googleapis.com/omnicut-gemini-renders/abc.mp4")


@pytest.mark.asyncio
async def test_media_ingestion_streaming_and_persistence():
    """Verifies that ingest_provider_video streams, hashes, and stores video permanently."""
    synthetic_video_bytes = b"OMNICUT_SYNTHETIC_MP4_VIDEO_STREAMING_TEST" * 500
    storage = MockStorageService()

    # Mock streaming response
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"content-length": str(len(synthetic_video_bytes))}

    async def mock_aiter(chunk_size=1024):
        yield synthetic_video_bytes

    mock_resp.aiter_bytes = mock_aiter

    class MockStreamContext:
        async def __aenter__(self):
            return mock_resp
        async def __aexit__(self, *args):
            pass

    mock_client = MagicMock(spec=httpx.AsyncClient)
    mock_client.stream.return_value = MockStreamContext()

    perm_key, size, checksum = await ingest_provider_video(
        video_url="https://runway-api-prod.s3.amazonaws.com/outputs/test.mp4",
        user_id="user_123",
        generation_id="gen_456",
        storage_service=storage,
        http_client=mock_client,
    )

    assert perm_key == "ai_video/user_123/gen_456.mp4"
    assert size == len(synthetic_video_bytes)
    assert len(checksum) == 64  # SHA-256 hex string

    # Verify storage contains exactly the persisted bytes
    stored_bytes = await storage.get_file_bytes(perm_key)
    assert stored_bytes == synthetic_video_bytes


@pytest.mark.asyncio
async def test_media_ingestion_size_ceiling_exceeded():
    """Verifies that downloads exceeding MAX_ALLOWED_MEDIA_BYTES are aborted."""
    storage = MockStorageService()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {"content-length": str(MAX_ALLOWED_MEDIA_BYTES + 1024)}

    class MockStreamContext:
        async def __aenter__(self):
            return mock_resp
        async def __aexit__(self, *args):
            pass

    mock_client = MagicMock(spec=httpx.AsyncClient)
    mock_client.stream.return_value = MockStreamContext()

    with pytest.raises(ValueError, match="exceeds maximum allowance"):
        await ingest_provider_video(
            video_url="https://runway-api-prod.s3.amazonaws.com/outputs/huge.mp4",
            user_id="user_123",
            generation_id="gen_456",
            storage_service=storage,
            http_client=mock_client,
        )


# ══════════════════════════════════════════════════════════════════════════════
# 5. API CAPABILITY DISCOVERY ENDPOINT TESTS
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_api_models_discovery_endpoint():
    """Verifies GET /api/v1/ai-video/models lists models tailored to user tier."""
    creator_user = await _create_test_user("cap_creator@omnicut.africa", tier="creator")
    app.dependency_overrides[get_current_user] = lambda: creator_user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/v1/ai-video/models")
        assert resp.status_code == 200
        data = resp.json()

        assert "models" in data
        assert data["default_provider"] == "runway"
        assert data["default_model"] == "gen4_turbo"

        model_ids = [m["model_id"] for m in data["models"]]
        assert "gen4_turbo" in model_ids
        assert "mock-video-v1" in model_ids
        # Gen-4.5 requires pro tier, so creator cannot see it
        assert "gen4.5" not in model_ids

    # Test with Pro user
    pro_user = await _create_test_user("cap_pro@omnicut.africa", tier="pro")
    app.dependency_overrides[get_current_user] = lambda: pro_user

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/v1/ai-video/models")
        assert resp.status_code == 200
        data = resp.json()
        pro_model_ids = [m["model_id"] for m in data["models"]]
        assert "gen4.5" in pro_model_ids
        assert "gemini-omni-1.1-flash" in pro_model_ids


# ══════════════════════════════════════════════════════════════════════════════
# 6. WORKER PROVIDER DISPATCH RESOLUTION
# ══════════════════════════════════════════════════════════════════════════════

def test_worker_provider_resolution():
    """Verifies worker resolves correct provider instance."""
    # Reset active providers registry
    _ACTIVE_PROVIDERS.clear()

    mock_p = get_video_provider("mock")
    assert isinstance(mock_p, MockAIVideoProvider)

    runway_p = get_video_provider("runway")
    assert isinstance(runway_p, RunwayAIVideoProvider)

    google_p = get_video_provider("google_gemini")
    assert isinstance(google_p, GoogleOmniVideoProvider)

    # Custom provider registration
    class CustomProvider(BaseAIVideoProvider):
        @property
        def provider_name(self) -> str:
            return "custom"
        async def generate_from_text(self, request): pass
        async def generate_from_image(self, request): pass
        async def get_job_status(self, provider_job_id): pass
        async def cancel_job(self, provider_job_id): pass
        async def get_job_result(self, provider_job_id): pass

    custom_inst = CustomProvider()
    register_video_provider("custom", custom_inst)
    assert get_video_provider("custom") is custom_inst


# ══════════════════════════════════════════════════════════════════════════════
# 7. RELIABILITY, WORKER RECOVERY & SECURITY DEFENSE TESTS
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_runway_malformed_response_handling():
    """Verifies that malformed Runway responses missing task IDs raise VideoProviderError."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = httpx.Response(
        200,
        json={"unexpected_field": "no_task_id"},
        request=httpx.Request("POST", "https://api.dev.runwayml.com/v1/text_to_video"),
    )
    provider = RunwayAIVideoProvider(api_key="rw_key", http_client=mock_client)
    req = TextToVideoRequest(
        prompt="A soaring eagle",
        model="gen4_turbo",
        duration_seconds=5.0,
        aspect_ratio="16:9",
        resolution="720p",
        user_id="usr_1",
        idempotency_key="idemp_malformed",
    )
    with pytest.raises(VideoProviderError, match="did not include a valid task 'id'"):
        await provider.generate_from_text(req)


@pytest.mark.asyncio
async def test_google_omni_malformed_response_handling():
    """Verifies that malformed Google responses missing interaction IDs raise VideoProviderError."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_client.request.return_value = httpx.Response(
        200,
        json={"candidates": []},  # No 'id' or 'name'
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/interactions"),
    )
    provider = GoogleOmniVideoProvider(api_key="goog_key", http_client=mock_client)
    req = TextToVideoRequest(
        prompt="A bustling market",
        model="gemini-omni-1.1-flash",
        duration_seconds=5.0,
        aspect_ratio="16:9",
        resolution="720p",
        user_id="usr_1",
        idempotency_key="idemp_goog_malformed",
    )
    with pytest.raises(VideoProviderError, match="did not include an interaction 'id'"):
        await provider.generate_from_text(req)


@pytest.mark.asyncio
async def test_media_ingestion_redirect_to_private_ip_blocked():
    """Verifies that following a redirect to a link-local or private IP is strictly blocked by SSRF defense."""
    storage = MockStorageService()

    # Response simulates redirect from valid domain to metadata IP
    mock_resp = MagicMock()
    mock_resp.url = httpx.URL("http://169.254.169.254/latest/meta-data/")
    mock_resp.status_code = 200

    class MockStreamContext:
        async def __aenter__(self):
            return mock_resp
        async def __aexit__(self, *args):
            pass

    mock_client = MagicMock(spec=httpx.AsyncClient)
    mock_client.stream.return_value = MockStreamContext()

    with pytest.raises(SSRFValidationError, match="inside protected private network"):
        await ingest_provider_video(
            video_url="https://runwayml.com/outputs/redirect_to_metadata.mp4",
            user_id="usr_123",
            generation_id="gen_789",
            storage_service=storage,
            http_client=mock_client,
        )


@pytest.mark.asyncio
async def test_media_ingestion_empty_stream_raises():
    """Verifies that an empty (0 bytes) stream is rejected."""
    storage = MockStorageService()
    mock_resp = MagicMock()
    mock_resp.url = httpx.URL("https://runway-api-prod.s3.amazonaws.com/outputs/empty.mp4")
    mock_resp.status_code = 200
    mock_resp.headers = {"content-length": "0"}

    async def mock_empty_aiter(chunk_size=1024):
        return
        yield

    mock_resp.aiter_bytes = mock_empty_aiter

    class MockStreamContext:
        async def __aenter__(self):
            return mock_resp
        async def __aexit__(self, *args):
            pass

    mock_client = MagicMock(spec=httpx.AsyncClient)
    mock_client.stream.return_value = MockStreamContext()

    with pytest.raises(ValueError, match="was empty"):
        await ingest_provider_video(
            video_url="https://runway-api-prod.s3.amazonaws.com/outputs/empty.mp4",
            user_id="usr_123",
            generation_id="gen_empty",
            storage_service=storage,
            http_client=mock_client,
        )


@pytest.mark.asyncio
async def test_worker_recovery_skips_resubmission():
    """Verifies that if a generation already has a provider_job_id, worker recovers without duplicate submission."""
    from apps.worker.src.tasks.video_gen import run_video_generation_logic
    from apps.api.src.db.models.ai_generation import AIVideoGeneration, GenerationStatus

    # Create job with existing provider_job_id
    gen_id = str(uuid.uuid4())
    async with TestingSessionLocal() as session:
        record = AIVideoGeneration(
            id=gen_id,
            user_id=str(uuid.uuid4()),
            provider="mock",
            model="mock-video-v1",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Worker recovery test clip",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-recov-{gen_id[:8]}",
            status=GenerationStatus.SUBMITTED.value,
            provider_job_id="existing_provider_job_123",
            progress_percentage=10,
        )
        session.add(record)
        await session.commit()

    # Mock provider to ensure generate_from_text is NEVER called
    mock_provider = MockAIVideoProvider()
    mock_provider.generate_from_text = AsyncMock()

    # Run worker logic
    res = await run_video_generation_logic(
        generation_id=gen_id,
        poll_interval_seconds=0.01,
        max_poll_seconds=5.0,
        provider_override=mock_provider,
    )

    # Assert generate_from_text was never called (skipped duplicate submission)
    mock_provider.generate_from_text.assert_not_called()
    assert res["status"] in ("COMPLETED", "FAILED")


@pytest.mark.asyncio
async def test_worker_duplicate_task_on_terminal_job():
    """Verifies that redelivering a task for an already COMPLETED job immediately aborts without re-execution."""
    from apps.worker.src.tasks.video_gen import run_video_generation_logic
    from apps.api.src.db.models.ai_generation import AIVideoGeneration, GenerationStatus

    gen_id = str(uuid.uuid4())
    async with TestingSessionLocal() as session:
        record = AIVideoGeneration(
            id=gen_id,
            user_id=str(uuid.uuid4()),
            provider="mock",
            model="mock-video-v1",
            generation_mode="TEXT_TO_VIDEO",
            prompt="Terminal job clip",
            aspect_ratio="16:9",
            requested_duration=5.0,
            requested_resolution="720p",
            idempotency_key=f"idemp-term-{gen_id[:8]}",
            status=GenerationStatus.COMPLETED.value,
            provider_job_id="finished_job_999",
            progress_percentage=100,
        )
        session.add(record)
        await session.commit()

    res = await run_video_generation_logic(generation_id=gen_id)
    assert res["skipped"] is True
    assert res["terminal"] is True
    assert res["status"] == "COMPLETED"

