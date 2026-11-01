import os
import tempfile
import subprocess
import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from apps.api.src.main import app
from apps.api.src.db.base import Base
from apps.api.src.db.session import get_db
from apps.api.src.core.config import settings

import pytest_asyncio

# Force local storage fallback for testing
settings.USE_LOCAL_STORAGE_FALLBACK = True


@pytest.mark.asyncio
async def test_health_check():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"


@pytest.mark.asyncio
async def test_project_and_timeline_lifecycle():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create a project
        create_res = await client.post(
            "/api/v1/projects",
            json={
                "title": "Lagos Tech Showcase",
                "description": "Short social highlight video",
                "aspect_ratio": "9:16",
                "target_width": 1080,
                "target_height": 1920,
                "target_fps": 30.0
            }
        )
        assert create_res.status_code == 201
        project = create_res.json()
        assert project["title"] == "Lagos Tech Showcase"
        assert project["aspect_ratio"] == "9:16"
        assert project["active_timeline_id"] is not None
        project_id = project["id"]

        # 2. Fetch project details
        get_res = await client.get(f"/api/v1/projects/{project_id}")
        assert get_res.status_code == 200
        assert get_res.json()["id"] == project_id

        # 3. Retrieve default initialized timeline
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        assert tl_res.status_code == 200
        timeline = tl_res.json()
        assert timeline["version"] == 1
        assert "tracks" in timeline["tracks_data"]
        assert len(timeline["tracks_data"]["tracks"]) == 3  # Video, Audio, Captions

        # 4. Initialize asset upload
        init_upload_res = await client.post(
            "/api/v1/assets/init-upload",
            json={
                "project_id": project_id,
                "file_name": "interview_clip.mp4",
                "file_size_bytes": 1024 * 1024,
                "mime_type": "video/mp4"
            }
        )
        assert init_upload_res.status_code == 200
        upload_data = init_upload_res.json()
        asset_id = upload_data["asset_id"]
        storage_key = upload_data["storage_key"]

        # 5. Generate a synthetic test video and upload directly via upload-direct
        with tempfile.TemporaryDirectory() as temp_dir:
            sample_file = os.path.join(temp_dir, "test.mp4")
            subprocess.run([
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "testsrc=duration=1:size=320x240:rate=25",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                "-c:v", "libx264", "-c:a", "aac",
                sample_file
            ], check=True, capture_output=True)

            with open(sample_file, "rb") as f:
                direct_upload_res = await client.post(
                    f"/api/v1/assets/upload-direct?key={storage_key}",
                    files={"file": ("test.mp4", f, "video/mp4")}
                )
                assert direct_upload_res.status_code == 200

        # 6. Complete upload and trigger ingestion pipeline (in-memory test session)
        complete_res = await client.post(f"/api/v1/assets/{asset_id}/complete-upload")
        assert complete_res.status_code == 200
        asset_info = complete_res.json()
        assert asset_info["status"] in ["ready", "processing"]

        # 7. Update timeline with clip from the uploaded asset
        tracks_data = timeline["tracks_data"]
        tracks_data["tracks"][0]["clips"].append({
            "id": "clip_test_1",
            "asset_id": asset_id,
            "timeline_in": 0.0,
            "timeline_out": 1.0,
            "source_in": 0.0,
            "source_out": 1.0,
            "speed": 1.0,
            "volume": 1.0,
            "name": "Interview Clip"
        })

        update_tl_res = await client.post(
            f"/api/v1/timelines/by-project/{project_id}",
            json={
                "tracks_data": tracks_data,
                "change_summary": "Added interview clip to video track"
            }
        )
        assert update_tl_res.status_code == 200
        updated_tl = update_tl_res.json()
        assert updated_tl["version"] == 2
        assert updated_tl["duration_seconds"] == 1.0
