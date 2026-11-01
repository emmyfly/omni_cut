import os
import tempfile
import subprocess
import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.services.storage_service import get_storage_service

# Force local storage
settings.USE_LOCAL_STORAGE_FALLBACK = True


@pytest.fixture
def sample_test_video():
    """Generates a valid 1.0s H.264 test video in MP4 container."""
    with tempfile.TemporaryDirectory() as temp_dir:
        video_path = os.path.join(temp_dir, "sample_clip.mp4")
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1:size=640x360:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=1000:duration=1",
            "-c:v", "libx264", "-c:a", "aac",
            video_path
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        with open(video_path, "rb") as f:
            content = f.read()
        yield {"filename": "sample_clip.mp4", "bytes": content, "size": len(content)}


@pytest.mark.asyncio
async def test_init_upload_validation(sample_test_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Successful initialization
        p_res = await client.post("/api/v1/projects", json={"title": "Upload Test Proj"})
        project_id = p_res.json()["id"]

        init_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": project_id,
                "file_name": sample_test_video["filename"],
                "file_size_bytes": sample_test_video["size"],
                "mime_type": "video/mp4"
            }
        )
        assert init_res.status_code == 200
        data = init_res.json()
        assert "asset_id" in data
        assert "storage_key" in data

        # 2. Invalid file extension rejection
        bad_ext_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": project_id,
                "file_name": "malicious_script.exe",
                "file_size_bytes": 1024,
                "mime_type": "application/x-msdownload"
            }
        )
        assert bad_ext_res.status_code == 400
        assert "Unsupported file extension" in bad_ext_res.json()["detail"]

        # 3. Oversized file rejection
        oversized_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": project_id,
                "file_name": "giant_movie.mp4",
                "file_size_bytes": settings.MAX_UPLOAD_SIZE_BYTES + 10000,
                "mime_type": "video/mp4"
            }
        )
        assert oversized_res.status_code == 413
        assert "exceeds maximum upload size" in oversized_res.json()["detail"]

        # 4. Unauthorized project access
        fake_proj_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": "non_existent_project_id",
                "file_name": "video.mp4",
                "file_size_bytes": 1024,
                "mime_type": "video/mp4"
            }
        )
        assert fake_proj_res.status_code == 404


@pytest.mark.asyncio
async def test_direct_stream_upload_and_ingestion(sample_test_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create project
        p_res = await client.post("/api/v1/projects", json={"title": "Ingestion Test"})
        project_id = p_res.json()["id"]

        # Init upload
        init_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": project_id,
                "file_name": "interview_clip.mp4",
                "file_size_bytes": sample_test_video["size"],
                "mime_type": "video/mp4"
            }
        )
        assert init_res.status_code == 200
        asset_id = init_res.json()["asset_id"]

        # Upload direct stream
        files = {"file": ("interview_clip.mp4", sample_test_video["bytes"], "video/mp4")}
        up_res = await client.post(f"/api/v1/assets/upload-direct/{asset_id}", files=files)
        assert up_res.status_code == 200
        asset_data = up_res.json()

        # Verify metadata extracted
        assert asset_data["status"] == "ready"
        assert asset_data["duration_seconds"] >= 0.9
        assert asset_data["width"] == 640
        assert asset_data["height"] == 360
        assert asset_data["fps"] == 25.0
        assert asset_data["proxy_url"] is not None
        assert asset_data["thumbnail_url"] is not None
        assert asset_data["waveform_data"] is not None


@pytest.mark.asyncio
async def test_resumable_chunked_upload(sample_test_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Chunked Upload Test"})
        project_id = p_res.json()["id"]

        init_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": project_id,
                "file_name": "large_recording.mp4",
                "file_size_bytes": sample_test_video["size"],
                "mime_type": "video/mp4"
            }
        )
        asset_id = init_res.json()["asset_id"]

        # Split sample video into 3 chunks
        content = sample_test_video["bytes"]
        chunk_size = len(content) // 3 + 1
        chunks = [content[i:i + chunk_size] for i in range(0, len(content), chunk_size)]
        total_chunks = len(chunks)

        for idx, chunk_bytes in enumerate(chunks):
            files = {"file": ("chunk.part", chunk_bytes, "application/octet-stream")}
            data = {"chunk_index": idx, "total_chunks": total_chunks}
            c_res = await client.post(f"/api/v1/assets/upload-chunk/{asset_id}", data=data, files=files)
            assert c_res.status_code == 200
            c_data = c_res.json()
            assert c_data["chunk_index"] == idx
            if idx == total_chunks - 1:
                assert c_data["is_complete"] is True
            else:
                assert c_data["is_complete"] is False

        # Verify asset processed and ready in library
        asset_res = await client.get(f"/api/v1/assets/{asset_id}")
        assert asset_res.status_code == 200
        assert asset_res.json()["status"] == "ready"


@pytest.mark.asyncio
async def test_media_library_and_deletion(sample_test_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Library Test"})
        project_id = p_res.json()["id"]

        # Upload asset
        init_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": project_id,
                "file_name": "to_be_deleted.mp4",
                "file_size_bytes": sample_test_video["size"],
                "mime_type": "video/mp4"
            }
        )
        asset_id = init_res.json()["asset_id"]
        files = {"file": ("to_be_deleted.mp4", sample_test_video["bytes"], "video/mp4")}
        await client.post(f"/api/v1/assets/upload-direct/{asset_id}", files=files)

        # 1. Retrieve user's media library
        lib_res = await client.get("/api/v1/assets/library")
        assert lib_res.status_code == 200
        lib = lib_res.json()
        assert any(a["id"] == asset_id for a in lib)

        # 2. Test authenticated preview stream (HTTP 200 / 206)
        preview_res = await client.get(f"/api/v1/assets/{asset_id}/preview", headers={"Range": "bytes=0-100"})
        assert preview_res.status_code in [200, 206, 307]

        # 3. Delete media asset
        del_res = await client.delete(f"/api/v1/assets/{asset_id}")
        assert del_res.status_code == 200
        assert del_res.json()["status"] == "deleted"

        # 4. Verify 404 after deletion
        get_res = await client.get(f"/api/v1/assets/{asset_id}")
        assert get_res.status_code == 404


@pytest.mark.asyncio
async def test_corrupted_file_graceful_failure():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Corrupted Test"})
        project_id = p_res.json()["id"]

        init_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": project_id,
                "file_name": "broken_video.mp4",
                "file_size_bytes": 100,
                "mime_type": "video/mp4"
            }
        )
        asset_id = init_res.json()["asset_id"]

        # Upload garbage text bytes disguised as MP4
        fake_bytes = b"This is plain text and definitely not a valid H.264 or MP4 media stream."
        files = {"file": ("broken_video.mp4", fake_bytes, "video/mp4")}
        up_res = await client.post(f"/api/v1/assets/upload-direct/{asset_id}", files=files)
        assert up_res.status_code == 200
        data = up_res.json()

        # Pipeline should fail gracefully, not crash
        assert data["status"] == "failed"
        assert data["error_message"] is not None

