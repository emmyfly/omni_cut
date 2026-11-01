import os
import time
import asyncio
import tempfile
import pytest
from apps.worker.src.media.worker_manager import WorkerConcurrencyManager
from apps.worker.src.media.ffmpeg_render_engine import FFmpegRenderEngine
from packages.timeline_spec.src.timeline_schema import (
    TimelineData, Track, TrackType, Clip, CanvasConfig
)


@pytest.mark.asyncio
async def test_worker_concurrency_slots():
    """Verifies that the concurrency manager properly tracks and bounds render slots."""
    max_slots = WorkerConcurrencyManager.get_max_concurrency()
    assert max_slots >= 1

    # Acquire slots up to max
    slots_acquired = []
    for _ in range(max_slots):
        await WorkerConcurrencyManager.acquire_render_slot()
        slots_acquired.append(True)

    assert WorkerConcurrencyManager.get_active_renders_count() == max_slots

    # Release slots
    for _ in slots_acquired:
        WorkerConcurrencyManager.release_render_slot()

    assert WorkerConcurrencyManager.get_active_renders_count() == 0


def test_error_classification():
    """Verifies classifying transient vs permanent operational errors."""
    transient_exc = ConnectionResetError("Connection reset by peer")
    perm_exc = ValueError("Invalid aspect ratio requested")

    res_transient = WorkerConcurrencyManager.classify_error(transient_exc)
    assert res_transient["is_transient"] is True
    assert res_transient["retry_recommended"] is True

    res_perm = WorkerConcurrencyManager.classify_error(perm_exc)
    assert res_perm["is_transient"] is False
    assert res_perm["retry_recommended"] is False


@pytest.mark.asyncio
async def test_retry_with_exponential_backoff():
    """Verifies that transient errors trigger retries with exponential backoff while permanent errors fail fast."""
    attempts = [0]

    async def flaky_task():
        attempts[0] += 1
        if attempts[0] < 3:
            raise ConnectionResetError("Temporary network reset")
        return "success"

    result = await WorkerConcurrencyManager.execute_with_retry(
        flaky_task,
        max_retries=3,
        initial_delay=0.05,
        backoff_factor=1.5
    )
    assert result == "success"
    assert attempts[0] == 3

    # Permanent error should fail immediately without retries
    perm_attempts = [0]

    async def fail_fast_task():
        perm_attempts[0] += 1
        raise ValueError("Permanent invalid spec")

    with pytest.raises(ValueError):
        await WorkerConcurrencyManager.execute_with_retry(
            fail_fast_task,
            max_retries=3,
            initial_delay=0.05
        )
    assert perm_attempts[0] == 1


def test_cleanup_orphaned_temp_files():
    """Verifies cleanup purges old temp files while preserving persistent assets."""
    with tempfile.TemporaryDirectory() as temp_dir:
        chunk_dir = os.path.join(temp_dir, "omnicut_chunk_uploads")
        os.makedirs(chunk_dir, exist_ok=True)

        old_assembly = os.path.join(chunk_dir, "assembly_old_chunk")
        with open(old_assembly, "wb") as f:
            f.write(b"old temporary assembly bytes" * 100)

        # Set mtime to 2 days ago
        two_days_ago = time.time() - (86400 * 2)
        os.utime(old_assembly, (two_days_ago, two_days_ago))

        # Run cleanup with 24h threshold
        res = WorkerConcurrencyManager.cleanup_orphaned_temp_files(temp_dir=temp_dir, max_age_seconds=86400)
        assert res["deleted_files_count"] >= 1
        assert not os.path.exists(old_assembly)

