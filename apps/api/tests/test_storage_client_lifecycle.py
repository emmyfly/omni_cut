"""
The S3 client is created once and never touches the network while a request is being served.
(Before: every call site built a new client and did a blocking head_bucket round trip.)
"""
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from apps.api.src.core.config import settings
from apps.api.src.services import storage_service as storage_module
from apps.api.src.services.storage_service import (
    S3StorageService,
    get_storage_service,
    reset_storage_cache,
)


@pytest.fixture(autouse=True)
def _fresh_cache():
    reset_storage_cache()
    yield
    reset_storage_cache()


def _client_error(code: str, status: int) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "x"}, "ResponseMetadata": {"HTTPStatusCode": status}}, "HeadBucket")


def test_constructing_the_service_makes_no_network_call():
    fake_client = MagicMock()
    with patch.object(storage_module.boto3, "client", return_value=fake_client):
        S3StorageService()
    fake_client.head_bucket.assert_not_called()
    fake_client.create_bucket.assert_not_called()


def test_the_s3_service_is_created_once_and_reused():
    with patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", False), \
         patch.object(storage_module, "S3StorageService") as ctor:
        first = get_storage_service()
        second = get_storage_service()
        third = get_storage_service()
    assert first is second is third
    assert ctor.call_count == 1


def test_a_failed_initialisation_is_not_cached():
    with patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", False), \
         patch.object(storage_module, "S3StorageService", side_effect=[ValueError("boom"), MagicMock()]) as ctor:
        with pytest.raises(storage_module.StorageUnavailableError):
            get_storage_service()
        assert get_storage_service() is not None  # the next call retries and succeeds
    assert ctor.call_count == 2


def test_changed_storage_settings_get_a_new_client():
    with patch.object(settings, "USE_LOCAL_STORAGE_FALLBACK", False), \
         patch.object(storage_module, "S3StorageService", side_effect=lambda: MagicMock()) as ctor:
        with patch.object(settings, "S3_BUCKET_NAME", "bucket-a"):
            a = get_storage_service()
        with patch.object(settings, "S3_BUCKET_NAME", "bucket-b"):
            b = get_storage_service()
    assert a is not b
    assert ctor.call_count == 2


@pytest.mark.asyncio
async def test_missing_bucket_is_created_at_startup():
    svc = S3StorageService.__new__(S3StorageService)
    svc.bucket, svc.client = "media", MagicMock()
    svc.client.head_bucket.side_effect = _client_error("404", 404)
    await svc.ensure_ready()
    svc.client.create_bucket.assert_called_once_with(Bucket="media")


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    _client_error("403", 403),             # no permission to see it: it probably exists
    _client_error("500", 500),             # provider error
    ConnectionError("network unreachable"),
])
async def test_bucket_is_not_created_when_the_check_fails_for_another_reason(error):
    svc = S3StorageService.__new__(S3StorageService)
    svc.bucket, svc.client = "media", MagicMock()
    svc.client.head_bucket.side_effect = error
    await svc.ensure_ready()  # must not raise
    svc.client.create_bucket.assert_not_called()


@pytest.mark.asyncio
async def test_existing_bucket_is_left_alone():
    svc = S3StorageService.__new__(S3StorageService)
    svc.bucket, svc.client = "media", MagicMock()
    await svc.ensure_ready()
    svc.client.create_bucket.assert_not_called()
