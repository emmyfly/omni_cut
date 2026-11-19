"""
Storage selection must not silently degrade to the container's throwaway disk:
real object storage that cannot be used is an error the operator can see, not a quiet fallback.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.api.v1 import assets as assets_module
from apps.api.src.services import storage_service as storage_module
from apps.api.src.services.storage_service import (
    LocalStorageService,
    S3StorageService,
    StorageUnavailableError,
    get_storage_service,
)


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def test_explicit_local_storage_is_allowed():
    with patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", True):
        assert isinstance(get_storage_service(), LocalStorageService)


def test_failed_object_storage_does_not_fall_back_to_local_disk():
    with patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", False), \
         patch.object(storage_module, "S3StorageService", side_effect=ValueError("Invalid endpoint: nope")):
        with pytest.raises(StorageUnavailableError):
            get_storage_service()


def test_storage_error_message_does_not_leak_configuration():
    with patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", False), \
         patch.object(storage_module, "S3StorageService",
                      side_effect=ValueError("bad endpoint https://secret-host.internal key=AKIA123")):
        with pytest.raises(StorageUnavailableError) as exc:
            get_storage_service()
    assert "AKIA123" not in str(exc.value) and "secret-host" not in str(exc.value)


@pytest.mark.asyncio
async def test_endpoint_answers_503_when_storage_is_unavailable():
    with patch.object(assets_module, "get_storage_service", side_effect=StorageUnavailableError("down")):
        async with _client() as c:
            res = await c.get("/api/v1/assets/library")
    assert res.status_code == 503
    assert res.json()["detail"] == "Storage is temporarily unavailable."


@pytest.mark.asyncio
async def test_s3_health_check_reports_unreachable_bucket():
    svc = S3StorageService.__new__(S3StorageService)  # skip __init__: no network in unit tests
    svc.bucket = "b"
    svc.client = MagicMock()
    svc.client.head_bucket.side_effect = Exception("EndpointConnectionError")
    assert await svc.is_healthy() is False
    svc.client.head_bucket.side_effect = None
    assert await svc.is_healthy() is True


@pytest.mark.asyncio
async def test_readiness_reports_storage_and_fails_when_it_is_down():
    healthy = MagicMock(); healthy.is_healthy = AsyncMock(return_value=True)
    broken = MagicMock(); broken.is_healthy = AsyncMock(return_value=False)
    async with _client() as c:
        with patch("apps.api.src.main.get_storage_service", return_value=healthy), \
             patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", False):
            ok = await c.get("/health/ready")
        with patch("apps.api.src.main.get_storage_service", return_value=broken), \
             patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", False):
            bad = await c.get("/health/ready")
        with patch("apps.api.src.main.get_storage_service", side_effect=StorageUnavailableError("x")), \
             patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", False):
            raised = await c.get("/health/ready")
    assert ok.status_code == 200 and ok.json()["storage"] == "connected"
    assert bad.status_code == 503
    assert raised.status_code == 503
