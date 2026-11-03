import logging
from decimal import Decimal
from typing import Optional, Dict, Any, List
import httpx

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
from apps.api.src.ai.capability_registry import estimate_generation_cost
from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)

RUNWAY_API_VERSION = "2024-11-06"
DEFAULT_RUNWAY_BASE_URL = "https://api.dev.runwayml.com"

DISALLOWED_API_KEY_PLACEHOLDERS = {
    "test_runway_secret_placeholder",
    "placeholder",
    "replace_me",
    "changeme",
    "your_api_key_here",
    "your_runway_api_key_here",
    "sk_runway_test_secret",
    "runway_api_key",
    "none",
    "null",
    "undefined",
    "test_secret",
}


class RunwayAIVideoProvider(BaseAIVideoProvider):
    """
    Concrete adapter for the Runway Dev API (v1).
    Supports Gen-4 Turbo, Gen-4.5, and unified models via asynchronous task polling.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: str = DEFAULT_RUNWAY_BASE_URL,
        http_client: Optional[httpx.AsyncClient] = None,
        timeout: float = 30.0,
    ):
        resolved_key = api_key if api_key is not None else getattr(settings, "RUNWAY_API_KEY", None)
        self._api_key = resolved_key.strip() if (resolved_key and isinstance(resolved_key, str)) else None
        self._base_url = base_url.rstrip("/")
        self._custom_client = http_client
        self._timeout = timeout

    @property
    def provider_name(self) -> str:
        return "runway"

    @property
    def api_key(self) -> Optional[str]:
        return self._api_key

    def validate_credentials(self) -> None:
        """
        Validates that the Runway API key is present and not a known placeholder or malformed.
        Never discloses or logs the actual key in exception messages.
        """
        if not self._api_key:
            raise VideoProviderAuthenticationError(
                "Runway API key is missing or unconfigured. Live provider requests are forbidden.",
                provider=self.provider_name
            )
        clean = self._api_key.strip().lower()
        if clean in DISALLOWED_API_KEY_PLACEHOLDERS:
            raise VideoProviderAuthenticationError(
                "Runway API key is invalid or set to a disallowed placeholder credential.",
                provider=self.provider_name
            )
        if len(self._api_key.strip()) < 6:
            raise VideoProviderAuthenticationError(
                "Runway API key is too short or malformed.",
                provider=self.provider_name
            )

    def _get_headers(self) -> Dict[str, str]:
        self.validate_credentials()
        return {
            "Authorization": f"Bearer {self._api_key}",
            "X-Runway-Version": RUNWAY_API_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _map_ratio(self, aspect_ratio: str, resolution: str) -> str:
        res = (resolution or "720p").lower()
        if aspect_ratio == "16:9":
            return "1920:1080" if res in ("1080p", "4k") else "1280:720"
        elif aspect_ratio == "9:16":
            return "1080:1920" if res in ("1080p", "4k") else "720:1280"
        elif aspect_ratio == "1:1":
            return "1024:1024"
        return "1280:720"

    def _handle_error_response(self, response: httpx.Response, action: str) -> None:
        try:
            body = response.json()
        except Exception:
            body = {"error": response.text}

        msg = body.get("error") or body.get("message") or f"Runway API error during {action}: HTTP {response.status_code}"
        
        if response.status_code in (401, 403):
            raise VideoProviderAuthenticationError(msg, provider=self.provider_name, raw_response=body)
        elif response.status_code == 429:
            raise VideoProviderRateLimitError(msg, provider=self.provider_name, raw_response=body)
        elif response.status_code == 402:
            raise VideoProviderInsufficientCreditsError(msg, provider=self.provider_name, raw_response=body)
        elif response.status_code == 404:
            raise VideoProviderJobNotFoundError(msg, provider=self.provider_name, raw_response=body)
        elif response.status_code == 400:
            raise VideoProviderInvalidInputError(msg, provider=self.provider_name, raw_response=body)
        elif response.status_code >= 500:
            raise VideoProviderTimeoutError(msg, provider=self.provider_name, raw_response=body)
        else:
            raise VideoProviderError(msg, provider=self.provider_name, raw_response=body)

    async def _execute_request(self, method: str, path: str, json_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = f"{self._base_url}{path}"
        headers = self._get_headers()

        if self._custom_client:
            try:
                resp = await self._custom_client.request(method, url, headers=headers, json=json_data, timeout=self._timeout)
            except httpx.TimeoutException as te:
                raise VideoProviderTimeoutError(f"Runway network timeout connecting to {url}: {te}", provider=self.provider_name)
            except httpx.RequestError as re:
                raise VideoProviderError(f"Runway connection error: {re}", provider=self.provider_name)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                try:
                    resp = await client.request(method, url, headers=headers, json=json_data)
                except httpx.TimeoutException as te:
                    raise VideoProviderTimeoutError(f"Runway network timeout connecting to {url}: {te}", provider=self.provider_name)
                except httpx.RequestError as re:
                    raise VideoProviderError(f"Runway connection error: {re}", provider=self.provider_name)

        if resp.status_code >= 400:
            self._handle_error_response(resp, f"{method} {path}")

        try:
            return resp.json()
        except Exception:
            return {"status": "OK", "raw": resp.text}

    async def generate_from_text(self, request: TextToVideoRequest) -> VideoGenerationJobResponse:
        model_name = request.model or "gen4.5"
        if model_name.lower() == "gen4_turbo":
            raise VideoProviderInvalidInputError(
                "Runway Gen-4 Turbo ('gen4_turbo') is strictly restricted to image-to-video (POST /v1/image_to_video) and requires a promptImage. Standalone text-to-video is not supported for this model.",
                provider=self.provider_name
            )

        ratio = self._map_ratio(request.aspect_ratio, request.resolution)
        duration = int(request.duration_seconds)

        payload: Dict[str, Any] = {
            "promptText": request.prompt,
            "model": model_name,
            "ratio": ratio,
            "duration": duration,
            "watermark": False,
        }
        if request.seed is not None:
            payload["seed"] = request.seed
        if request.extra_params:
            payload.update(request.extra_params)

        data = await self._execute_request("POST", "/v1/text_to_video", payload)
        task_id = data.get("id")
        if not task_id:
            raise VideoProviderError("Runway response did not include a valid task 'id'", provider=self.provider_name, raw_response=data)

        estimated_cost = estimate_generation_cost(self.provider_name, model_name, request.duration_seconds)

        return VideoGenerationJobResponse(
            provider=self.provider_name,
            provider_job_id=task_id,
            status="QUEUED",
            estimated_cost_usd=estimated_cost,
            raw_metadata=data,
        )

    async def generate_from_image(self, request: ImageToVideoRequest) -> VideoGenerationJobResponse:
        model_name = request.model or "gen4_turbo"
        ratio = self._map_ratio(request.aspect_ratio, request.resolution)
        duration = int(request.duration_seconds)

        image_input = request.image_url
        if not image_input and request.image_storage_key:
            image_input = f"https://media.omnicut.africa/{request.image_storage_key}"

        if not image_input or not str(image_input).strip():
            raise VideoProviderInvalidInputError(
                "Runway Gen-4 Turbo image_to_video requires a valid, non-empty 'promptImage' (HTTPS URL, Base64 Data URI, or runway:// URI).",
                provider=self.provider_name
            )

        payload: Dict[str, Any] = {
            "promptText": request.prompt,
            "promptImage": image_input,
            "model": model_name,
            "ratio": ratio,
            "duration": duration,
            "watermark": False,
        }
        if request.seed is not None:
            payload["seed"] = request.seed
        if request.extra_params:
            payload.update(request.extra_params)

        data = await self._execute_request("POST", "/v1/image_to_video", payload)
        task_id = data.get("id")
        if not task_id:
            raise VideoProviderError("Runway response did not include a valid task 'id'", provider=self.provider_name, raw_response=data)

        estimated_cost = estimate_generation_cost(self.provider_name, model_name, request.duration_seconds)

        return VideoGenerationJobResponse(
            provider=self.provider_name,
            provider_job_id=task_id,
            status="QUEUED",
            estimated_cost_usd=estimated_cost,
            raw_metadata=data,
        )

    async def get_job_status(self, provider_job_id: str) -> VideoJobStatusResponse:
        data = await self._execute_request("GET", f"/v1/tasks/{provider_job_id}")
        raw_status = (data.get("status") or "PENDING").upper()

        if raw_status == "SUCCEEDED":
            normalized_status = "COMPLETED"
            progress = 100
        elif raw_status == "RUNNING":
            normalized_status = "PROCESSING"
            ratio = float(data.get("progressRatio") or 0.3)
            progress = max(15, min(80, int(ratio * 100)))
        elif raw_status == "PENDING":
            normalized_status = "SUBMITTED"
            progress = 10
        elif raw_status == "CANCELLED":
            normalized_status = "CANCELLED"
            progress = 0
        elif raw_status == "FAILED":
            normalized_status = "FAILED"
            progress = 0
        else:
            normalized_status = "PROCESSING"
            progress = 25

        error_msg = data.get("failure") or data.get("error")
        error_code = data.get("failureCode") or ("RUNWAY_FAILURE" if normalized_status == "FAILED" else None)

        return VideoJobStatusResponse(
            provider=self.provider_name,
            provider_job_id=provider_job_id,
            status=normalized_status,
            progress_percentage=progress,
            error_code=error_code,
            error_message=str(error_msg) if error_msg else None,
            raw_metadata=data,
        )

    async def cancel_job(self, provider_job_id: str) -> VideoJobCancelResponse:
        try:
            data = await self._execute_request("DELETE", f"/v1/tasks/{provider_job_id}")
            return VideoJobCancelResponse(
                provider=self.provider_name,
                provider_job_id=provider_job_id,
                cancelled=True,
                cancellation_outcome="CONFIRMED",
                message="Runway task cancellation confirmed.",
                raw_metadata=data if isinstance(data, dict) else {},
            )
        except VideoProviderError as e:
            # Check if task already entered rendering completion
            if "already completed" in str(e).lower() or "too late" in str(e).lower():
                return VideoJobCancelResponse(
                    provider=self.provider_name,
                    provider_job_id=provider_job_id,
                    cancelled=False,
                    cancellation_outcome="REJECTED_TOO_LATE",
                    message="Task already finished or reached non-cancellable state.",
                    raw_metadata=e.raw_response,
                )
            raise e

    async def get_job_result(self, provider_job_id: str) -> VideoJobResultResponse:
        data = await self._execute_request("GET", f"/v1/tasks/{provider_job_id}")
        raw_status = (data.get("status") or "PENDING").upper()

        if raw_status != "SUCCEEDED":
            raise VideoProviderError(
                f"Cannot retrieve result for Runway job {provider_job_id} in status '{raw_status}'",
                provider=self.provider_name,
                raw_response=data
            )

        outputs: List[str] = data.get("output", [])
        if not outputs or not outputs[0]:
            raise VideoProviderError(
                f"Runway completed task {provider_job_id} has no output URLs in payload",
                provider=self.provider_name,
                raw_response=data
            )

        video_url = outputs[0]
        duration = float(data.get("duration") or 5.0)
        
        # Parse dimensions from ratio or defaults
        ratio = str(data.get("ratio") or "1280:720")
        if ":" in ratio:
            try:
                parts = ratio.split(":")
                w, h = int(parts[0]), int(parts[1])
            except Exception:
                w, h = 1280, 720
        else:
            w, h = 1280, 720

        # Credits reconciliation if returned by Runway
        credits_used = data.get("creditsUsed")
        if credits_used is not None:
            actual_cost = Decimal(str(credits_used)) * Decimal("0.01")
        else:
            model_id = str(data.get("model") or "gen4_turbo")
            actual_cost = estimate_generation_cost(self.provider_name, model_id, duration)

        return VideoJobResultResponse(
            provider=self.provider_name,
            provider_job_id=provider_job_id,
            status="COMPLETED",
            video_url=video_url,
            duration_seconds=duration,
            width=w,
            height=h,
            file_size_bytes=int(data.get("fileSizeBytes") or 10485760),
            mime_type="video/mp4",
            actual_cost_usd=actual_cost,
            raw_metadata=data,
        )

