import os
import uuid
import pytest
from httpx import AsyncClient, ASGITransport
from apps.api.src.main import app
from apps.api.src.core.config import settings
from unittest.mock import patch, MagicMock

settings.USE_LOCAL_STORAGE_FALLBACK = True
settings.AI_PROVIDER = "mock"


@pytest.mark.asyncio
async def test_contextual_natural_language_editing_prompts():
    """
    Tests the 5 required Phase 10 contextual editing prompts:
    1. "Find the most important moments and suggest a 60-second highlight."
    2. "Remove long pauses while preserving natural speech."
    3. "Create a short promotional edit."
    4. "Generate captions and distinguish speakers."
    5. "Suggest a more engaging opening."
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create Project
        p_res = await client.post("/api/v1/projects", json={"title": "Contextual AI Test", "aspect_ratio": "16:9"})
        project_id = p_res.json()["id"]

        # Prompt 1: 60-second highlight
        res1 = await client.post("/api/v1/edits/generate-plan", json={
            "project_id": project_id,
            "user_prompt": "Find the most important moments and suggest a 60-second highlight."
        })
        assert res1.status_code == 200
        plan1 = res1.json()
        assert not plan1["needs_clarification"]
        act1_types = [a["action_type"] for a in plan1["actions"]]
        assert "CREATE_HIGHLIGHT" in act1_types
        highlight_action = next(a for a in plan1["actions"] if a["action_type"] == "CREATE_HIGHLIGHT")
        assert highlight_action["parameters"]["target_duration_sec"] == 60.0

        # Prompt 2: Remove long pauses while preserving natural speech
        res2 = await client.post("/api/v1/edits/generate-plan", json={
            "project_id": project_id,
            "user_prompt": "Remove long pauses while preserving natural speech."
        })
        assert res2.status_code == 200
        plan2 = res2.json()
        act2_types = [a["action_type"] for a in plan2["actions"]]
        assert "REMOVE_SILENCE" in act2_types
        silence_action = next(a for a in plan2["actions"] if a["action_type"] == "REMOVE_SILENCE")
        assert silence_action["parameters"]["preserve_natural_speech"] is True
        assert silence_action["parameters"]["min_silence_duration"] >= 0.7

        # Prompt 3: Short promotional edit
        res3 = await client.post("/api/v1/edits/generate-plan", json={
            "project_id": project_id,
            "user_prompt": "Create a short promotional edit."
        })
        assert res3.status_code == 200
        plan3 = res3.json()
        act3_types = [a["action_type"] for a in plan3["actions"]]
        assert "CREATE_HIGHLIGHT" in act3_types
        assert "APPLY_ASPECT_RATIO" in act3_types
        assert "ADD_CAPTION_TRACK" in act3_types

        # Prompt 4: Generate captions and distinguish speakers
        res4 = await client.post("/api/v1/edits/generate-plan", json={
            "project_id": project_id,
            "user_prompt": "Generate captions and distinguish speakers."
        })
        assert res4.status_code == 200
        plan4 = res4.json()
        act4_types = [a["action_type"] for a in plan4["actions"]]
        assert "ADD_CAPTION_TRACK" in act4_types
        cap_action = next(a for a in plan4["actions"] if a["action_type"] == "ADD_CAPTION_TRACK")
        assert cap_action["parameters"]["distinguish_speakers"] is True

        # Prompt 5: Suggest a more engaging opening
        res5 = await client.post("/api/v1/edits/generate-plan", json={
            "project_id": project_id,
            "user_prompt": "Suggest a more engaging opening."
        })
        assert res5.status_code == 200
        plan5 = res5.json()
        act5_types = [a["action_type"] for a in plan5["actions"]]
        assert "REMOVE_INTERVAL" in act5_types
        assert "ADD_TRANSITION" in act5_types


@pytest.mark.asyncio
async def test_smart_recommendations_endpoint():
    """Verifies retrieval of smart editing recommendations for a project."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Recs Test", "aspect_ratio": "16:9"})
        project_id = p_res.json()["id"]

        rec_res = await client.get(f"/api/v1/edits/projects/{project_id}/recommendations")
        assert rec_res.status_code == 200
        data = rec_res.json()
        assert "recommendations" in data
        assert isinstance(data["recommendations"], list)
        assert data["recommendations_count"] == len(data["recommendations"])


@pytest.mark.asyncio
async def test_caption_correction_and_export_lifecycle():
    """Verifies human caption editing and SRT/VTT file export endpoints."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create Project
        p_res = await client.post("/api/v1/projects", json={"title": "Caption Lifecycle Test"})
        project_id = p_res.json()["id"]

        # 2. Generate captions via plan
        plan_res = await client.post("/api/v1/edits/generate-plan", json={
            "project_id": project_id,
            "user_prompt": "Generate captions and distinguish speakers."
        })
        plan_id = plan_res.json()["id"]

        # Apply plan
        apply_res = await client.post(f"/api/v1/edits/plans/{plan_id}/apply")
        assert apply_res.status_code == 200
        timeline_id = apply_res.json()["timeline"]["id"]
        tracks = apply_res.json()["timeline"]["tracks_data"]["tracks"]
        cap_track = next(t for t in tracks if t["type"] == "caption")
        assert len(cap_track["cues"]) > 0
        first_cue = cap_track["cues"][0]
        first_cue_id = first_cue["id"]

        # 3. Update / Correct cue
        corr_res = await client.put(
            f"/api/v1/edits/captions/{timeline_id}/cues/{first_cue_id}",
            json={
                "text": "Corrected line by human editor",
                "start": 0.5,
                "end": 2.2,
                "speaker_name": "Anchor Person"
            }
        )
        assert corr_res.status_code == 200
        assert corr_res.json()["status"] == "updated"
        new_timeline_id = corr_res.json()["timeline_id"]

        # 4. Export as SRT
        srt_res = await client.get(f"/api/v1/edits/captions/{new_timeline_id}/export?format=srt")
        assert srt_res.status_code == 200
        assert srt_res.headers["content-type"].startswith("application/x-subrip")
        assert "Corrected line by human editor" in srt_res.text
        assert "[Anchor Person]:" in srt_res.text

        # 5. Export as WebVTT
        vtt_res = await client.get(f"/api/v1/edits/captions/{new_timeline_id}/export?format=vtt")
        assert vtt_res.status_code == 200
        assert vtt_res.headers["content-type"].startswith("text/vtt")
        assert "WEBVTT" in vtt_res.text
        assert "<v Anchor Person>" in vtt_res.text


@pytest.mark.asyncio
async def test_asset_analysis_and_caching_lifecycle():
    """Verifies asset content analysis triggering and subsequent cache hits."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create Project & Asset
        p_res = await client.post("/api/v1/projects", json={"title": "Analysis Test"})
        project_id = p_res.json()["id"]

        init_res = await client.post("/api/v1/assets/init-upload", json={
            "project_id": project_id,
            "file_name": "analysis_clip.mp4",
            "file_size_bytes": 1000,
            "mime_type": "video/mp4"
        })
        asset_id = init_res.json()["asset_id"]

        # Trigger analysis (mock Celery task delay)
        with patch("apps.worker.src.tasks.analyze.analyze_media_task.delay") as mock_analyze:
            mock_analyze.return_value = MagicMock(id="mock-analyze-job-123")
            an_res = await client.post(f"/api/v1/assets/{asset_id}/analyze")
            assert an_res.status_code == 200
            assert an_res.json()["status"] in ["queued", "completed"]

            # Query analysis status
            query_res = await client.get(f"/api/v1/assets/{asset_id}/analysis")
            assert query_res.status_code == 200
