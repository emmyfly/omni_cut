"""
Cancelling a render must actually stop it. The endpoint used to change database rows only: FFmpeg kept encoding,
and the task then wrote "completed" over the "cancelled" status. It also cancelled every unfinished export in
the project, not just the one belonging to the job.
"""
import asyncio
import os
import time
import uuid

import pytest
from sqlalchemy import select, update

from packages.timeline_spec.src.timeline_schema import TimelineData, Track, Clip, TrackType, CanvasConfig
from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job
from apps.api.src.db.models.export import Export
from apps.worker.src.tasks import render as render_module
from apps.worker.src.media.ffmpeg_render_engine import RenderingCancelledException


class SlowStorage:
    def __init__(self, download_delay=0.0, on_save=None):
        self.download_delay, self.on_save = download_delay, on_save

    async def download_to_file(self, key, dest):
        await asyncio.sleep(self.download_delay)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        open(dest, "wb").write(b"x")
        return dest

    async def save_local_file(self, key, path, content_type=None):
        if self.on_save:
            await self.on_save()
        return key

    async def get_download_url(self, key, expires_in=3600):
        return f"https://cdn.test/{key}"


async def _seed(session):
    user = User(email=f"c-{uuid.uuid4().hex[:6]}@example.com", hashed_password="!", tier="free")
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
    export = Export(id=str(uuid.uuid4()), project_id=project.id, timeline_id=timeline.id, storage_key="k/e.mp4", status="queued")
    job = Job(project_id=project.id, task_type="RENDER", status="queued", progress_percentage=0,
              result_data={"stage": "Queued", "export_id": export.id})
    session.add_all([export, job])
    await session.commit()
    return project, timeline, job, export


async def _cancel_like_the_endpoint(job_id, export_id):
    from conftest import TestingSessionLocal
    async with TestingSessionLocal() as s:
        await s.execute(update(Job).where(Job.id == job_id).values(status="cancelled", error_message="Cancelled by user"))
        await s.execute(update(Export).where(Export.id == export_id).values(status="cancelled"))
        await s.commit()


def _fake_render(calls):
    """Blocks like FFmpeg and, like the real runner, checks is_cancelled while it works."""
    def fake(*, timeline, asset_file_map, output_file_path, progress_callback=None, is_cancelled=None, **kwargs):
        calls.append(1)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if is_cancelled and is_cancelled():
                raise RenderingCancelledException("Rendering job cancelled during encoding.")
            time.sleep(0.05)
        open(output_file_path, "wb").write(b"\x00" * 64)
        return {"width": 640, "height": 360, "duration": 1.0}
    return fake


async def _state(job_id, export_id):
    from conftest import TestingSessionLocal
    async with TestingSessionLocal() as s:
        job = (await s.execute(select(Job).where(Job.id == job_id))).scalar_one()
        export = (await s.execute(select(Export).where(Export.id == export_id))).scalar_one()
        return job.status, export.status


async def _run(monkeypatch, storage, calls, cancel_after=None):
    from conftest import TestingSessionLocal
    monkeypatch.setattr(render_module, "CANCEL_POLL_SECONDS", 0.1)
    monkeypatch.setattr(render_module, "get_storage_service", lambda: storage)
    monkeypatch.setattr(render_module.FFmpegRenderEngine, "render_timeline", staticmethod(_fake_render(calls)))

    async with TestingSessionLocal() as session:
        project, timeline, job, export = await _seed(session)
        started = time.monotonic()
        task = asyncio.create_task(render_module.run_render_logic(
            project_id=project.id, timeline_id=timeline.id, export_id=export.id, job_id=job.id,
            export_settings={}, session=session))
        if cancel_after is not None:
            await asyncio.sleep(cancel_after)
            await _cancel_like_the_endpoint(job.id, export.id)
        result = await asyncio.wait_for(task, timeout=8)
        return result, time.monotonic() - started, job.id, export.id


@pytest.mark.asyncio
async def test_cancelling_stops_the_encode_promptly(monkeypatch):
    calls = []
    result, elapsed, job_id, export_id = await _run(monkeypatch, SlowStorage(), calls, cancel_after=0.6)
    assert result["status"] == "cancelled"
    assert elapsed < 4                      # the fake render would otherwise run for 15 s
    assert calls == [1]                     # the encode had started
    assert await _state(job_id, export_id) == ("cancelled", "cancelled")


@pytest.mark.asyncio
async def test_cancelling_while_assets_download_prevents_the_encode_from_starting(monkeypatch):
    calls = []
    result, _, job_id, export_id = await _run(monkeypatch, SlowStorage(download_delay=0.8), calls, cancel_after=0.3)
    assert result["status"] == "cancelled"
    assert calls == []                      # never reached FFmpeg
    assert await _state(job_id, export_id) == ("cancelled", "cancelled")


@pytest.mark.asyncio
async def test_cancelling_during_the_final_upload_is_not_overwritten_by_completed(monkeypatch):
    holder = {}

    async def cancel_during_upload():
        await _cancel_like_the_endpoint(holder["job"], holder["export"])
        await asyncio.sleep(0.2)

    from conftest import TestingSessionLocal
    monkeypatch.setattr(render_module, "CANCEL_POLL_SECONDS", 0.1)
    monkeypatch.setattr(render_module, "get_storage_service", lambda: SlowStorage(on_save=cancel_during_upload))

    def quick_render(*, timeline, asset_file_map, output_file_path, **kwargs):
        open(output_file_path, "wb").write(b"\x00" * 64)
        return {"width": 640, "height": 360, "duration": 1.0}
    monkeypatch.setattr(render_module.FFmpegRenderEngine, "render_timeline", staticmethod(quick_render))

    async with TestingSessionLocal() as session:
        project, timeline, job, export = await _seed(session)
        holder.update(job=job.id, export=export.id)
        result = await render_module.run_render_logic(
            project_id=project.id, timeline_id=timeline.id, export_id=export.id, job_id=job.id,
            export_settings={}, session=session)

    assert result["status"] == "cancelled"
    assert await _state(job.id, export.id) == ("cancelled", "cancelled")   # not "completed" / "ready"


@pytest.mark.asyncio
async def test_a_render_nobody_cancels_still_completes(monkeypatch):
    from conftest import TestingSessionLocal
    monkeypatch.setattr(render_module, "CANCEL_POLL_SECONDS", 0.1)
    monkeypatch.setattr(render_module, "get_storage_service", lambda: SlowStorage())

    def quick_render(*, timeline, asset_file_map, output_file_path, is_cancelled=None, **kwargs):
        time.sleep(0.4)
        assert is_cancelled is not None and is_cancelled() is False
        open(output_file_path, "wb").write(b"\x00" * 64)
        return {"width": 640, "height": 360, "duration": 1.0}
    monkeypatch.setattr(render_module.FFmpegRenderEngine, "render_timeline", staticmethod(quick_render))

    async with TestingSessionLocal() as session:
        project, timeline, job, export = await _seed(session)
        result = await render_module.run_render_logic(
            project_id=project.id, timeline_id=timeline.id, export_id=export.id, job_id=job.id,
            export_settings={}, session=session)
    assert result["export_id"] == export.id
    assert await _state(job.id, export.id) == ("completed", "ready")


# ── the endpoint ──────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_the_cancel_endpoint_cancels_only_the_export_of_that_job(make_user):
    from httpx import AsyncClient, ASGITransport
    from apps.api.src.main import app
    from conftest import TestingSessionLocal

    headers, _, user_id = await make_user("cx")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", headers=headers, json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]
        async with TestingSessionLocal() as s:
            timeline = (await s.execute(select(Timeline).where(Timeline.project_id == project_id))).scalars().first()
            mine = Export(id=str(uuid.uuid4()), project_id=project_id, timeline_id=timeline.id, storage_key="k/1.mp4", status="rendering")
            other = Export(id=str(uuid.uuid4()), project_id=project_id, timeline_id=timeline.id, storage_key="k/2.mp4", status="rendering")
            job = Job(id=str(uuid.uuid4()), project_id=project_id, task_type="RENDER", status="processing",
                      progress_percentage=30, result_data={"export_id": mine.id})
            s.add_all([mine, other, job])
            await s.commit()
            job_id, mine_id, other_id = job.id, mine.id, other.id

        res = await c.post(f"/api/v1/edits/render-jobs/{job_id}/cancel", headers=headers)
        assert res.status_code == 200 and res.json()["status"] == "cancelled"

    async with TestingSessionLocal() as s:
        assert (await s.execute(select(Export.status).where(Export.id == mine_id))).scalar_one() == "cancelled"
        assert (await s.execute(select(Export.status).where(Export.id == other_id))).scalar_one() == "rendering"


@pytest.mark.asyncio
async def test_a_job_without_a_recorded_export_still_cancels_the_projects_unfinished_exports(make_user):
    """Jobs created before export_id was recorded keep the previous behaviour."""
    from httpx import AsyncClient, ASGITransport
    from apps.api.src.main import app
    from conftest import TestingSessionLocal

    headers, _, _ = await make_user("cy")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", headers=headers, json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]
        async with TestingSessionLocal() as s:
            timeline = (await s.execute(select(Timeline).where(Timeline.project_id == project_id))).scalars().first()
            export = Export(id=str(uuid.uuid4()), project_id=project_id, timeline_id=timeline.id, storage_key="k/1.mp4", status="rendering")
            job = Job(id=str(uuid.uuid4()), project_id=project_id, task_type="RENDER", status="processing",
                      progress_percentage=30, result_data={})
            s.add_all([export, job])
            await s.commit()
            job_id, export_id = job.id, export.id
        await c.post(f"/api/v1/edits/render-jobs/{job_id}/cancel", headers=headers)
    async with TestingSessionLocal() as s:
        assert (await s.execute(select(Export.status).where(Export.id == export_id))).scalar_one() == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("settings_in, expected_bytes, expected_light", [
    ({"target_size_mb": 8.0}, 8_000_000, False),
    ({}, None, False),
    ({"low_resource": True}, None, True),
])
async def test_the_worker_passes_size_and_light_mode_to_the_engine(monkeypatch, settings_in, expected_bytes,
                                                                    expected_light):
    from conftest import TestingSessionLocal
    monkeypatch.setattr(render_module, "CANCEL_POLL_SECONDS", 0.1)
    monkeypatch.setattr(render_module, "get_storage_service", lambda: SlowStorage())
    seen = {}

    def quick_render(*, timeline, asset_file_map, output_file_path, target_size_bytes=None, low_resource=False,
                     **kwargs):
        seen["target_size_bytes"] = target_size_bytes
        seen["low_resource"] = low_resource
        open(output_file_path, "wb").write(b"\x00" * 64)
        return {"width": 640, "height": 360, "duration": 1.0}
    monkeypatch.setattr(render_module.FFmpegRenderEngine, "render_timeline", staticmethod(quick_render))

    async with TestingSessionLocal() as session:
        project, timeline, job, export = await _seed(session)
        await render_module.run_render_logic(
            project_id=project.id, timeline_id=timeline.id, export_id=export.id, job_id=job.id,
            export_settings=settings_in, session=session)
    assert seen["target_size_bytes"] == expected_bytes
    assert seen["low_resource"] is expected_light
