import os
import subprocess
import tempfile
import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.security import get_current_user
from apps.api.src.db.models.user import User


@pytest.fixture
def synthetic_video():
    """Generates a small valid MP4 test clip (1 second, 320x240, 25fps)"""
    with tempfile.TemporaryDirectory() as temp_dir:
        file_path = os.path.join(temp_dir, "clip.mp4")
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc=duration=1.5:size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
            "-c:v", "libx264", "-c:a", "aac",
            file_path
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        with open(file_path, "rb") as f:
            content = f.read()
        return {
            "filename": "clip.mp4",
            "bytes": content,
            "size": len(content),
            "duration": 1.5
        }


@pytest.mark.asyncio
async def test_open_uploaded_video_and_initialize_timeline(synthetic_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create a project
        p_res = await client.post("/api/v1/projects", json={
            "title": "Nollywood Short Drama",
            "aspect_ratio": "16:9",
            "target_width": 1920,
            "target_height": 1080
        })
        assert p_res.status_code == 201
        project_id = p_res.json()["id"]

        # 2. Upload video asset
        init_res = await client.post("/api/v1/assets/init-upload", json={
            "project_id": project_id,
            "file_name": synthetic_video["filename"],
            "file_size_bytes": synthetic_video["size"],
            "mime_type": "video/mp4"
        })
        assert init_res.status_code == 200
        asset_id = init_res.json()["asset_id"]

        files = {"file": (synthetic_video["filename"], synthetic_video["bytes"], "video/mp4")}
        up_res = await client.post(f"/api/v1/assets/upload-direct/{asset_id}", files=files)
        assert up_res.status_code == 200
        asset_data = up_res.json()
        assert asset_data["status"] == "ready"
        assert asset_data["duration_seconds"] >= 1.4

        # 3. Fetch project and active timeline
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        assert tl_res.status_code == 200
        tl_data = tl_res.json()
        assert tl_data["version"] == 1
        assert len(tl_data["tracks_data"]["tracks"]) >= 2


@pytest.mark.asyncio
async def test_trim_clip_valid_timestamps(synthetic_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create project and upload asset
        p_res = await client.post("/api/v1/projects", json={"title": "Trim Test Project"})
        project_id = p_res.json()["id"]

        init_res = await client.post("/api/v1/assets/init-upload", json={
            "project_id": project_id,
            "file_name": synthetic_video["filename"],
            "file_size_bytes": synthetic_video["size"],
            "mime_type": "video/mp4"
        })
        asset_id = init_res.json()["asset_id"]
        files = {"file": (synthetic_video["filename"], synthetic_video["bytes"], "video/mp4")}
        await client.post(f"/api/v1/assets/upload-direct/{asset_id}", files=files)

        # Add clip to timeline
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        tl_json = tl_res.json()
        tracks_data = tl_json["tracks_data"]

        clip_id = "clip_trim_target_1"
        tracks_data["tracks"][0]["clips"].append({
            "id": clip_id,
            "asset_id": asset_id,
            "timeline_in": 0.0,
            "timeline_out": 1.5,
            "source_in": 0.0,
            "source_out": 1.5,
            "speed": 1.0,
            "volume": 1.0,
            "name": "Target Clip"
        })

        save_res = await client.post(f"/api/v1/timelines/by-project/{project_id}", json={
            "tracks_data": tracks_data,
            "change_summary": "Added clip"
        })
        assert save_res.status_code == 200

        # Now Trim the clip to [0.2s - 1.0s]
        trim_res = await client.post(f"/api/v1/timelines/by-project/{project_id}/trim", json={
            "clip_id": clip_id,
            "source_in": 0.2,
            "source_out": 1.0
        })
        assert trim_res.status_code == 200
        updated_tl = trim_res.json()
        assert updated_tl["version"] == 3

        trimmed_clip = updated_tl["tracks_data"]["tracks"][0]["clips"][0]
        assert trimmed_clip["source_in"] == 0.2
        assert trimmed_clip["source_out"] == 1.0
        assert abs((trimmed_clip["timeline_out"] - trimmed_clip["timeline_in"]) - 0.8) < 0.01


@pytest.mark.asyncio
async def test_reject_invalid_timestamps(synthetic_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Invalid Trim Validation"})
        project_id = p_res.json()["id"]

        init_res = await client.post("/api/v1/assets/init-upload", json={
            "project_id": project_id,
            "file_name": synthetic_video["filename"],
            "file_size_bytes": synthetic_video["size"],
            "mime_type": "video/mp4"
        })
        asset_id = init_res.json()["asset_id"]
        files = {"file": (synthetic_video["filename"], synthetic_video["bytes"], "video/mp4")}
        await client.post(f"/api/v1/assets/upload-direct/{asset_id}", files=files)

        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        tracks_data = tl_res.json()["tracks_data"]
        clip_id = "clip_val_1"
        tracks_data["tracks"][0]["clips"].append({
            "id": clip_id,
            "asset_id": asset_id,
            "timeline_in": 0.0,
            "timeline_out": 1.5,
            "source_in": 0.0,
            "source_out": 1.5,
            "speed": 1.0,
            "volume": 1.0
        })
        await client.post(f"/api/v1/timelines/by-project/{project_id}", json={"tracks_data": tracks_data})

        # 1. Negative source_in
        res1 = await client.post(f"/api/v1/timelines/by-project/{project_id}/trim", json={
            "clip_id": clip_id,
            "source_in": -0.5,
            "source_out": 1.0
        })
        assert res1.status_code == 400
        assert "negative" in res1.json()["detail"].lower()

        # 2. source_out <= source_in
        res2 = await client.post(f"/api/v1/timelines/by-project/{project_id}/trim", json={
            "clip_id": clip_id,
            "source_in": 1.0,
            "source_out": 0.5
        })
        assert res2.status_code == 400

        # 3. source_out exceeds asset duration (duration is 1.5s)
        res3 = await client.post(f"/api/v1/timelines/by-project/{project_id}/trim", json={
            "clip_id": clip_id,
            "source_in": 0.0,
            "source_out": 10.0
        })
        assert res3.status_code == 400
        assert "exceeds" in res3.json()["detail"].lower()


@pytest.mark.asyncio
async def test_audio_muting_and_volume():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Audio Mute Project"})
        project_id = p_res.json()["id"]

        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        tracks_data = tl_res.json()["tracks_data"]
        track_id = tracks_data["tracks"][0]["id"]

        # Mute track
        mute_res = await client.post(f"/api/v1/timelines/by-project/{project_id}/mute", json={
            "track_id": track_id,
            "muted": True
        })
        assert mute_res.status_code == 200
        assert mute_res.json()["tracks_data"]["tracks"][0]["muted"] is True

        # Unmute track
        unmute_res = await client.post(f"/api/v1/timelines/by-project/{project_id}/mute", json={
            "track_id": track_id,
            "muted": False
        })
        assert unmute_res.status_code == 200
        assert unmute_res.json()["tracks_data"]["tracks"][0]["muted"] is False


@pytest.mark.asyncio
async def test_canvas_aspect_ratio_resize():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={
            "title": "Canvas Preset Project",
            "aspect_ratio": "16:9"
        })
        project_id = p_res.json()["id"]

        # Resize to 9:16 Vertical
        c_res = await client.post(f"/api/v1/timelines/by-project/{project_id}/canvas", json={
            "aspect_ratio": "9:16"
        })
        assert c_res.status_code == 200
        tl_data = c_res.json()["tracks_data"]
        assert tl_data["canvas"]["aspect_ratio"] == "9:16"
        assert tl_data["canvas"]["width"] == 1080
        assert tl_data["canvas"]["height"] == 1920

        # Verify project record is updated
        get_p = await client.get(f"/api/v1/projects/{project_id}")
        assert get_p.json()["aspect_ratio"] == "9:16"

        # Reject unsupported aspect ratio
        bad_res = await client.post(f"/api/v1/timelines/by-project/{project_id}/canvas", json={
            "aspect_ratio": "21:9"
        })
        assert bad_res.status_code == 400


@pytest.mark.asyncio
async def test_save_and_restore_project_persistence(synthetic_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create project & upload
        p_res = await client.post("/api/v1/projects", json={"title": "Persistence Test Project"})
        project_id = p_res.json()["id"]

        init_res = await client.post("/api/v1/assets/init-upload", json={
            "project_id": project_id,
            "file_name": synthetic_video["filename"],
            "file_size_bytes": synthetic_video["size"],
            "mime_type": "video/mp4"
        })
        asset_id = init_res.json()["asset_id"]
        files = {"file": (synthetic_video["filename"], synthetic_video["bytes"], "video/mp4")}
        await client.post(f"/api/v1/assets/upload-direct/{asset_id}", files=files)

        # 2. Add multiple clips and set specific trim points
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        tracks_data = tl_res.json()["tracks_data"]
        tracks_data["tracks"][0]["clips"] = [
            {
                "id": "persisted_clip_1",
                "asset_id": asset_id,
                "timeline_in": 0.0,
                "timeline_out": 0.7,
                "source_in": 0.1,
                "source_out": 0.8,
                "speed": 1.0,
                "volume": 0.5,
                "name": "Persisted Scene 1"
            },
            {
                "id": "persisted_clip_2",
                "asset_id": asset_id,
                "timeline_in": 0.7,
                "timeline_out": 1.3,
                "source_in": 0.4,
                "source_out": 1.0,
                "speed": 1.0,
                "volume": 0.0,
                "name": "Persisted Scene 2"
            }
        ]

        # 3. Save to backend database
        save_res = await client.post(f"/api/v1/timelines/by-project/{project_id}", json={
            "tracks_data": tracks_data,
            "change_summary": "Persisted edit session"
        })
        assert save_res.status_code == 200

        # 4. Simulate browser refresh by fetching freshly from database
        restored_tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        assert restored_tl_res.status_code == 200
        restored_tl = restored_tl_res.json()

        clips = restored_tl["tracks_data"]["tracks"][0]["clips"]
        assert len(clips) == 2
        assert clips[0]["id"] == "persisted_clip_1"
        assert clips[0]["source_in"] == 0.1
        assert clips[0]["source_out"] == 0.8
        assert clips[0]["volume"] == 0.5
        assert clips[1]["id"] == "persisted_clip_2"
        assert clips[1]["volume"] == 0.0


@pytest.mark.asyncio
async def test_non_destructive_media_preservation(synthetic_video):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Non-destructive Test"})
        project_id = p_res.json()["id"]

        init_res = await client.post("/api/v1/assets/init-upload", json={
            "project_id": project_id,
            "file_name": synthetic_video["filename"],
            "file_size_bytes": synthetic_video["size"],
            "mime_type": "video/mp4"
        })
        asset_id = init_res.json()["asset_id"]
        files = {"file": (synthetic_video["filename"], synthetic_video["bytes"], "video/mp4")}
        await client.post(f"/api/v1/assets/upload-direct/{asset_id}", files=files)

        # Retrieve raw preview stream before trim
        prev1 = await client.get(f"/api/v1/assets/{asset_id}/preview")
        assert prev1.status_code in [200, 206]
        raw_len_before = len(prev1.content)

        # Perform multiple trims on timeline
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        tracks_data = tl_res.json()["tracks_data"]
        tracks_data["tracks"][0]["clips"].append({
            "id": "clip_nd_1",
            "asset_id": asset_id,
            "timeline_in": 0.0,
            "timeline_out": 0.5,
            "source_in": 0.2,
            "source_out": 0.7,
            "speed": 1.0,
            "volume": 1.0
        })
        await client.post(f"/api/v1/timelines/by-project/{project_id}", json={"tracks_data": tracks_data})
        await client.post(f"/api/v1/timelines/by-project/{project_id}/trim", json={
            "clip_id": "clip_nd_1",
            "source_in": 0.1,
            "source_out": 0.4
        })

        # Verify raw media file in storage remains identical byte-for-byte
        prev2 = await client.get(f"/api/v1/assets/{asset_id}/preview")
        assert prev2.status_code in [200, 206]
        assert len(prev2.content) == raw_len_before
        assert prev2.content == prev1.content


@pytest.mark.asyncio
async def test_unauthorized_project_access():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create project under default user
        p_res = await client.post("/api/v1/projects", json={"title": "Private Project"})
        project_id = p_res.json()["id"]

        # Override user to another user
        unauthorized_user = User(
            id="user_unauthorized_456",
            email="intruder@test.com",
            hashed_password="hash",
            tier="free"
        )
        app.dependency_overrides[get_current_user] = lambda: unauthorized_user

        try:
            # Try to fetch another user's timeline
            get_tl = await client.get(f"/api/v1/timelines/by-project/{project_id}")
            assert get_tl.status_code == 404

            # Try to trim another user's timeline
            trim_tl = await client.post(f"/api/v1/timelines/by-project/{project_id}/trim", json={
                "clip_id": "any_clip",
                "source_in": 0.0,
                "source_out": 1.0
            })
            assert trim_tl.status_code == 404
        finally:
            # Restore default user override
            del app.dependency_overrides[get_current_user]

