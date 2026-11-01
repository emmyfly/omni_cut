import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, Dict, Any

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


class MockJobRecord:
    def __init__(
        self,
        job_id: str,
        user_id: str,
        prompt: str,
        duration_seconds: float,
        aspect_ratio: str,
        resolution: str,
        mode: str,
        estimated_cost_usd: Decimal,
        polls_to_complete: int = 3,
        fail_at_poll: Optional[int] = None,
        failure_error_code: Optional[str] = None
    ):
        self.job_id = job_id
        self.user_id = user_id
        self.prompt = prompt
        self.duration_seconds = duration_seconds
        self.aspect_ratio = aspect_ratio
        self.resolution = resolution
        self.mode = mode
        self.estimated_cost_usd = estimated_cost_usd
        self.actual_cost_usd = estimated_cost_usd
        self.status = "SUBMITTED"
        self.progress_percentage = 10
        self.poll_count = 0
        self.polls_to_complete = polls_to_complete
        self.fail_at_poll = fail_at_poll
        self.failure_error_code = failure_error_code
        self.error_code: Optional[str] = None
        self.error_message: Optional[str] = None
        self.created_at = datetime.now(timezone.utc)
        self.video_url: Optional[str] = None


class MockAIVideoProvider(BaseAIVideoProvider):
    """
    Deterministic in-memory mock video provider for local testing and CI/CD.
    Simulates asynchronous job lifecycles, configurable polling steps, deterministic
    progress increments, and simulated failure modes without external API requests.
    """

    def __init__(
        self,
        default_polls_to_complete: int = 3,
        cost_per_second_usd: Decimal = Decimal("0.0500"),
        simulate_failure: Optional[str] = None
    ):
        self._default_polls_to_complete = default_polls_to_complete
        self._cost_per_second = cost_per_second_usd
        self.simulate_failure = simulate_failure
        self.jobs: Dict[str, MockJobRecord] = {}

    @property
    def provider_name(self) -> str:
        return "mock"

    def _check_simulation_failure(self) -> None:
        if self.simulate_failure == "auth_error":
            raise VideoProviderAuthenticationError("Mock provider simulated authentication failure (invalid API key)", provider="mock")
        elif self.simulate_failure == "rate_limit":
            raise VideoProviderRateLimitError("Mock provider simulated rate limit reached (HTTP 429)", provider="mock")
        elif self.simulate_failure == "timeout":
            raise VideoProviderTimeoutError("Mock provider simulated request timeout", provider="mock")
        elif self.simulate_failure == "invalid_input":
            raise VideoProviderInvalidInputError("Mock provider simulated invalid input rejection", provider="mock")
        elif self.simulate_failure == "insufficient_credits":
            raise VideoProviderInsufficientCreditsError("Mock provider simulated insufficient account balance", provider="mock")

    async def generate_from_text(self, request: TextToVideoRequest) -> VideoGenerationJobResponse:
        self._check_simulation_failure()

        if len(request.prompt.strip()) == 0:
            raise VideoProviderInvalidInputError("Prompt cannot be empty", provider="mock")

        job_id = f"mock-txt-{uuid.uuid4().hex[:12]}"
        estimated_cost = Decimal(str(request.duration_seconds)) * self._cost_per_second

        record = MockJobRecord(
            job_id=job_id,
            user_id=request.user_id,
            prompt=request.prompt,
            duration_seconds=request.duration_seconds,
            aspect_ratio=request.aspect_ratio,
            resolution=request.resolution,
            mode="TEXT_TO_VIDEO",
            estimated_cost_usd=estimated_cost,
            polls_to_complete=self._default_polls_to_complete,
            fail_at_poll=1 if self.simulate_failure == "job_failed" else None,
            failure_error_code="MOCK_SIMULATED_FAILURE" if self.simulate_failure == "job_failed" else None
        )
        self.jobs[job_id] = record

        return VideoGenerationJobResponse(
            provider=self.provider_name,
            provider_job_id=job_id,
            status="SUBMITTED",
            estimated_cost_usd=estimated_cost,
            submitted_at=record.created_at,
            raw_metadata={"mock": True, "mode": "text_to_video", "request_seed": request.seed}
        )

    async def generate_from_image(self, request: ImageToVideoRequest) -> VideoGenerationJobResponse:
        self._check_simulation_failure()

        if len(request.prompt.strip()) == 0:
            raise VideoProviderInvalidInputError("Prompt cannot be empty", provider="mock")

        if not request.image_url and not request.image_storage_key and not request.source_image_asset_id:
            raise VideoProviderInvalidInputError("At least one source image reference must be provided", provider="mock")

        job_id = f"mock-img-{uuid.uuid4().hex[:12]}"
        estimated_cost = Decimal(str(request.duration_seconds)) * self._cost_per_second

        record = MockJobRecord(
            job_id=job_id,
            user_id=request.user_id,
            prompt=request.prompt,
            duration_seconds=request.duration_seconds,
            aspect_ratio=request.aspect_ratio,
            resolution=request.resolution,
            mode="IMAGE_TO_VIDEO",
            estimated_cost_usd=estimated_cost,
            polls_to_complete=self._default_polls_to_complete,
            fail_at_poll=1 if self.simulate_failure == "job_failed" else None,
            failure_error_code="MOCK_SIMULATED_FAILURE" if self.simulate_failure == "job_failed" else None
        )
        self.jobs[job_id] = record

        return VideoGenerationJobResponse(
            provider=self.provider_name,
            provider_job_id=job_id,
            status="SUBMITTED",
            estimated_cost_usd=estimated_cost,
            submitted_at=record.created_at,
            raw_metadata={"mock": True, "mode": "image_to_video", "motion_bucket_id": request.motion_bucket_id}
        )

    async def get_job_status(self, provider_job_id: str) -> VideoJobStatusResponse:
        self._check_simulation_failure()

        record = self.jobs.get(provider_job_id)
        if not record:
            raise VideoProviderJobNotFoundError(f"Mock job '{provider_job_id}' not found", provider="mock")

        # If already terminal, return existing terminal status
        if record.status in {"COMPLETED", "FAILED", "CANCELLED"}:
            return VideoJobStatusResponse(
                provider=self.provider_name,
                provider_job_id=record.job_id,
                status=record.status,
                progress_percentage=record.progress_percentage,
                error_code=record.error_code,
                error_message=record.error_message,
                raw_metadata={"mock": True, "poll_count": record.poll_count, "terminal": True}
            )

        record.poll_count += 1

        # Check for simulated poll failure
        if record.fail_at_poll and record.poll_count >= record.fail_at_poll:
            record.status = "FAILED"
            record.error_code = record.failure_error_code or "SIMULATED_FAILURE"
            record.error_message = "Mock provider simulated GPU rendering failure during processing"
            return VideoJobStatusResponse(
                provider=self.provider_name,
                provider_job_id=record.job_id,
                status="FAILED",
                progress_percentage=record.progress_percentage,
                error_code=record.error_code,
                error_message=record.error_message,
                raw_metadata={"mock": True, "poll_count": record.poll_count}
            )

        # Deterministic state progression based on poll iteration
        if record.poll_count >= record.polls_to_complete:
            record.status = "COMPLETED"
            record.progress_percentage = 100
            record.video_url = f"mock://omnicut-tests/ai-video/{record.job_id}.mp4"
        elif record.poll_count == 1:
            record.status = "PROCESSING"
            record.progress_percentage = 35
        elif record.poll_count == 2:
            record.status = "PROCESSING"
            record.progress_percentage = 75
        else:
            fraction = min(0.95, record.poll_count / max(1, record.polls_to_complete))
            record.status = "PROCESSING"
            record.progress_percentage = int(fraction * 100)

        return VideoJobStatusResponse(
            provider=self.provider_name,
            provider_job_id=record.job_id,
            status=record.status,
            progress_percentage=record.progress_percentage,
            raw_metadata={"mock": True, "poll_count": record.poll_count}
        )

    async def cancel_job(self, provider_job_id: str) -> VideoJobCancelResponse:
        self._check_simulation_failure()

        record = self.jobs.get(provider_job_id)
        if not record:
            raise VideoProviderJobNotFoundError(f"Mock job '{provider_job_id}' not found", provider="mock")

        if record.status in {"COMPLETED", "FAILED"}:
            return VideoJobCancelResponse(
                provider=self.provider_name,
                provider_job_id=provider_job_id,
                cancelled=False,
                cancellation_outcome="REJECTED_TOO_LATE",
                message=f"Cannot cancel job in terminal state '{record.status}'",
                raw_metadata={"mock": True, "status": record.status}
            )

        record.status = "CANCELLED"
        return VideoJobCancelResponse(
            provider=self.provider_name,
            provider_job_id=provider_job_id,
            cancelled=True,
            message="Mock job cancelled successfully",
            raw_metadata={"mock": True, "status": "CANCELLED"}
        )

    async def get_job_result(self, provider_job_id: str) -> VideoJobResultResponse:
        self._check_simulation_failure()

        record = self.jobs.get(provider_job_id)
        if not record:
            raise VideoProviderJobNotFoundError(f"Mock job '{provider_job_id}' not found", provider="mock")

        if record.status != "COMPLETED":
            return VideoJobResultResponse(
                provider=self.provider_name,
                provider_job_id=record.job_id,
                status=record.status,
                video_url=None,
                raw_metadata={"mock": True, "error": "Job is not yet completed"}
            )

        width, height = (1920, 1080) if record.aspect_ratio == "16:9" else (
            (1080, 1920) if record.aspect_ratio == "9:16" else (1080, 1080)
        )

        return VideoJobResultResponse(
            provider=self.provider_name,
            provider_job_id=record.job_id,
            status="COMPLETED",
            video_url=record.video_url,
            duration_seconds=record.duration_seconds,
            width=width,
            height=height,
            file_size_bytes=int(record.duration_seconds * 1_500_000),  # ~1.5 MB/sec mock MP4
            mime_type="video/mp4",
            actual_cost_usd=record.actual_cost_usd,
            raw_metadata={"mock": True, "rendered_at": datetime.now(timezone.utc).isoformat()}
        )

