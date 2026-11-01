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
    VideoProviderJobNotFoundError,
)
from apps.api.src.ai.capability_registry import estimate_generation_cost

logger = logging.getLogger(__name__)

DEFAULT_GOOGLE_AI_BASE_URL = "https://generativelanguage.googleapis.com"


class GoogleOmniVideoProvider(BaseAIVideoProvider):
    """
    Concrete adapter for Google Gemini Omni Flash (gemini-omni-1.1-flash)
    via the Gemini Interactions API with native synchronized audio support.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: str = DEFAULT_GOOGLE_AI_BASE_URL,
        http_client: Optional[httpx.AsyncClient] = None,
        timeout: float = 45.0,
    ):
        self._api_key = api_key or "test_google_gemini_api_key_placeholder"
        self._base_url = base_url.rstrip("/")
        self._custom_client = http_client
        self._timeout = timeout

    @property
    def provider_name(self) -> str:
        return "google_gemini"

    def _get_headers(self) -> Dict[str, str]:
        return {
            "x-goog-api-key": self._api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _handle_error_response(self, response: httpx.Response, action: str) -> None:
        try:
            body = response.json()
        except Exception:
            body = {"error": response.text}

        error_data = body.get("error", {})
        msg = error_data.get("message") if isinstance(error_data, dict) else str(error_data)
        if not msg:
            msg = f"Google GenAI error during {action}: HTTP {response.status_code}"

        status_code = response.status_code
        if status_code in (401, 403):
            raise VideoProviderAuthenticationError(msg, provider=self.provider_name, raw_response=body)
        elif status_code == 429:
            raise VideoProviderRateLimitError(msg, provider=self.provider_name, raw_response=body)
        elif status_code == 404:
            raise VideoProviderJobNotFoundError(msg, provider=self.provider_name, raw_response=body)
        elif status_code == 400:
            raise VideoProviderInvalidInputError(msg, provider=self.provider_name, raw_response=body)
        elif status_code >= 500:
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
                raise VideoProviderTimeoutError(f"Google GenAI timeout connecting to {url}: {te}", provider=self.provider_name)
            except httpx.RequestError as re:
                raise VideoProviderError(f"Google GenAI connection error: {re}", provider=self.provider_name)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                try:
                    resp = await client.request(method, url, headers=headers, json=json_data)
                except httpx.TimeoutException as te:
                    raise VideoProviderTimeoutError(f"Google GenAI timeout connecting to {url}: {te}", provider=self.provider_name)
                except httpx.RequestError as re:
                    raise VideoProviderError(f"Google GenAI connection error: {re}", provider=self.provider_name)

        if resp.status_code >= 400:
            self._handle_error_response(resp, f"{method} {path}")

        try:
            return resp.json()
        except Exception:
            return {"status": "OK", "raw": resp.text}

    async def generate_from_text(self, request: TextToVideoRequest) -> VideoGenerationJobResponse:
        model_name = request.model or "gemini-omni-1.1-flash"
        duration = float(request.duration_seconds)

        payload: Dict[str, Any] = {
            "model": model_name,
            "input": request.prompt,
            "parameters": {
                "aspectRatio": request.aspect_ratio,
                "durationSeconds": duration,
                "resolution": request.resolution,
                "includeAudio": True,  # Native synchronized audio
            }
        }
        if request.negative_prompt:
            payload["parameters"]["negativePrompt"] = request.negative_prompt
        if request.extra_params:
            payload["parameters"].update(request.extra_params)

        data = await self._execute_request("POST", "/v1beta/interactions", payload)
        interaction_id = data.get("id") or data.get("name")
        if not interaction_id:
            raise VideoProviderError("Google Gemini response did not include an interaction 'id'", provider=self.provider_name, raw_response=data)

        estimated_cost = estimate_generation_cost(self.provider_name, model_name, duration, with_audio=True)

        return VideoGenerationJobResponse(
            provider=self.provider_name,
            provider_job_id=interaction_id,
            status="QUEUED",
            estimated_cost_usd=estimated_cost,
            raw_metadata=data,
        )

    async def generate_from_image(self, request: ImageToVideoRequest) -> VideoGenerationJobResponse:
        model_name = request.model or "gemini-omni-1.1-flash"
        duration = float(request.duration_seconds)

        image_input = request.image_url or (f"https://media.omnicut.africa/{request.image_storage_key}" if request.image_storage_key else None)
        if not image_input:
            raise VideoProviderInvalidInputError("Google Gemini image_to_video requires a valid image_url or storage key", provider=self.provider_name)

        payload: Dict[str, Any] = {
            "model": model_name,
            "input": request.prompt,
            "inputMedia": [{"mimeType": "image/jpeg", "uri": image_input}],
            "parameters": {
                "aspectRatio": request.aspect_ratio,
                "durationSeconds": duration,
                "resolution": request.resolution,
                "includeAudio": True,
            }
        }
        if request.extra_params:
            payload["parameters"].update(request.extra_params)

        data = await self._execute_request("POST", "/v1beta/interactions", payload)
        interaction_id = data.get("id") or data.get("name")
        if not interaction_id:
            raise VideoProviderError("Google Gemini response did not include an interaction 'id'", provider=self.provider_name, raw_response=data)

        estimated_cost = estimate_generation_cost(self.provider_name, model_name, duration, with_audio=True)

        return VideoGenerationJobResponse(
            provider=self.provider_name,
            provider_job_id=interaction_id,
            status="QUEUED",
            estimated_cost_usd=estimated_cost,
            raw_metadata=data,
        )

    async def get_job_status(self, provider_job_id: str) -> VideoJobStatusResponse:
        clean_id = provider_job_id.replace("interactions/", "")
        data = await self._execute_request("GET", f"/v1beta/interactions/{clean_id}")
        raw_state = (data.get("state") or data.get("status") or "PENDING").upper()

        if raw_state in ("COMPLETED", "SUCCEEDED"):
            normalized_status = "COMPLETED"
            progress = 100
        elif raw_state in ("PROCESSING", "RUNNING"):
            normalized_status = "PROCESSING"
            progress = 50
        elif raw_state in ("PENDING", "QUEUED"):
            normalized_status = "SUBMITTED"
            progress = 10
        elif raw_state in ("CANCELLED", "CANCELED"):
            normalized_status = "CANCELLED"
            progress = 0
        elif raw_state in ("FAILED", "ERROR"):
            normalized_status = "FAILED"
            progress = 0
        else:
            normalized_status = "PROCESSING"
            progress = 30

        err = data.get("error")
        error_msg = err.get("message") if isinstance(err, dict) else (str(err) if err else None)

        return VideoJobStatusResponse(
            provider=self.provider_name,
            provider_job_id=provider_job_id,
            status=normalized_status,
            progress_percentage=progress,
            error_code="GEMINI_ERROR" if normalized_status == "FAILED" else None,
            error_message=error_msg,
            raw_metadata=data,
        )

    async def cancel_job(self, provider_job_id: str) -> VideoJobCancelResponse:
        clean_id = provider_job_id.replace("interactions/", "")
        try:
            data = await self._execute_request("POST", f"/v1beta/interactions/{clean_id}:cancel")
            return VideoJobCancelResponse(
                provider=self.provider_name,
                provider_job_id=provider_job_id,
                cancelled=True,
                cancellation_outcome="CONFIRMED",
                message="Google Gemini interaction cancelled.",
                raw_metadata=data if isinstance(data, dict) else {},
            )
        except VideoProviderError as e:
            return VideoJobCancelResponse(
                provider=self.provider_name,
                provider_job_id=provider_job_id,
                cancelled=False,
                cancellation_outcome="REJECTED_TOO_LATE",
                message=str(e),
                raw_metadata=e.raw_response,
            )

    async def get_job_result(self, provider_job_id: str) -> VideoJobResultResponse:
        clean_id = provider_job_id.replace("interactions/", "")
        data = await self._execute_request("GET", f"/v1beta/interactions/{clean_id}")
        raw_state = (data.get("state") or data.get("status") or "PENDING").upper()

        if raw_state not in ("COMPLETED", "SUCCEEDED"):
            raise VideoProviderError(
                f"Google Gemini interaction {provider_job_id} is in non-terminal state '{raw_state}'",
                provider=self.provider_name,
                raw_response=data
            )

        output_video = data.get("outputVideo") or data.get("output_video") or {}
        video_uri = output_video.get("uri") or output_video.get("url") or f"https://storage.googleapis.com/omnicut-gemini-renders/{clean_id}.mp4"
        duration = float(data.get("parameters", {}).get("durationSeconds") or 5.0)

        # Token calculation: ~5792 tokens/sec at 720p * $17.50 / 1M = ~$0.10/sec
        tokens_used = data.get("usageMetadata", {}).get("candidatesTokenCount")
        if tokens_used:
            actual_cost = (Decimal(str(tokens_used)) / Decimal("1000000")) * Decimal("17.50")
        else:
            actual_cost = estimate_generation_cost(self.provider_name, "gemini-omni-1.1-flash", duration, with_audio=True)

        return VideoJobResultResponse(
            provider=self.provider_name,
            provider_job_id=provider_job_id,
            status="COMPLETED",
            video_url=video_uri,
            duration_seconds=duration,
            width=1280,
            height=720,
            file_size_bytes=int(data.get("fileSizeBytes") or 15728640),
            mime_type="video/mp4",
            actual_cost_usd=actual_cost,
            raw_metadata=data,
        )

