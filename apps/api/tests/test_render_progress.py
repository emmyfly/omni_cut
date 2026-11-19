"""
Render progress must reach the database while the render is running. The progress callback is called by the
render function; it used to schedule commits with asyncio.create_task on a loop that was itself blocked by the
render, so no progress was ever committed until the render had finished.
"""
import os
import time
import uuid

import pytest

from packages.timeline_spec.src.timeline_schema import TimelineData, Track, Clip, TrackType, CanvasConfig
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job
from apps.api.src.db.models.export import Export
from apps.worker.src.tasks import render as render_module

RENDER_SECONDS = 1.2


class FakeStorage:
    async def download_to_file(self, key, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        open(dest, "wb").write(b"x")
        return dest

    async def save_local_file(self, key, path, content_type=None):
        return key

    async def get_download_url(self, key, expires_in=3600):
        return f"https://cdn.test/{key}"


async def _seed(session):
    user = User(email=f"r-{uuid.uuid4().hex[:6]}@example.com", hashed_password="!", tier="free")
    session.add(user)
    await session.flush()
    project = Project(id=str(uuid.uuid4()), user_id=user.id, title="p", aspect_ratio="16:9",
                      target_width=640, target_height=360, target_fps=25)
    session.add(project)
    await session.flush()
    asset = Asset(id=str(uuid.uuid4()), user_id=user.id, project_id=project.id, storage_key="k/a.mp4",
                  file_name="a.mp4", mime_type="video/mp4", file_size_bytes=1, status="ready")
    session.add(asset)
    tl = TimelineData(
        canvas=CanvasConfig(width=640, height=360, fps=25), duration_seconds=1.0,
        tracks=[Track(id="t", name="V", type=TrackType.VIDEO, order=0, clips=[
            Clip(id="c", asset_id=asset.id, timeline_in=0.0, timeline_out=1.0, source_in=0.0, source_out=1.0)])])
    timeline = Timeline(id=str(uuid.uuid4()), project_id=project.id, version=1, tracks_data=tl.model_dump(), duration_seconds=1.0)
    session.add(timeline)
    await session.flush()
    export = Export(id=str(uuid.uuid4()), project_id=project.id, timeline_id=timeline.id,
                    storage_key="k/e.mp4", status="pending")
    job = Job(project_id=project.id, task_type="RENDER", status="queued", progress_percentage=0,
              result_data={"stage": "Queued", "export_id": export.id})
    session.add_all([job, export])
    await session.commit()
    return project, timeline, job, export


@pytest.mark.asyncio
async def test_progress_is_committed_while_the_render_is_still_running(monkeypatch):
    from conftest import TestingSessionLocal  # the in-memory test database

    finished_at = {}

    def fake_render(*, timeline, asset_file_map, output_file_path, progress_callback=None, **kwargs):
        for pct in (20, 40, 60, 80):
            time.sleep(RENDER_SECONDS / 5)  # blocking, like FFmpeg
            if progress_callback:
                progress_callback(pct, f"Encoding video ({pct}%)")
        open(output_file_path, "wb").write(b"\x00" * 1024)
        finished_at["t"] = time.monotonic()
        return {"width": 640, "height": 360, "duration": 1.0}

    monkeypatch.setattr(render_module, "get_storage_service", lambda: FakeStorage())
    monkeypatch.setattr(render_module.FFmpegRenderEngine, "render_timeline", staticmethod(fake_render))

    async with TestingSessionLocal() as session:
        project, timeline, job, export = await _seed(session)

        commit_times = []
        original_commit = session.commit

        results_seen = []

        async def spy_commit():
            commit_times.append(time.monotonic())
            results_seen.append(dict(job.result_data or {}))
            return await original_commit()

        monkeypatch.setattr(session, "commit", spy_commit)

        result = await render_module.run_render_logic(
            project_id=project.id, timeline_id=timeline.id, export_id=export.id, job_id=job.id,
            export_settings={}, session=session)

    assert result["export_id"] == export.id
    # the job keeps pointing at its export through every progress write (stuck-job recovery relies on it)
    assert all(r.get("export_id") == export.id for r in results_seen), results_seen
    during = [t for t in commit_times if t < finished_at["t"]]
    # Preparation commits (2) plus the "15%" commit happen before encoding starts; the progress
    # updates are the extra commits that happen while the fake render is running.
    assert len(during) >= 5, f"progress reached the database only after the render ended ({len(during)} commits during it)"
