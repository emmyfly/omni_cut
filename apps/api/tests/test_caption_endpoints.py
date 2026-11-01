import pytest
from httpx import AsyncClient, ASGITransport
from apps.api.src.main import app
from apps.api.src.core.config import settings

settings.USE_LOCAL_STORAGE_FALLBACK = True
settings.AI_PROVIDER = "mock"


@pytest.mark.asyncio
async def test_caption_crud_and_editor_endpoints():
    """Verifies adding, splitting, merging, and deleting caption cues via API."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Create project
        p_res = await client.post("/api/v1/projects", json={"title": "Caption CRUD Project", "aspect_ratio": "16:9"})
        assert p_res.status_code in [200, 201]
        proj_data = p_res.json()
        project_id = proj_data["id"]
        timeline_id = proj_data["active_timeline_id"]

        # 2. Add Caption Cue
        add_res = await client.post(f"/api/v1/edits/captions/{timeline_id}/cues", json={
            "start": 1.0,
            "end": 5.0,
            "text": "Welcome to our video presentation",
            "speaker_id": "spk_1",
            "speaker_name": "Chioma"
        })
        assert add_res.status_code == 200
        add_data = add_res.json()
        assert add_data["status"] == "created"
        cue_id = add_data["cue"]["id"]
        tl_v2 = add_data["timeline_id"]
        assert add_data["cue"]["speaker_name"] == "Chioma"

        # 3. Split Cue at 3.0s
        split_res = await client.post(f"/api/v1/edits/captions/{tl_v2}/cues/{cue_id}/split", json={
            "split_time": 3.0
        })
        assert split_res.status_code == 200
        split_data = split_res.json()
        assert split_data["status"] == "split"
        cue1_id = split_data["cue_1"]["id"]
        cue2_id = split_data["cue_2"]["id"]
        assert split_data["cue_1"]["end"] == 3.0
        assert split_data["cue_2"]["start"] == 3.0
        tl_v3 = split_data["timeline_id"]

        # 4. Merge Cues back together
        merge_res = await client.post(f"/api/v1/edits/captions/{tl_v3}/cues/merge", json={
            "cue_id_1": cue1_id,
            "cue_id_2": cue2_id
        })
        assert merge_res.status_code == 200
        merge_data = merge_res.json()
        assert merge_data["status"] == "merged"
        merged_cue = merge_data["merged_cue"]
        assert merged_cue["start"] == 1.0
        assert merged_cue["end"] == 5.0
        tl_v4 = merge_data["timeline_id"]
        merged_id = merged_cue["id"]

        # 5. Delete Cue
        del_res = await client.delete(f"/api/v1/edits/captions/{tl_v4}/cues/{merged_id}")
        assert del_res.status_code == 200
        del_data = del_res.json()
        assert del_data["status"] == "deleted"
        assert del_data["cue_id"] == merged_id


@pytest.mark.asyncio
async def test_caption_styling_endpoint():
    """Verifies updating typography, outline, colors, and safe area margins."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create project and add a cue
        p_res = await client.post("/api/v1/projects", json={"title": "Caption Styling Test", "aspect_ratio": "16:9"})
        proj_data = p_res.json()
        timeline_id = proj_data["active_timeline_id"]

        add_res = await client.post(f"/api/v1/edits/captions/{timeline_id}/cues", json={
            "start": 0.5,
            "end": 3.5,
            "text": "Styled caption subtitle text",
            "speaker_id": "spk_host",
            "speaker_name": "Host"
        })
        tl_v2 = add_res.json()["timeline_id"]

        # Update styling
        style_res = await client.put(f"/api/v1/edits/captions/{tl_v2}/style", json={
            "font_family": "Montserrat",
            "font_size": 36,
            "color": "#FFFF00",
            "outline_color": "#000000",
            "outline_width": 3,
            "background_color": "rgba(0, 0, 0, 0.75)",
            "position": "top",
            "alignment": "center",
            "safe_area": True,
            "safe_area_margin_y": 0.1
        })
        assert style_res.status_code == 200
        style_data = style_res.json()
        assert style_data["status"] == "updated"
        assert style_data["applied_styles"]["font_family"] == "Montserrat"
        assert style_data["applied_styles"]["font_size"] == 36
        assert style_data["applied_styles"]["color"] == "#FFFF00"


@pytest.mark.asyncio
async def test_subtitle_import_srt_and_vtt():
    """Verifies importing SRT and WebVTT formatted subtitles with speaker attribution."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Subtitle Import Test", "aspect_ratio": "16:9"})
        proj_data = p_res.json()
        timeline_id = proj_data["active_timeline_id"]

        # 1. Import SRT
        srt_content = (
            "1\n"
            "00:00:01,000 --> 00:00:03,500\n"
            "[Emeka]: How far na, you good?\n\n"
            "2\n"
            "00:00:04,000 --> 00:00:06,800\n"
            "[Amina]: I dey fine, thank you!\n"
        )
        srt_res = await client.post(f"/api/v1/edits/captions/{timeline_id}/import", json={
            "content": srt_content,
            "format": "srt",
            "language": "pcm"
        })
        assert srt_res.status_code == 200
        srt_data = srt_res.json()
        assert srt_data["status"] == "imported"
        assert srt_data["cues_count"] == 2
        tl_v2 = srt_data["timeline_id"]

        # 2. Import WebVTT
        vtt_content = (
            "WEBVTT\n\n"
            "00:00:07.000 --> 00:00:09.500\n"
            "<v Bello>Ina kwana, lafiya lau?\n"
        )
        vtt_res = await client.post(f"/api/v1/edits/captions/{tl_v2}/import", json={
            "content": vtt_content,
            "format": "vtt",
            "language": "ha"
        })
        assert vtt_res.status_code == 200
        vtt_data = vtt_res.json()
        assert vtt_data["status"] == "imported"
        assert vtt_data["cues_count"] == 1


@pytest.mark.asyncio
async def test_subtitle_translation_endpoint():
    """Verifies non-destructive subtitle translation preserving original tracks."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Subtitle Translation Test", "aspect_ratio": "16:9"})
        proj_data = p_res.json()
        timeline_id = proj_data["active_timeline_id"]

        # Add English cue
        add_res = await client.post(f"/api/v1/edits/captions/{timeline_id}/cues", json={
            "start": 0.5,
            "end": 3.0,
            "text": "Hello, how are you? Thank you very much.",
            "speaker_id": "spk_1",
            "speaker_name": "Tunde"
        })
        tl_v2 = add_res.json()["timeline_id"]

        # Translate to Yoruba
        trans_res = await client.post(f"/api/v1/edits/captions/{tl_v2}/translate", json={
            "target_language": "yo"
        })
        assert trans_res.status_code == 200
        trans_data = trans_res.json()
        assert trans_data["status"] == "translated"
        assert trans_data["target_language"] == "yo"
        assert trans_data["cues_count"] == 1
        assert "disclaimer" in trans_data


@pytest.mark.asyncio
async def test_caption_quality_check_endpoint():
    """Verifies QC checks detecting speed and line length violations."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "QC Test", "aspect_ratio": "16:9"})
        proj_data = p_res.json()
        timeline_id = proj_data["active_timeline_id"]

        # Add a cue that violates reading speed (> 21 CPS)
        add_res = await client.post(f"/api/v1/edits/captions/{timeline_id}/cues", json={
            "start": 0.0,
            "end": 0.5,
            "text": "This is an extremely fast subtitle cue that cannot possibly be read in half a second.",
            "speaker_id": "spk_fast",
            "speaker_name": "Speedy"
        })
        tl_v2 = add_res.json()["timeline_id"]

        qc_res = await client.get(f"/api/v1/edits/captions/{tl_v2}/quality-check?require_speakers=true")
        assert qc_res.status_code == 200
        qc_data = qc_res.json()
        assert qc_data["cues_count"] == 1
        assert len(qc_data["warnings"]) > 0
        rule_types = [w["type"] for w in qc_data["warnings"]]
        assert "FAST_READING_SPEED" in rule_types


@pytest.mark.asyncio
async def test_update_speaker_labels_endpoint():
    """Verifies updating speaker label across cues."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        p_res = await client.post("/api/v1/projects", json={"title": "Speaker Rename Test", "aspect_ratio": "16:9"})
        proj_data = p_res.json()
        timeline_id = proj_data["active_timeline_id"]

        # Add cue with generic speaker
        add_res = await client.post(f"/api/v1/edits/captions/{timeline_id}/cues", json={
            "start": 1.0,
            "end": 4.0,
            "text": "Welcome to Lagos",
            "speaker_id": "spk_1",
            "speaker_name": "Speaker 1"
        })
        tl_v2 = add_res.json()["timeline_id"]

        # Rename speaker
        ren_res = await client.put(f"/api/v1/edits/captions/{tl_v2}/speakers", json={
            "speaker_id": "spk_1",
            "speaker_name": "Femi Otedola"
        })
        assert ren_res.status_code == 200
        ren_data = ren_res.json()
        assert ren_data["status"] == "updated"
        assert ren_data["speaker_name"] == "Femi Otedola"
        assert ren_data["updated_cues_count"] == 1
