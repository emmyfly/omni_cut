"""Direct uploads must stream to disk, enforce the size cap and never buffer a whole file in memory."""
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.api.v1 import assets as assets_module
from apps.api.src.services.storage_service import BaseStorageService

MP4_HEADER = b"\x00\x00\x00\x18ftypmp42"


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _init(client, name="clip.mp4", size=100):
    res = await client.post(
        "/api/v1/assets/init-upload",
        json={"file_name": name, "file_size_bytes": size, "mime_type": "video/mp4", "project_id": ""},
    )
    assert res.status_code == 200, res.text
    return res.json()["asset_id"]


class FakeObjectStorage(BaseStorageService):
    """Non-local storage: forces the S3-style branch without needing a bucket."""

    def __init__(self):
        self.saved = []  # (key, existed_on_disk, size)
        self.bytes_calls = 0

    async def save_file_bytes(self, key, data, content_type=None):
        self.bytes_calls += 1
        return key

    async def save_local_file(self, key, local_file_path, content_type=None):
        self.saved.append((key, os.path.exists(local_file_path), os.path.getsize(local_file_path)))
        return key

    async def generate_upload_url(self, *a, **k): return {"upload_url": "x", "method": "POST"}
    async def get_download_url(self, key, expires_in=3600): return f"https://cdn.test/{key}"
    async def download_to_file(self, *a, **k): raise NotImplementedError
    async def file_exists(self, key): return True
    async def delete_file(self, key): return True


@pytest.mark.asyncio
async def test_object_storage_upload_is_staged_on_disk_not_buffered():
    payload = MP4_HEADER + b"\x00" * 5000
    async with _client() as client:
        asset_id = await _init(client)
        fake = FakeObjectStorage()
        with patch.object(assets_module, "get_storage_service", return_value=fake), \
             patch.object(assets_module, "dispatch_ingestion", new_callable=AsyncMock):
            res = await client.post(
                f"/api/v1/assets/upload-direct/{asset_id}", files={"file": ("clip.mp4", payload, "video/mp4")}
            )
        assert res.status_code == 200, res.text

    assert fake.bytes_calls == 0  # whole-file in-memory path is gone
    assert len(fake.saved) == 1
    _, existed, size = fake.saved[0]
    assert existed and size == len(payload)
    assert not os.path.exists(os.path.join(assets_module.CHUNK_TEMP_DIR, f"direct_{asset_id}"))  # staging cleaned


@pytest.mark.asyncio
async def test_invalid_header_is_not_sent_to_object_storage():
    async with _client() as client:
        asset_id = await _init(client)
        fake = FakeObjectStorage()
        with patch.object(assets_module, "get_storage_service", return_value=fake):
            res = await client.post(
                f"/api/v1/assets/upload-direct/{asset_id}",
                files={"file": ("clip.mp4", b"plain text, not media", "video/mp4")},
            )
        assert res.status_code == 200
        assert res.json()["status"] == "failed"
    assert fake.saved == []


@pytest.mark.asyncio
@pytest.mark.parametrize("use_object_storage", [False, True])
async def test_upload_over_limit_is_rejected_and_cleaned_up(use_object_storage):
    payload = MP4_HEADER + b"\x00" * 4096
    async with _client() as client:
        asset_id = await _init(client)
        fake = FakeObjectStorage()
        patches = [patch.object(settings, "MAX_UPLOAD_SIZE_BYTES", 1024)]
        if use_object_storage:
            patches.append(patch.object(assets_module, "get_storage_service", return_value=fake))
        for p in patches:
            p.start()
        try:
            res = await client.post(
                f"/api/v1/assets/upload-direct/{asset_id}", files={"file": ("clip.mp4", payload, "video/mp4")}
            )
        finally:
            for p in patches:
                p.stop()
        assert res.status_code == 413, res.text

    assert fake.saved == []
    assert not os.path.exists(os.path.join(assets_module.CHUNK_TEMP_DIR, f"direct_{asset_id}"))


@pytest.mark.asyncio
async def test_oversized_resumable_chunk_is_rejected():
    async with _client() as client:
        asset_id = await _init(client)
        with patch.object(assets_module, "MAX_CHUNK_REQUEST_BYTES", 1024):
            res = await client.post(
                f"/api/v1/assets/upload-chunk/{asset_id}",
                data={"chunk_index": "0", "total_chunks": "2"},
                files={"file": ("c.bin", MP4_HEADER + b"\x00" * 4096, "application/octet-stream")},
            )
        assert res.status_code == 413, res.text
