"""
Queueing a task "succeeds" even when no worker is running, and the job then waits forever (live, Nov 2026:
uploads stuck on "processing", AI video stuck on "QUEUED", because the only worker was a laptop that was
off). The API must check that a worker listens on the queue, and otherwise do the work itself or say no.
"""
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import select

from apps.api.src.core.config import settings
from apps.api.src.services import worker_presence as wp

REAL_PROBE = wp._probe   # captured before the conftest fixture replaces it with "always present"


@pytest.fixture
def no_workers(monkeypatch):
    monkeypatch.setattr(wp, "_probe", AsyncMock(return_value=False))


def _inspect_replying(replies):
    inspector = MagicMock()
    inspector.active_queues.return_value = replies
    return patch("apps.worker.src.celery_app.celery_app.control.inspect", return_value=inspector)


# ---------------------------------------------------------------- the check itself
@pytest.mark.asyncio
async def test_a_worker_counts_only_for_the_queues_it_consumes(monkeypatch):
    monkeypatch.setattr(wp, "_probe", REAL_PROBE)
    with _inspect_replying({"celery@laptop": [{"name": "render"}, {"name": "ingest"}]}):
        assert await wp.worker_available("ingest")
        assert not await wp.worker_available("video_gen")


@pytest.mark.asyncio
@pytest.mark.parametrize("replies", [None, {}])
async def test_no_replies_means_no_worker(monkeypatch, replies):
    monkeypatch.setattr(wp, "_probe", REAL_PROBE)
    with _inspect_replying(replies):
        assert not await wp.worker_available("ingest")


@pytest.mark.asyncio
async def test_an_unreachable_broker_means_no_worker(monkeypatch):
    monkeypatch.setattr(wp, "_probe", REAL_PROBE)
    with patch("apps.worker.src.celery_app.celery_app.control.inspect", side_effect=ConnectionError("redis down")):
        assert not await wp.worker_available("ingest")


@pytest.mark.asyncio
async def test_answers_are_cached_and_a_no_expires_sooner_than_a_yes(monkeypatch):
    probe = AsyncMock(return_value=False)
    monkeypatch.setattr(wp, "_probe", probe)
    clock = [1000.0]
    monkeypatch.setattr(wp.time, "monotonic", lambda: clock[0])

    assert not await wp.worker_available("ingest")
    assert not await wp.worker_available("ingest")
    assert probe.await_count == 1                      # cached

    probe.return_value = True                          # a worker has just been started
    clock[0] += wp.TTL_ABSENT + 0.1
    assert await wp.worker_available("ingest")         # noticed once the short "no" expires
    assert probe.await_count == 2
    clock[0] += wp.TTL_ABSENT + 0.1
    assert await wp.worker_available("ingest")         # a "yes" lasts longer
    assert probe.await_count == 2
    assert wp.TTL_ABSENT < wp.TTL_PRESENT


# ---------------------------------------------------------------- what each dispatch site does without a worker
@pytest.mark.asyncio
async def test_uploads_are_processed_in_the_api_when_no_worker_listens(no_workers):
    from apps.api.src.api.v1.assets import dispatch_ingestion
    asset = SimpleNamespace(id="asset-1")
    job = SimpleNamespace(id="job-1", status="queued", progress_percentage=0, result_data={})
    db = MagicMock()
    db.commit = AsyncMock()
    with patch.object(settings, "ENABLE_CELERY", True), \
         patch("apps.worker.src.tasks.ingest.process_asset_pipeline.apply_async") as queued, \
         patch("apps.worker.src.tasks.ingest.run_ingestion_sync", new_callable=AsyncMock) as inline:
        await dispatch_ingestion(asset, job, db)
    queued.assert_not_called()
    inline.assert_awaited_once_with("asset-1", "job-1", db)
    assert job.result_data["runner"] == "inline"


@pytest.mark.asyncio
async def test_renders_run_in_the_api_when_no_worker_listens(no_workers, make_user):
    from apps.api.src.main import app
    headers, _, _ = await make_user("render-noworker")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", headers=headers,
                                   json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]
        with patch("apps.api.src.api.v1.edits.render_timeline_task.delay") as queued, \
             patch("apps.api.src.api.v1.edits.run_render_logic", AsyncMock()) as inline:
            res = await c.post("/api/v1/edits/render-jobs", headers=headers,
                               json={"project_id": project_id, "aspect_ratio": "16:9"})
    assert res.status_code == 200, res.text
    queued.assert_not_called()
    inline.assert_awaited_once()


@pytest.mark.asyncio
async def test_analysis_runs_in_the_api_when_no_worker_listens(no_workers, make_user):
    from apps.api.src.main import app
    from apps.api.src.db.models.asset import Asset
    from conftest import TestingSessionLocal
    headers, _, user_id = await make_user("analyze-noworker")
    async with TestingSessionLocal() as s:
        asset = Asset(id=str(uuid.uuid4()), user_id=user_id, storage_key="k/a.mp4", file_name="a.mp4",
                      mime_type="video/mp4", file_size_bytes=1, status="ready")
        s.add(asset)
        await s.commit()
        asset_id = asset.id
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        with patch("apps.worker.src.tasks.analyze.analyze_media_task.delay") as queued, \
             patch("apps.worker.src.tasks.analyze.run_analysis_logic", AsyncMock()) as inline:
            res = await c.post(f"/api/v1/assets/{asset_id}/analyze", headers=headers)
    assert res.status_code == 200, res.text
    queued.assert_not_called()
    inline.assert_awaited_once()


@pytest.mark.asyncio
async def test_ai_video_is_refused_and_the_quota_released_when_no_worker_listens(no_workers, monkeypatch):
    from apps.api.src.main import app
    from apps.api.src.core.security import get_current_user
    from apps.api.src.db.models.user import User
    from apps.api.src.db.models.ai_generation import AIVideoGeneration
    from conftest import TestingSessionLocal
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)

    async with TestingSessionLocal() as s:
        user = User(id=str(uuid.uuid4()), email=f"ai-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x",
                    full_name="AI", tier="creator", is_active=True, is_superuser=False)
        s.add(user)
        await s.commit()
        await s.refresh(user)
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            with patch("apps.api.src.api.v1.ai_video.generate_ai_video_task.delay") as queued:
                res = await c.post("/api/v1/ai-video/generate", json={
                    "prompt": "A mother and child at the beach", "aspect_ratio": "16:9", "duration_seconds": 5.0,
                    "resolution": "1080p", "idempotency_key": f"k-{uuid.uuid4()}",
                    "model": "mock-video-v1", "provider": "mock"})
            quota = (await c.get("/api/v1/ai-video/quota")).json()
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert res.status_code == 503, res.text
    queued.assert_not_called()
    assert quota["reserved_seconds"] == 0 and quota["active_jobs_count"] == 0
    async with TestingSessionLocal() as s:
        gens = (await s.execute(select(AIVideoGeneration).where(AIVideoGeneration.user_id == user.id))).scalars().all()
    assert [g.status for g in gens] == ["FAILED"]      # nothing left waiting in QUEUED


# ---------------------------------------------------------------- exports without a worker: light, and limited
async def _submit_render(make_user, user_tag, duration, body=None):
    from apps.api.src.main import app
    from apps.api.tests.test_render_jobs import _set_timeline_duration
    headers, _, _ = await make_user(user_tag)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        project_id = (await c.post("/api/v1/projects", headers=headers,
                                   json={"title": "P", "aspect_ratio": "16:9"})).json()["id"]
        await _set_timeline_duration(project_id, duration)
        with patch("apps.api.src.api.v1.edits.render_timeline_task.delay") as queued, \
             patch("apps.api.src.api.v1.edits.run_render_logic", AsyncMock()) as inline:
            res = await c.post("/api/v1/edits/render-jobs", headers=headers,
                               json={"project_id": project_id, "aspect_ratio": "16:9", **(body or {})})
    return res, queued, inline


@pytest.mark.asyncio
async def test_without_a_worker_a_1080p_export_runs_light_at_720p_and_says_so(no_workers, make_user):
    res, queued, inline = await _submit_render(make_user, "light-720", 60.0, {"width": 1920, "height": 1080})
    assert res.status_code == 200, res.text
    queued.assert_not_called()
    s = inline.call_args.kwargs["export_settings"]
    assert (s["width"], s["height"]) == (1280, 720)
    assert s["low_resource"] is True
    assert "1280x720" in res.json()["notice"]


@pytest.mark.asyncio
async def test_without_a_worker_a_long_export_is_refused_before_any_work(no_workers, make_user):
    from apps.worker.src.media.light_export import MAX_SECONDS
    res, queued, inline = await _submit_render(make_user, "light-long", MAX_SECONDS + 1)
    assert res.status_code == 503
    assert "export worker" in res.json()["detail"]
    queued.assert_not_called()
    inline.assert_not_awaited()


@pytest.mark.asyncio
async def test_without_a_worker_an_export_at_the_limit_still_runs(no_workers, make_user):
    from apps.worker.src.media.light_export import MAX_SECONDS
    res, _, inline = await _submit_render(make_user, "light-edge", MAX_SECONDS)
    assert res.status_code == 200, res.text
    inline.assert_awaited_once()


@pytest.mark.asyncio
async def test_with_a_worker_exports_are_unchanged(make_user):
    res, queued, inline = await _submit_render(make_user, "worker-hd", 600.0, {"width": 1920, "height": 1080})
    assert res.status_code == 200, res.text
    inline.assert_not_awaited()
    s = queued.call_args.kwargs["export_settings"]
    assert (s["width"], s["height"]) == (1920, 1080)
    assert s["low_resource"] is False
    assert res.json()["notice"] is None
