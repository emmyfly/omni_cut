"""
Jobs that can no longer finish (worker died, server restarted, nobody picked them up) must be failed
automatically, together with what they leave behind, so users are never stuck behind them. A render job stuck
in queued/processing used to block re-exporting that timeline forever ("already in progress").
"""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import select

from apps.api.src.db.models.user import User
from apps.api.src.db.models.project import Project
from apps.api.src.db.models.timeline import Timeline
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job
from apps.api.src.db.models.export import Export
from apps.api.src.services import job_recovery as jr
from apps.api.src.services.job_recovery import (
    recover_stuck_jobs,
    recover_jobs_after_restart,
    run_job_reaper,
)

NOW = datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)


def ago(seconds: int) -> datetime:
    return NOW - timedelta(seconds=seconds)


@pytest.fixture
async def db():
    from conftest import TestingSessionLocal
    async with TestingSessionLocal() as session:
        yield session


async def _project(db):
    user = User(email=f"j-{uuid.uuid4().hex[:6]}@example.com", hashed_password="!", tier="free")
    db.add(user)
    await db.flush()
    project = Project(id=str(uuid.uuid4()), user_id=user.id, title="p", aspect_ratio="16:9",
                      target_width=640, target_height=360, target_fps=25)
    db.add(project)
    await db.flush()
    timeline = Timeline(id=str(uuid.uuid4()), project_id=project.id, version=1, tracks_data={}, duration_seconds=1.0)
    db.add(timeline)
    await db.flush()
    return user, project, timeline


def _job(project, task_type, status, age, result_data=None):
    return Job(id=str(uuid.uuid4()), project_id=project.id, task_type=task_type, status=status,
               progress_percentage=10, result_data=result_data or {}, created_at=ago(age), updated_at=ago(age))


async def _get(db, model, ident):
    await db.commit()
    stmt = select(model).where(model.id == ident).execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one()


# ── stale processing, with limits per kind of job ─────────────────────────────

@pytest.mark.asyncio
async def test_silent_processing_jobs_are_failed_with_limits_that_fit_each_kind(db):
    _, project, _ = await _project(db)
    ingest_ok = _job(project, "INGEST", "processing", 1500)       # a 25 min proxy is legitimate
    ingest_dead = _job(project, "INGEST", "processing", 3600)
    render_ok = _job(project, "RENDER", "processing", 600)
    render_dead = _job(project, "RENDER", "processing", 2400)     # renders report progress, silence = dead
    done = _job(project, "RENDER", "completed", 99999)
    db.add_all([ingest_ok, ingest_dead, render_ok, render_dead, done])
    await db.commit()

    recovered = await recover_stuck_jobs(db, now=NOW)

    assert set(recovered) == {ingest_dead.id, render_dead.id}
    assert (await _get(db, Job, ingest_ok.id)).status == "processing"
    assert (await _get(db, Job, render_ok.id)).status == "processing"
    assert (await _get(db, Job, done.id)).status == "completed"
    failed = await _get(db, Job, render_dead.id)
    assert failed.status == "failed" and "try again" in failed.error_message.lower()


@pytest.mark.asyncio
async def test_jobs_nobody_picked_up_are_failed_after_the_queue_timeout(db):
    _, project, _ = await _project(db)
    waiting = _job(project, "INGEST", "queued", 600)
    abandoned = _job(project, "INGEST", "queued", 3600)
    db.add_all([waiting, abandoned])
    await db.commit()

    recovered = await recover_stuck_jobs(db, now=NOW)

    assert recovered == [abandoned.id]
    assert (await _get(db, Job, waiting.id)).status == "queued"
    assert "worker" in (await _get(db, Job, abandoned.id)).error_message.lower()


# ── what a dead job leaves behind ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_the_asset_of_a_dead_ingest_job_is_failed_so_the_user_can_re_upload(db):
    user, project, _ = await _project(db)
    stuck = Asset(id=str(uuid.uuid4()), user_id=user.id, project_id=project.id, storage_key="k/a.mp4",
                  file_name="a.mp4", mime_type="video/mp4", file_size_bytes=1, status="processing")
    fine = Asset(id=str(uuid.uuid4()), user_id=user.id, project_id=project.id, storage_key="k/b.mp4",
                 file_name="b.mp4", mime_type="video/mp4", file_size_bytes=1, status="ready")
    db.add_all([stuck, fine])
    db.add(_job(project, "INGEST", "processing", 4000, {"asset_id": stuck.id}))
    await db.commit()

    await recover_stuck_jobs(db, now=NOW)

    a = await _get(db, Asset, stuck.id)
    assert a.status == "failed" and "upload" in a.error_message.lower()
    assert (await _get(db, Asset, fine.id)).status == "ready"


@pytest.mark.asyncio
async def test_only_the_export_belonging_to_the_dead_render_is_failed(db):
    _, project, timeline = await _project(db)
    mine = Export(id=str(uuid.uuid4()), project_id=project.id, timeline_id=timeline.id, storage_key="k/1.mp4", status="rendering")
    other_live = Export(id=str(uuid.uuid4()), project_id=project.id, timeline_id=timeline.id, storage_key="k/2.mp4", status="rendering")
    db.add_all([mine, other_live])
    db.add(_job(project, "RENDER", "processing", 3000, {"export_id": mine.id, "stage": "Encoding"}))
    await db.commit()

    await recover_stuck_jobs(db, now=NOW)

    assert (await _get(db, Export, mine.id)).status == "failed"
    assert (await _get(db, Export, other_live.id)).status == "rendering"  # a concurrent live render is not touched


# ── restart recovery (inline mode) ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_after_a_restart_unfinished_inline_jobs_are_failed_immediately(db):
    user, project, timeline = await _project(db)
    asset = Asset(id=str(uuid.uuid4()), user_id=user.id, project_id=project.id, storage_key="k/a.mp4",
                  file_name="a.mp4", mime_type="video/mp4", file_size_bytes=1, status="processing")
    export = Export(id=str(uuid.uuid4()), project_id=project.id, timeline_id=timeline.id, storage_key="k/1.mp4", status="rendering")
    running = _job(project, "INGEST", "processing", 5, {"asset_id": asset.id, "runner": "inline"})
    queued = _job(project, "RENDER", "queued", 5, {"export_id": export.id, "runner": "inline"})
    finished = _job(project, "RENDER", "completed", 5, {"runner": "inline"})
    cancelled = _job(project, "RENDER", "cancelled", 5, {"runner": "inline"})
    db.add_all([asset, export, running, queued, finished, cancelled])
    await db.commit()

    recovered = await recover_jobs_after_restart(db)

    assert set(recovered) == {running.id, queued.id}
    assert "restart" in (await _get(db, Job, running.id)).error_message.lower()
    assert (await _get(db, Asset, asset.id)).status == "failed"
    assert (await _get(db, Export, export.id)).status == "failed"
    assert (await _get(db, Job, finished.id)).status == "completed"
    assert (await _get(db, Job, cancelled.id)).status == "cancelled"


@pytest.mark.asyncio
async def test_a_restart_does_not_touch_jobs_running_in_a_separate_celery_worker(db):
    """The API restarting says nothing about a worker on another machine; its jobs may be alive."""
    _, project, _ = await _project(db)
    in_worker = _job(project, "RENDER", "processing", 30, {"runner": "celery"})
    untagged = _job(project, "RENDER", "processing", 30, {})  # created before runners were recorded
    db.add_all([in_worker, untagged])
    await db.commit()

    assert await recover_jobs_after_restart(db) == []
    assert (await _get(db, Job, in_worker.id)).status == "processing"
    assert (await _get(db, Job, untagged.id)).status == "processing"


# ── the reaper loop ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_the_reaper_keeps_running_after_a_failed_pass_and_stops_promptly():
    calls = []

    async def flaky(db, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database hiccup")
        return []

    stop = asyncio.Event()
    with patch.object(jr, "recover_stuck_jobs", flaky):
        task = asyncio.create_task(run_job_reaper(stop, interval_seconds=0.05))
        await asyncio.sleep(0.4)
        stop.set()
        await asyncio.wait_for(task, timeout=2)

    assert len(calls) >= 3  # survived the first error and kept going


# ── the user-visible problem ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_dead_render_no_longer_blocks_exporting_the_same_timeline(make_user):
    from httpx import AsyncClient, ASGITransport
    from apps.api.src.main import app
    from conftest import TestingSessionLocal

    headers, _, user_id = await make_user("exp")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", headers=headers,
                                   json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]
        async with TestingSessionLocal() as s:
            timeline = (await s.execute(select(Timeline).where(Timeline.project_id == project_id))).scalars().first()
            stuck_export = Export(id=str(uuid.uuid4()), project_id=project_id, timeline_id=timeline.id,
                                  storage_key="k/x.mp4", status="rendering")
            stuck_job = Job(id=str(uuid.uuid4()), project_id=project_id, task_type="RENDER", status="processing",
                            progress_percentage=40, result_data={"export_id": stuck_export.id},
                            created_at=datetime.now(timezone.utc) - timedelta(hours=2),
                            updated_at=datetime.now(timezone.utc) - timedelta(hours=2))
            s.add_all([stuck_export, stuck_job])
            await s.commit()
            stuck_job_id, timeline_id = stuck_job.id, timeline.id

        body = {"project_id": project_id, "timeline_id": timeline_id, "preset": "fast", "crf": 23,
                "audio_bitrate": "128k", "aspect_ratio": "16:9"}
        with patch("apps.api.src.api.v1.edits.render_timeline_task.delay"):
            blocked = await c.post("/api/v1/edits/render-jobs", headers=headers, json=body)
            assert blocked.json()["job_id"] == stuck_job_id  # "already in progress"

            async with TestingSessionLocal() as s:
                await recover_stuck_jobs(s)

            fresh = await c.post("/api/v1/edits/render-jobs", headers=headers, json=body)
        assert fresh.status_code == 200 and fresh.json()["job_id"] != stuck_job_id
        assert fresh.json()["status"] == "queued"


# ── wiring: startup, shutdown, and what jobs record ───────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("flag,expected_calls", [(True, 1), (False, 0)])
async def test_startup_recovery_runs_only_when_enabled(flag, expected_calls):
    from unittest.mock import AsyncMock
    from apps.api.src import main as main_module
    from apps.api.src.core.config import settings

    recover = AsyncMock(return_value=[])
    with patch.object(main_module, "init_db", AsyncMock()), \
         patch.object(main_module, "recover_jobs_after_restart", recover), \
         patch.object(main_module, "run_job_reaper", AsyncMock()), \
         patch.object(settings, "JOB_RECOVER_ON_STARTUP", flag):
        async with main_module.lifespan(main_module.app):
            pass
    assert recover.await_count == expected_calls


@pytest.mark.asyncio
async def test_the_reaper_starts_with_the_app_and_stops_at_shutdown():
    from unittest.mock import AsyncMock
    from apps.api.src import main as main_module
    from apps.api.src.core.config import settings

    events = []

    async def fake_reaper(stop, *, interval_seconds):
        events.append("started")
        await stop.wait()
        events.append("stopped")

    with patch.object(main_module, "init_db", AsyncMock()), \
         patch.object(main_module, "recover_jobs_after_restart", AsyncMock(return_value=[])), \
         patch.object(main_module, "run_job_reaper", fake_reaper), \
         patch.object(settings, "JOB_REAPER_ENABLED", True):
        async with main_module.lifespan(main_module.app):
            await asyncio.sleep(0.05)
            assert events == ["started"]
    assert events == ["started", "stopped"]


@pytest.mark.asyncio
async def test_a_startup_recovery_error_does_not_stop_the_app_from_starting():
    from unittest.mock import AsyncMock
    from apps.api.src import main as main_module
    from apps.api.src.core.config import settings

    with patch.object(main_module, "init_db", AsyncMock()), \
         patch.object(main_module, "recover_jobs_after_restart", AsyncMock(side_effect=RuntimeError("db down"))), \
         patch.object(main_module, "run_job_reaper", AsyncMock()), \
         patch.object(settings, "JOB_RECOVER_ON_STARTUP", True):
        async with main_module.lifespan(main_module.app):
            pass  # reaching here is the assertion


@pytest.mark.asyncio
async def test_a_submitted_render_job_records_which_export_it_produces(make_user):
    from httpx import AsyncClient, ASGITransport
    from apps.api.src.main import app
    from conftest import TestingSessionLocal

    headers, _, _ = await make_user("rec")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", headers=headers, json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]
        with patch("apps.api.src.api.v1.edits.render_timeline_task.delay"):
            res = await c.post("/api/v1/edits/render-jobs", headers=headers,
                               json={"project_id": project_id, "aspect_ratio": "16:9"})
    body = res.json()
    async with TestingSessionLocal() as s:
        job = (await s.execute(select(Job).where(Job.id == body["job_id"]))).scalar_one()
    assert job.result_data["export_id"] == body["export_id"]


def test_the_admin_recovery_entry_point_still_works_with_its_single_threshold():
    from apps.worker.src.media.worker_manager import WorkerConcurrencyManager
    assert asyncio.iscoroutinefunction(WorkerConcurrencyManager.recover_stale_jobs)


def test_mark_runner_keeps_the_keys_already_on_the_job():
    from types import SimpleNamespace
    job = SimpleNamespace(result_data={"asset_id": "a1", "stage": "x"})
    jr.mark_runner(job, jr.RUNNER_INLINE)
    assert job.result_data == {"asset_id": "a1", "stage": "x", "runner": "inline"}


@pytest.mark.asyncio
@pytest.mark.parametrize("delay_raises,expected_runner", [(False, "celery"), (True, "inline")])
async def test_render_submission_records_where_the_job_runs(make_user, delay_raises, expected_runner):
    from unittest.mock import AsyncMock
    from httpx import AsyncClient, ASGITransport
    from apps.api.src.main import app
    from conftest import TestingSessionLocal

    headers, _, _ = await make_user("run")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", headers=headers, json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]
        delay = patch("apps.api.src.api.v1.edits.render_timeline_task.delay",
                      side_effect=Exception("broker down") if delay_raises else None)
        with delay, patch("apps.api.src.api.v1.edits.run_render_logic", AsyncMock()):
            res = await c.post("/api/v1/edits/render-jobs", headers=headers,
                               json={"project_id": project_id, "aspect_ratio": "16:9"})
    async with TestingSessionLocal() as s:
        job = (await s.execute(select(Job).where(Job.id == res.json()["job_id"]))).scalar_one()
    assert job.result_data["runner"] == expected_runner
    assert "export_id" in job.result_data


@pytest.mark.asyncio
@pytest.mark.parametrize("delay_raises,expected_runner", [(False, "celery"), (True, "inline")])
async def test_analysis_submission_records_where_the_job_runs(make_user, delay_raises, expected_runner):
    from unittest.mock import AsyncMock
    from httpx import AsyncClient, ASGITransport
    from apps.api.src.main import app
    from conftest import TestingSessionLocal

    headers, _, user_id = await make_user("ana")
    async with TestingSessionLocal() as s:
        asset = Asset(id=str(uuid.uuid4()), user_id=user_id, storage_key="k/a.mp4", file_name="a.mp4",
                      mime_type="video/mp4", file_size_bytes=1, status="ready")
        s.add(asset)
        await s.commit()
        asset_id = asset.id
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        delay = patch("apps.worker.src.tasks.analyze.analyze_media_task.delay",
                      side_effect=Exception("broker down") if delay_raises else None)
        with delay, patch("apps.worker.src.tasks.analyze.run_analysis_logic", AsyncMock()):
            res = await c.post(f"/api/v1/assets/{asset_id}/analyze", headers=headers)
    assert res.status_code == 200, res.text
    async with TestingSessionLocal() as s:
        job = (await s.execute(select(Job).where(Job.id == res.json()["job_id"]))).scalar_one()
    assert job.result_data["runner"] == expected_runner


@pytest.mark.asyncio
@pytest.mark.parametrize("celery,expected_runner", [(True, "celery"), (False, "inline")])
async def test_ingestion_dispatch_records_where_the_job_runs(celery, expected_runner):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock
    from apps.api.src.api.v1.assets import dispatch_ingestion
    from apps.api.src.core.config import settings

    asset = SimpleNamespace(id="a1")
    job = SimpleNamespace(id="j1", status="processing", progress_percentage=10, result_data={"asset_id": "a1"})
    db = MagicMock(); db.commit = AsyncMock()
    with patch.object(settings, "ENABLE_CELERY", celery), \
         patch("apps.worker.src.tasks.ingest.process_asset_pipeline.apply_async"), \
         patch("apps.worker.src.tasks.ingest.run_ingestion_sync", new_callable=AsyncMock):
        await dispatch_ingestion(asset, job, db)
    assert job.result_data == {"asset_id": "a1", "runner": expected_runner}


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint", ["render", "analyze"])
async def test_a_broker_outage_is_logged_and_the_work_still_runs_inline(make_user, caplog, endpoint):
    """The fallback to in-process execution used to be silent; it must say that the broker is down."""
    from unittest.mock import AsyncMock
    from httpx import AsyncClient, ASGITransport
    from apps.api.src.main import app
    from conftest import TestingSessionLocal

    headers, _, user_id = await make_user("bo")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        if endpoint == "render":
            project_id = (await c.post("/api/v1/projects", headers=headers, json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]
            ctx = (patch("apps.api.src.api.v1.edits.render_timeline_task.delay", side_effect=ConnectionError("redis down")),
                   patch("apps.api.src.api.v1.edits.run_render_logic", AsyncMock()))
            with ctx[0], ctx[1], caplog.at_level("WARNING"):
                res = await c.post("/api/v1/edits/render-jobs", headers=headers,
                                   json={"project_id": project_id, "aspect_ratio": "16:9"})
        else:
            async with TestingSessionLocal() as s:
                asset = Asset(id=str(uuid.uuid4()), user_id=user_id, storage_key="k/a.mp4", file_name="a.mp4",
                              mime_type="video/mp4", file_size_bytes=1, status="ready")
                s.add(asset)
                await s.commit()
                asset_id = asset.id
            with patch("apps.worker.src.tasks.analyze.analyze_media_task.delay", side_effect=ConnectionError("redis down")), \
                 patch("apps.worker.src.tasks.analyze.run_analysis_logic", AsyncMock()), caplog.at_level("WARNING"):
                res = await c.post(f"/api/v1/assets/{asset_id}/analyze", headers=headers)
    assert res.status_code == 200, res.text
    assert any("broker unavailable" in r.getMessage().lower() for r in caplog.records)
