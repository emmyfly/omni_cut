"""
Nothing invented may be presented as real: no made-up transcripts, captions, translations or silence cuts.
These features are placeholders (no speech recognition or translation exists yet). Placeholder output is only
produced when ALLOW_PLACEHOLDER_AI is switched on explicitly (development and the older tests); by default every
path fails honestly instead.
"""
import os
import subprocess
import tempfile
import uuid
from unittest.mock import patch

import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select

from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.ai.compiler import EditPlanCompiler
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, TrackType, CanvasConfig,
)
from apps.worker.src.media.transcription_service import TranscriptionService, TranscriptionUnavailable
from apps.worker.src.media.translation_service import TranslationService, TranslationUnavailable

MARKETING = ("Welcome to OmniCut Studio", "AI powered video editing", "Built for modern creators",
             "Nigeria to the world", "premier African AI video editing suite")


@pytest.fixture(autouse=True)
def placeholders_off():
    with patch.object(settings, "ALLOW_PLACEHOLDER_AI", False):
        yield


def _timeline(duration=20.0):
    return TimelineData(
        canvas=CanvasConfig(width=640, height=360, fps=25), duration_seconds=duration,
        tracks=[Track(id="t1", name="Video", type=TrackType.VIDEO, order=0, clips=[
            Clip(id="c1", asset_id="asset-1", timeline_in=0.0, timeline_out=duration, source_in=0.0, source_out=duration)])],
    )


def _plan(*action_types):
    return {"id": "p1", "project_id": "proj", "user_prompt": "do it", "summary": "s",
            "actions": [{"action_type": a, "parameters": {}} for a in action_types]}


# ── transcription ─────────────────────────────────────────────────────────────

def test_transcription_refuses_to_invent_a_script(tmp_path):
    media = tmp_path / "a.mp4"
    media.write_bytes(b"not important")
    with pytest.raises(TranscriptionUnavailable):
        TranscriptionService.transcribe_audio(str(media))


def test_transcription_still_structures_words_that_the_caller_supplies(tmp_path):
    media = tmp_path / "a.mp4"
    media.write_bytes(b"x")
    words = [{"word": "Hi", "start": 0.0, "end": 0.4, "speaker_id": "s0"}]
    assert TranscriptionService.transcribe_audio(str(media), mock_payload=words)["full_text"] == "Hi"


def test_the_placeholder_script_is_only_available_when_explicitly_allowed(tmp_path):
    media = tmp_path / "a.mp4"
    media.write_bytes(b"x")
    with patch.object(settings, "ALLOW_PLACEHOLDER_AI", True):
        assert "OmniCut" in TranscriptionService.transcribe_audio(str(media))["full_text"]


# ── translation ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("lang", ["yo", "ha", "ig", "pcm", "fr", "sw"])
def test_translation_does_not_fake_other_languages(lang):
    tl = _timeline()
    from packages.timeline_spec.src.timeline_schema import CaptionCue
    tl.tracks.append(Track(id="cap", name="Captions", type=TrackType.CAPTION, order=1, clips=[],
                           cues=[CaptionCue(id="q1", start=0.0, end=1.0, text="Good morning everyone")]))
    with pytest.raises(TranslationUnavailable):
        TranslationService.translate_track(tl, source_track_id="cap", target_language=lang)


# ── the AI copilot ────────────────────────────────────────────────────────────

def test_a_remove_silence_action_is_dropped_instead_of_cutting_at_invented_timestamps():
    tl = _timeline(20.0)
    plan = EditPlanCompiler.validate_plan(_plan("REMOVE_SILENCE"), tl)
    assert plan.actions == []
    assert any("silence" in w.lower() for w in plan.validation_warnings)
    assert EditPlanCompiler.apply_plan(plan, tl).tracks[0].clips[0].timeline_out == 20.0  # untouched


def test_an_add_captions_action_creates_an_empty_track_with_a_warning_not_placeholder_text():
    tl = _timeline()
    plan = EditPlanCompiler.validate_plan(_plan("ADD_CAPTION_TRACK"), tl)
    assert any("caption" in w.lower() and "speech" in w.lower() for w in plan.validation_warnings)
    result = EditPlanCompiler.apply_plan(plan, tl)
    cues = [c for t in result.tracks if t.type == TrackType.CAPTION for c in (t.cues or [])]
    assert cues == []


def test_the_copilot_placeholders_remain_available_when_explicitly_allowed():
    tl = _timeline(20.0)
    with patch.object(settings, "ALLOW_PLACEHOLDER_AI", True):
        plan = EditPlanCompiler.validate_plan(_plan("REMOVE_SILENCE", "ADD_CAPTION_TRACK"), tl)
        assert len(plan.actions) == 2
        result = EditPlanCompiler.apply_plan(plan, tl)
    texts = [c.text for t in result.tracks if t.type == TrackType.CAPTION for c in (t.cues or [])]
    assert any("OmniCut" in t for t in texts)


# ── endpoints ─────────────────────────────────────────────────────────────────

async def _project(c, headers):
    return (await c.post("/api/v1/projects", headers=headers, json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]


@pytest.mark.asyncio
async def test_auto_captions_without_a_script_are_refused_not_invented(make_user):
    headers, _, _ = await make_user("cap")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = await _project(c, headers)
        res = await c.post("/api/v1/edits/generate-captions", headers=headers,
                           json={"project_id": project_id, "asset_id": "a1"})
    assert res.status_code == 501
    assert "not available" in res.json()["detail"].lower()
    assert not any(m.lower() in res.text.lower() for m in MARKETING)


@pytest.mark.asyncio
async def test_captions_from_the_users_own_script_use_exactly_their_words(make_user):
    headers, _, _ = await make_user("cap2")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = await _project(c, headers)
        res = await c.post("/api/v1/edits/generate-captions", headers=headers,
                           json={"project_id": project_id, "asset_id": "a1",
                                 "sample_text": "Ẹ káàbọ̀ sí ilé wa"})
        assert res.status_code == 200, res.text
        cues = [cue for t in res.json()["tracks_data"]["tracks"] if t["type"] == "caption" for cue in (t.get("cues") or [])]
    assert " ".join(cue["text"] for cue in cues) == "Ẹ káàbọ̀ sí ilé wa"


@pytest.mark.asyncio
async def test_translating_subtitles_into_an_unsupported_language_is_refused(make_user):
    headers, _, _ = await make_user("tr")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = await _project(c, headers)
        made = await c.post("/api/v1/edits/generate-captions", headers=headers,
                            json={"project_id": project_id, "asset_id": "a1", "sample_text": "Good morning everyone"})
        timeline_id = made.json()["id"]
        res = await c.post(f"/api/v1/edits/captions/{timeline_id}/translate", headers=headers,
                           json={"target_language": "yo"})
    assert res.status_code == 501
    assert "not available" in res.json()["detail"].lower()
    assert "Ẹ wò ó" not in res.text


# ── analysis and configuration ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_media_analysis_completes_without_inventing_a_transcript():
    from conftest import TestingSessionLocal
    from apps.api.src.db.models.user import User
    from apps.api.src.db.models.project import Project
    from apps.api.src.db.models.asset import Asset
    from apps.api.src.db.models.job import Job
    from apps.worker.src.tasks import analyze as analyze_module

    with tempfile.TemporaryDirectory() as d:
        clip = os.path.join(d, "c.mp4")
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=2.0:size=160x120:rate=25",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0", "-c:v", "libx264", "-c:a", "aac", clip],
                       check=True, capture_output=True)

        class Storage:
            async def download_to_file(self, key, dest):
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                open(dest, "wb").write(open(clip, "rb").read())
                return dest

            async def save_local_file(self, key, path, content_type=None):
                return key

            async def get_download_url(self, key, expires_in=3600):
                return f"https://cdn.test/{key}"

        async with TestingSessionLocal() as s:
            user = User(email=f"an-{uuid.uuid4().hex[:6]}@example.com", hashed_password="!", tier="free")
            s.add(user)
            await s.flush()
            project = Project(id=str(uuid.uuid4()), user_id=user.id, title="p", aspect_ratio="16:9",
                              target_width=640, target_height=360, target_fps=25)
            s.add(project)
            await s.flush()
            asset = Asset(id=str(uuid.uuid4()), user_id=user.id, project_id=project.id, storage_key="k/c.mp4",
                          file_name="c.mp4", mime_type="video/mp4", file_size_bytes=1, status="ready", duration_seconds=2.0)
            job = Job(project_id=project.id, task_type="ANALYZE", status="queued", progress_percentage=0, result_data={})
            s.add_all([asset, job])
            await s.commit()

            with patch.object(analyze_module, "get_storage_service", lambda: Storage()):
                result = await analyze_module.run_analysis_logic(asset_id=asset.id, job_id=job.id, session=s)

            await s.refresh(asset)
            await s.refresh(job)

    assert job.status == "completed"
    assert result["transcript_available"] is False
    assert result.get("transcript_summary") in (None, {})
    assert asset.transcript_storage_key is None
    assert not any(m.lower() in str(result).lower() for m in MARKETING)
    assert "scenes" in result and "silences" in result  # the real analysis still ran


def test_production_refuses_to_start_with_placeholder_ai_enabled():
    from apps.api.src.core.config import Settings
    s = Settings(
        ENVIRONMENT="production", SECRET_KEY="e4b2d3c1" * 8, REQUIRE_AUTH=True,
        DATABASE_URL="postgresql+asyncpg://user:pass@db-cluster.internal:5432/omnicut",
        USE_LOCAL_STORAGE_FALLBACK=False, S3_ACCESS_KEY="AKIA_PROD_ACCESS_KEY",
        S3_SECRET_KEY="PROD_SECRET_KEY_NOT_DEFAULT", S3_BUCKET_NAME="omnicut-production-media",
        PAYMENT_WEBHOOK_SECRET="cryptographic-webhook-secret-production-key",
        CORS_ORIGINS=["https://app.omnicut.africa"], ALLOW_PLACEHOLDER_AI=True,
    )
    with pytest.raises(ValueError, match="ALLOW_PLACEHOLDER_AI must be false in production"):
        s.validate_production_config(strict_checks=True)
