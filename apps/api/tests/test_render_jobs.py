import os
import tempfile
from unittest.mock import patch, MagicMock
import pytest
from httpx import AsyncClient, ASGITransport
from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.services.storage_service import get_storage_service

settings.USE_LOCAL_STORAGE_FALLBACK = True


@pytest.mark.asyncio
async def test_render_job_submission_and_lifecycle():
    transport = ASGITransport(app=app)
    with patch("apps.api.src.api.v1.edits.render_timeline_task.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="mock-celery-render-task-123")
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Create Project
            p_res = await client.post("/api/v1/projects", json={"title": "Render Job Test", "aspect_ratio": "16:9"})
            assert p_res.status_code == 201
            project_id = p_res.json()["id"]

            # 2. Submit background render job
            job_res = await client.post(
                "/api/v1/edits/render-jobs",
                json={
                    "project_id": project_id,
                    "preset": "ultrafast",
                    "crf": 23,
                    "audio_bitrate": "128k",
                    "aspect_ratio": "16:9",
                    "fps": 30.0
                }
            )
            assert job_res.status_code == 200
            job_data = job_res.json()
            assert "job_id" in job_data
            assert "export_id" in job_data
            assert job_data["status"] == "queued"
            job_id = job_data["job_id"]
            export_id = job_data["export_id"]

            # Verify Celery delay was invoked with expected parameters
            assert mock_delay.called
            call_kwargs = mock_delay.call_args.kwargs
            assert call_kwargs["project_id"] == project_id
            assert call_kwargs["export_id"] == export_id
            assert call_kwargs["export_settings"]["preset"] == "ultrafast"

            # 3. Poll job status
            poll_res = await client.get(f"/api/v1/edits/render-jobs/{job_id}")
            assert poll_res.status_code == 200
            assert poll_res.json()["id"] == job_id
            assert poll_res.json()["task_type"] == "RENDER"

            # 4. Fetch export metadata
            exp_res = await client.get(f"/api/v1/edits/exports/{export_id}")
            assert exp_res.status_code == 200
            assert exp_res.json()["id"] == export_id
            assert exp_res.json()["project_id"] == project_id


@pytest.mark.asyncio
async def test_render_job_cancellation():
    transport = ASGITransport(app=app)
    with patch("apps.api.src.api.v1.edits.render_timeline_task.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="mock-celery-render-task-456")
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Create Project
            p_res = await client.post("/api/v1/projects", json={"title": "Cancel Render Test", "aspect_ratio": "9:16"})
            assert p_res.status_code == 201
            project_id = p_res.json()["id"]

            # 2. Submit render job
            job_res = await client.post(
                "/api/v1/edits/render-jobs",
                json={
                    "project_id": project_id,
                    "aspect_ratio": "9:16"
                }
            )
            assert job_res.status_code == 200
            job_id = job_res.json()["job_id"]

            # 3. Cancel render job
            cancel_res = await client.post(f"/api/v1/edits/render-jobs/{job_id}/cancel")
            assert cancel_res.status_code == 200
            assert cancel_res.json()["status"] == "cancelled"

            # 4. Verify status is cancelled
            poll_res = await client.get(f"/api/v1/edits/render-jobs/{job_id}")
            assert poll_res.status_code == 200
            assert poll_res.json()["status"] == "cancelled"


@pytest.mark.asyncio
async def test_unauthorized_export_access_blocked():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Querying non-existent or foreign export ID returns 404
        res = await client.get("/api/v1/edits/exports/non_existent_export_id")
        assert res.status_code == 404


async def _set_timeline_duration(project_id: str, seconds: float) -> None:
    from sqlalchemy import select
    from apps.api.src.db.session import get_db
    from apps.api.src.db.models.timeline import Timeline
    gen = app.dependency_overrides[get_db]()
    session = await gen.__anext__()
    try:
        tl = (await session.execute(select(Timeline).where(Timeline.project_id == project_id))).scalars().first()
        tl.duration_seconds = seconds
        await session.commit()
    finally:
        await session.close()
        await gen.aclose()


@pytest.mark.asyncio
async def test_a_target_size_is_passed_to_the_worker():
    transport = ASGITransport(app=app)
    with patch("apps.api.src.api.v1.edits.render_timeline_task.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="t")
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            project_id = (await client.post("/api/v1/projects", json={"title": "Sized", "aspect_ratio": "16:9"})).json()["id"]
            await _set_timeline_duration(project_id, 60.0)
            res = await client.post("/api/v1/edits/render-jobs", json={"project_id": project_id, "target_size_mb": 8.0})
            assert res.status_code == 200, res.text
            assert mock_delay.call_args.kwargs["export_settings"]["target_size_mb"] == 8.0


@pytest.mark.asyncio
async def test_an_impossible_target_size_is_refused_before_any_work_starts():
    transport = ASGITransport(app=app)
    with patch("apps.api.src.api.v1.edits.render_timeline_task.delay") as mock_delay:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            project_id = (await client.post("/api/v1/projects", json={"title": "Too small", "aspect_ratio": "16:9"})).json()["id"]
            await _set_timeline_duration(project_id, 600.0)
            res = await client.post("/api/v1/edits/render-jobs", json={"project_id": project_id, "target_size_mb": 0.2})
            assert res.status_code == 422, res.text
            assert "smallest size" in res.json()["detail"]
            assert not mock_delay.called


@pytest.mark.asyncio
async def test_without_a_target_size_nothing_changes():
    transport = ASGITransport(app=app)
    with patch("apps.api.src.api.v1.edits.render_timeline_task.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="t")
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            project_id = (await client.post("/api/v1/projects", json={"title": "Plain", "aspect_ratio": "16:9"})).json()["id"]
            res = await client.post("/api/v1/edits/render-jobs", json={"project_id": project_id})
            assert res.status_code == 200
            assert mock_delay.call_args.kwargs["export_settings"].get("target_size_mb") is None
