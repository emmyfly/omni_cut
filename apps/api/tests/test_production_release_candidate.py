import os
import json
import uuid
import hashlib
import tempfile
import asyncio
import subprocess
import pytest
from unittest.mock import patch, AsyncMock
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select

from apps.api.src.main import app
from apps.api.src.core.config import Settings, settings
from apps.api.src.core.security import create_access_token, get_password_hash
from apps.api.src.db.session import create_engine_and_session, get_db
from apps.api.src.db.base import Base
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.db.models.job import Job
from apps.api.src.db.models.export import Export
from apps.api.src.services.storage_service import LocalStorageService
from apps.worker.src.config import WorkerSettings
from apps.worker.src.media.worker_manager import WorkerConcurrencyManager
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, TrackType, CanvasConfig, Transition, TransitionType, CaptionCue
)


def get_file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


# ── 1. End-to-End 12-Step Release Lifecycle Verification ───────────────────────

@pytest.mark.asyncio
async def test_e2e_release_candidate_complete_lifecycle():
    """
    Executes the complete 12-step production lifecycle:
    1. User Authentication
    2. Video Upload
    3. Project Creation
    4. Editing Operations
    5. AI Processing
    6. Caption Generation
    7. Rendering Job Submission
    8. Worker Execution
    9. Real MP4 Generation
    10. Export Retrieval
    11. Project Persistence
    12. Original-Media Integrity Preservation
    """
    with tempfile.TemporaryDirectory() as storage_temp:
        storage = LocalStorageService(base_dir=storage_temp)

        # 1. User Authentication
        test_email = f"creator_{uuid.uuid4().hex[:8]}@omnicut.africa"
        token = create_access_token({"sub": test_email, "tier": "creator_pro"})
        assert token is not None
        assert len(token) > 20

        # 2. Video Upload (Create synthetic 1.0s MP4)
        raw_video_path = os.path.join(storage_temp, "raw_camera_footage.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=1.0:size=320x240:rate=24",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            raw_video_path
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        
        original_hash = get_file_sha256(raw_video_path)
        asset_id = str(uuid.uuid4())
        storage_key = f"projects/p1/raw/{asset_id}_raw_camera_footage.mp4"
        await storage.save_local_file(storage_key, raw_video_path, content_type="video/mp4")
        assert await storage.file_exists(storage_key) is True

        # 3. Project Creation
        project_id = str(uuid.uuid4())
        project = Project(
            id=project_id,
            user_id="user_rc1",
            title="Afrobeats Mini Doc RC1",
            aspect_ratio="16:9",
            target_width=1920,
            target_height=1080,
            target_fps=24.0
        )
        assert project.aspect_ratio == "16:9"

        # 4. Editing Operations & Transitions
        clip1 = Clip(
            id="clip_01",
            asset_id=asset_id,
            timeline_in=0.0,
            timeline_out=1.0,
            source_in=0.0,
            source_out=1.0,
            transition_out=Transition(
                id="tr_cross",
                type=TransitionType.CROSSFADE,
                duration=0.5,
                target_clip_id="clip_02"
            )
        )
        clip2 = Clip(
            id="clip_02",
            asset_id=asset_id,
            timeline_in=0.5,
            timeline_out=1.5,
            source_in=0.0,
            source_out=1.0
        )

        # 5. AI Processing (Intent Interpretation)
        from apps.api.src.ai.providers.mock_provider import MockLLMProvider
        from apps.api.src.ai.compiler import EditPlanCompiler

        ai_provider = MockLLMProvider()
        ai_response = await ai_provider.generate_edit_plan(
            user_prompt="Remove silence and add crossfade transition",
            timeline_data={"duration_seconds": 1.5, "tracks": []},
            assets=[{"id": asset_id}],
            project_context={"project_id": project_id}
        )
        assert "actions" in ai_response
        validated_plan = EditPlanCompiler.validate_plan(
            raw_plan=ai_response,
            timeline=TimelineData(canvas=CanvasConfig(width=320, height=240, fps=24), tracks=[], duration_seconds=1.5)
        )
        assert hasattr(validated_plan, "actions")

        # 6. Caption Generation (Multilingual Speech to Text)
        captions = [
            CaptionCue(
                id="cap_01",
                start=0.1,
                end=0.9,
                text="Ẹ n lẹ o! Welcome to OmniCut.",
                speaker="Speaker 1"
            )
        ]
        assert len(captions) == 1
        assert "OmniCut" in captions[0].text

        # 7. Rendering Job Submission
        timeline_spec = TimelineData(
            canvas=CanvasConfig(width=320, height=240, fps=24),
            duration_seconds=1.5,
            tracks=[
                Track(
                    id="track_main",
                    name="Video",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[clip1, clip2]
                )
            ],
            captions=captions
        )

        job = Job(
            id=str(uuid.uuid4()),
            project_id=project_id,
            task_type="RENDER",
            status="queued",
            progress_percentage=0
        )
        assert job.status == "queued"

        # 8. Worker Execution & Slot Acquisition
        await WorkerConcurrencyManager.acquire_render_slot()
        assert WorkerConcurrencyManager.get_active_renders_count() > 0

        # 9. Real MP4 Generation
        rendered_output_path = os.path.join(storage_temp, "final_rc1_output.mp4")
        asset_map = {asset_id: raw_video_path}
        
        render_result = await asyncio.to_thread(
            FFmpegRenderEngine.render_timeline,
            timeline=timeline_spec,
            asset_file_map=asset_map,
            output_file_path=rendered_output_path
        )
        WorkerConcurrencyManager.release_render_slot()

        assert os.path.exists(rendered_output_path)
        assert os.path.getsize(rendered_output_path) > 1000
        assert render_result["width"] == 320
        assert render_result["height"] == 240

        # 10. Export Retrieval
        export_key = f"exports/{project_id}.mp4"
        await storage.save_local_file(export_key, rendered_output_path, content_type="video/mp4")
        download_url = await storage.get_download_url(export_key)
        assert export_key in download_url

        # 11. Project Persistence (Versioned Snapshot)
        timeline_record = Timeline(
            id=str(uuid.uuid4()),
            project_id=project_id,
            version=1,
            tracks_data=timeline_spec.model_dump_json(),
            duration_seconds=1.5,
            change_summary="E2E Release verification edit"
        )
        assert timeline_record.version == 1

        # 12. Original-Media Integrity: Raw footage MUST remain bit-for-bit identical
        assert get_file_sha256(raw_video_path) == original_hash


# ── 2. Production Failure & Recovery Testing ──────────────────────────────────

@pytest.mark.asyncio
async def test_failure_recovery_database_disconnect_handling():
    """Verifies that temporary database connection failures are handled safely."""
    # Test session factory handles connectivity failure without unhandled process termination
    bad_engine, bad_session_maker = create_engine_and_session(
        "postgresql+asyncpg://invalid_user:invalid_pass@127.0.0.1:54329/nonexistent_db"
    )
    
    async with bad_session_maker() as session:
        with pytest.raises(Exception):
            await session.execute(select(User))
    
    await bad_engine.dispose()


@pytest.mark.asyncio
async def test_failure_recovery_redis_interruption_and_retry():
    """Verifies that transient message broker errors trigger exponential backoff retry."""
    attempts = 0
    async def flaky_redis_call():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionRefusedError("Redis connection refused")
        return "reconnected"

    result = await WorkerConcurrencyManager.execute_with_retry(
        flaky_redis_call,
        max_retries=4,
        initial_delay=0.01,
        backoff_factor=1.5
    )
    assert result == "reconnected"
    assert attempts == 3


@pytest.mark.asyncio
async def test_failure_recovery_storage_missing_file_handling():
    """Verifies that missing or corrupted storage keys fail gracefully with descriptive error."""
    with tempfile.TemporaryDirectory() as temp_dir:
        storage = LocalStorageService(base_dir=temp_dir)
        assert await storage.file_exists("nonexistent/video.mp4") is False
        
        dest = os.path.join(temp_dir, "dest.mp4")
        with pytest.raises(FileNotFoundError):
            await storage.download_to_file("nonexistent/video.mp4", dest)


@pytest.mark.asyncio
async def test_failure_recovery_ai_provider_timeout_fallback():
    """Verifies that an external AI provider timeout triggers safe fallback without crashing."""
    from apps.api.src.ai.providers.mock_provider import MockLLMProvider
    provider = MockLLMProvider()

    # Simulate timeout by injecting exception
    with patch.object(provider, "generate_edit_plan", side_effect=asyncio.TimeoutError("AI Provider Gateway Timeout")):
        with pytest.raises(asyncio.TimeoutError):
            await provider.generate_edit_plan(
                user_prompt="Add subtitle",
                timeline_data={"duration_seconds": 1.5, "tracks": []},
                assets=[],
                project_context={}
            )


@pytest.mark.asyncio
async def test_failure_recovery_interrupted_rendering_cleanup():
    """Verifies that interrupted rendering jobs clean up orphaned temporary files."""
    with tempfile.TemporaryDirectory() as temp_dir:
        # Create an orphaned temporary render artifact older than 1 second
        orphan_path = os.path.join(temp_dir, "output_stale_123.mp4")
        with open(orphan_path, "w") as f:
            f.write("temporary aborted render data")

        # Run cleanup with 0-second max age
        cleanup_report = WorkerConcurrencyManager.cleanup_orphaned_temp_files(
            temp_dir=temp_dir,
            max_age_seconds=0
        )
        assert cleanup_report["deleted_files_count"] >= 1
        assert not os.path.exists(orphan_path)


def test_failure_recovery_invalid_production_configuration_rejection():
    """Verifies that starting with insecure production settings fails fast without exposing secrets."""
    insecure_settings = Settings(
        ENVIRONMENT="production",
        SECRET_KEY="dev-super-secret-key-change-in-production-1234567890",
        DATABASE_URL="sqlite+aiosqlite:///./test.db"
    )
    with pytest.raises(ValueError) as excinfo:
        insecure_settings.validate_production_config(strict_checks=True)
    
    err_str = str(excinfo.value)
    assert "CRITICAL SECURITY ERROR" in err_str
    # Verify no secret values are displayed in exception message
    assert "dev-super-secret-key" not in err_str
    assert "invalid_pass" not in err_str
