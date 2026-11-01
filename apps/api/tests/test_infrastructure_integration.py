import os
import json
import uuid
import hashlib
import tempfile
import asyncio
import subprocess
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.src.core.config import settings
from apps.api.src.db.session import create_engine_and_session
from apps.api.src.db.base import Base
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.job import Job
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.export import Export
from apps.api.src.services.storage_service import LocalStorageService, get_storage_service
from apps.worker.src.celery_app import celery_app
from apps.worker.src.config import worker_settings
from apps.worker.src.media.worker_manager import WorkerConcurrencyManager
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, Clip, TrackType, CanvasConfig, Transition, TransitionType
)


def get_file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


# ── 1. API & Database Connectivity and Transaction Handling ───────────────────

@pytest.mark.asyncio
async def test_api_database_connectivity_and_transactions():
    """Verifies async DB connection, transaction commits, queries, and rollback integrity."""
    test_db_url = "sqlite+aiosqlite:///:memory:"
    test_engine, session_maker = create_engine_and_session(test_db_url)
    
    # Initialize schema
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Test commit transaction
    async with session_maker() as session:
        user = User(
            id=str(uuid.uuid4()),
            email="infra_test@omnicut.africa",
            hashed_password="hashed_pw_test",
            tier="creator_pro"
        )
        session.add(user)
        await session.commit()
        user_id = user.id

    # Verify query
    async with session_maker() as session:
        fetched = await session.get(User, user_id)
        assert fetched is not None
        assert fetched.email == "infra_test@omnicut.africa"

    # Test rollback on exception
    try:
        async with session_maker() as session:
            failing_user = User(
                id=str(uuid.uuid4()),
                email="will_fail@omnicut.africa",
                hashed_password="pw"
            )
            session.add(failing_user)
            await session.flush()
            raise RuntimeError("Simulated transaction crash")
    except RuntimeError:
        pass

    async with session_maker() as session:
        stmt = select(User).where(User.email == "will_fail@omnicut.africa")
        res = await session.execute(stmt)
        assert res.scalar_one_or_none() is None

    await test_engine.dispose()


# ── 2. Worker & Database State Synchronization ───────────────────────────────

@pytest.mark.asyncio
async def test_worker_database_state_synchronization():
    """Verifies that workers can connect to the database, transition job states, and update exports."""
    test_db_url = "sqlite+aiosqlite:///:memory:"
    test_engine, session_maker = create_engine_and_session(test_db_url)

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    project_id = str(uuid.uuid4())
    job_id = str(uuid.uuid4())

    async with session_maker() as session:
        # Create Project & Queued Job
        user = User(id=str(uuid.uuid4()), email="worker_sync@omnicut.africa", hashed_password="pw")
        session.add(user)
        project = Project(id=project_id, user_id=user.id, title="Worker Sync Project")
        session.add(project)
        job = Job(id=job_id, project_id=project_id, task_type="RENDER", status="queued", progress_percentage=0)
        session.add(job)
        await session.commit()

    # Worker transition to processing
    async with session_maker() as session:
        worker_job = await session.get(Job, job_id)
        assert worker_job.status == "queued"
        worker_job.status = "processing"
        worker_job.progress_percentage = 50
        await session.commit()

    # Worker transition to completed
    async with session_maker() as session:
        worker_job = await session.get(Job, job_id)
        assert worker_job.status == "processing"
        worker_job.status = "completed"
        worker_job.progress_percentage = 100
        worker_job.result_data = json.dumps({"output_url": "s3://bucket/output.mp4"})
        await session.commit()

    # Verify final state
    async with session_maker() as session:
        final_job = await session.get(Job, job_id)
        assert final_job.status == "completed"
        assert final_job.progress_percentage == 100
        assert "s3://bucket/output.mp4" in final_job.result_data

    await test_engine.dispose()


# ── 3. Redis Broker & Celery Transport Verification ──────────────────────────

def test_redis_broker_and_celery_configuration():
    """Verifies Celery connection parameters, socket timeouts, visibility timeouts, and queue registration."""
    conf = celery_app.conf
    assert conf.timezone == "UTC"
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.result_expires == 86400
    assert conf.broker_transport_options.get("visibility_timeout") == 3600
    assert conf.broker_transport_options.get("max_retries") == 5

    # Check that all queues are defined
    routes = conf.task_routes
    assert routes["apps.worker.src.tasks.ingest.*"]["queue"] == "ingest"
    assert routes["apps.worker.src.tasks.render.*"]["queue"] == "render"
    assert routes["apps.worker.src.tasks.analyze.*"]["queue"] == "analyze"


# ── 4. Storage Abstraction, Upload & Retrieval Verification ────────────────────

@pytest.mark.asyncio
async def test_storage_abstraction_upload_and_retrieval():
    """Verifies storage abstraction, private object access, byte preservation, and path security."""
    with tempfile.TemporaryDirectory() as temp_dir:
        storage = LocalStorageService(base_dir=temp_dir)
        
        test_content = b"OmniCut 4K Video Segment Raw Data \x00\x01\x02\x03\xFF"
        storage_key = "projects/test_proj/raw/clip_01.mp4"

        # 1. Save bytes
        saved_key = await storage.save_file_bytes(storage_key, test_content, content_type="video/mp4")
        assert saved_key == storage_key
        assert await storage.file_exists(storage_key) is True

        # 2. Presigned / internal download URL
        download_url = await storage.get_download_url(storage_key)
        assert storage_key in download_url

        # 3. Download to destination file
        download_dest = os.path.join(temp_dir, "downloaded_clip.mp4")
        await storage.download_to_file(storage_key, download_dest)

        # 4. Byte-for-byte integrity check
        with open(download_dest, "rb") as f:
            downloaded_bytes = f.read()
        assert downloaded_bytes == test_content
        assert hashlib.sha256(downloaded_bytes).hexdigest() == hashlib.sha256(test_content).hexdigest()

        # 5. Path traversal security verification
        with pytest.raises(ValueError, match="Path traversal"):
            await storage.save_file_bytes("../../etc/passwd", b"malicious")


# ── 5. Real FFmpeg Rendering Execution & Media Integrity ──────────────────────

@pytest.mark.asyncio
async def test_real_ffmpeg_rendering_job_execution_and_integrity():
    """
    Executes a real FFmpeg video render using test media, validates that original
    media is strictly preserved (immutable SHA-256), and verifies output MP4 metadata.
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        clip1_path = os.path.join(temp_dir, "clip1.mp4")
        clip2_path = os.path.join(temp_dir, "clip2.mp4")
        output_path = os.path.join(temp_dir, "final_render.mp4")

        # Generate two small 1-second test MP4 clips (320x240, 25fps)
        cmd1 = [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=1.0:size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            clip1_path
        ]
        cmd2 = [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=1.0:size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=880:duration=1.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            clip2_path
        ]
        subprocess.run(cmd1, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(cmd2, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Record original SHA-256 hashes to verify immutability
        hash1_before = get_file_sha256(clip1_path)
        hash2_before = get_file_sha256(clip2_path)

        # Build typed TimelineData model
        timeline = TimelineData(
            canvas=CanvasConfig(width=320, height=240, fps=25),
            duration_seconds=1.5,
            tracks=[
                Track(
                    id="track_v1",
                    name="Main Video Track",
                    type=TrackType.VIDEO,
                    order=0,
                    clips=[
                        Clip(
                            id="c1",
                            asset_id="asset_1",
                            timeline_in=0.0,
                            timeline_out=1.0,
                            source_in=0.0,
                            source_out=1.0,
                            transition_out=Transition(
                                id="tr_1",
                                type=TransitionType.CROSSFADE,
                                duration=0.5,
                                target_clip_id="c2"
                            )
                        ),
                        Clip(
                            id="c2",
                            asset_id="asset_2",
                            timeline_in=0.5,
                            timeline_out=1.5,
                            source_in=0.0,
                            source_out=1.0
                        )
                    ]
                )
            ]
        )

        asset_map = {
            "asset_1": clip1_path,
            "asset_2": clip2_path
        }

        # Execute real rendering
        result = await asyncio.to_thread(
            FFmpegRenderEngine.render_timeline,
            timeline=timeline,
            asset_file_map=asset_map,
            output_file_path=output_path
        )

        assert os.path.exists(output_path)
        assert os.path.getsize(output_path) > 1000
        assert result["width"] == 320
        assert result["height"] == 240

        # Validate rendered MP4 using ffprobe
        probe_cmd = [
            "ffprobe", "-v", "error", "-show_entries",
            "format=duration,format_name:stream=codec_name,width,height",
            "-of", "json", output_path
        ]
        probe_proc = subprocess.run(probe_cmd, capture_output=True, text=True, check=True)
        probe_data = json.loads(probe_proc.stdout)
        
        streams = probe_data.get("streams", [])
        v_stream = next((s for s in streams if s.get("codec_name") == "h264"), None)
        assert v_stream is not None
        assert int(v_stream["width"]) == 320
        assert int(v_stream["height"]) == 240

        # Strict media integrity: confirm original raw media was NOT altered in any way
        assert get_file_sha256(clip1_path) == hash1_before
        assert get_file_sha256(clip2_path) == hash2_before


# ── 6. Worker Failure Handling & Stale Recovery ───────────────────────────────

@pytest.mark.asyncio
async def test_worker_retry_policy_and_stale_job_recovery():
    """Verifies that transient errors are retried with exponential backoff and stale jobs recovered."""
    # 1. Test retry on transient error
    call_count = 0
    async def flaky_operation():
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise ConnectionResetError("Connection reset by peer")
        return "success"

    result = await WorkerConcurrencyManager.execute_with_retry(
        flaky_operation,
        max_retries=4,
        initial_delay=0.05,
        backoff_factor=1.5
    )
    assert result == "success"
    assert call_count == 3

    # 2. Test stale job recovery
    test_db_url = "sqlite+aiosqlite:///:memory:"
    test_engine, session_maker = create_engine_and_session(test_db_url)
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with session_maker() as session:
        user = User(id="u_stale", email="stale@omnicut.africa", hashed_password="pw")
        session.add(user)
        proj = Project(id="p_stale", user_id="u_stale", title="Stale Project")
        session.add(proj)
        
        # Add a job that has been stuck in 'processing'
        stale_job = Job(id="j_stale", project_id="p_stale", task_type="RENDER", status="processing")
        session.add(stale_job)
        await session.commit()

        # Recover jobs (threshold 0 seconds so it recovers immediately)
        recovered = await WorkerConcurrencyManager.recover_stale_jobs(session, stale_threshold_seconds=0)
        assert "j_stale" in recovered

        refreshed = await session.get(Job, "j_stale")
        assert refreshed.status == "failed"
        assert "timed out" in refreshed.error_message

    await test_engine.dispose()
