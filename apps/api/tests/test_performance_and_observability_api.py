from contextlib import contextmanager
import os
import uuid
import asyncio
import pytest
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
from httpx import AsyncClient, ASGITransport
from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.db.models.job import Job
from apps.api.src.db.models.project import Project
from apps.api.src.db.session import get_db

settings.USE_LOCAL_STORAGE_FALLBACK = True
settings.AI_PROVIDER = "mock"


@pytest.mark.asyncio
async def test_optimistic_concurrency_control():
    """Verifies that concurrent edits cannot silently overwrite newer timeline versions."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Create project (starts at version 1)
        p_res = await client.post("/api/v1/projects", json={"title": "Concurrency Project", "aspect_ratio": "16:9"})
        assert p_res.status_code in [200, 201]
        proj_data = p_res.json()
        project_id = proj_data["id"]

        # Fetch active timeline
        tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
        assert tl_res.status_code == 200
        tl_data = tl_res.json()
        assert tl_data["version"] == 1
        tracks = tl_data["tracks_data"]

        # Client A updates with expected_version = 1 -> succeeds to version 2
        save_a = await client.post(f"/api/v1/timelines/by-project/{project_id}", json={
            "tracks_data": tracks,
            "change_summary": "Client A update",
            "expected_version": 1
        })
        assert save_a.status_code == 200
        assert save_a.json()["version"] == 2

        # Client B (stale client) tries to update with expected_version = 1 -> rejected with 409 Conflict!
        save_b = await client.post(f"/api/v1/timelines/by-project/{project_id}", json={
            "tracks_data": tracks,
            "change_summary": "Client B conflicting update",
            "expected_version": 1
        })
        assert save_b.status_code == 409
        err_msg = save_b.json()["detail"]
        assert "Timeline version conflict" in err_msg


@pytest.mark.asyncio
async def test_duplicate_render_submission_prevention():
    """Verifies that duplicate render job requests return the existing in-flight job."""
    transport = ASGITransport(app=app)
    with patch("apps.api.src.api.v1.edits.run_render_logic") as mock_render:
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Create project
            p_res = await client.post("/api/v1/projects", json={"title": "Duplicate Render Test", "aspect_ratio": "16:9"})
            proj_data = p_res.json()
            project_id = proj_data["id"]

            # 2. Add video asset to project
            a_res = await client.post("/api/v1/assets/init-upload", json={
                "project_id": project_id,
                "file_name": "test_clip.mp4",
                "file_size_bytes": 1024 * 50,
                "mime_type": "video/mp4"
            })
            asset_id = a_res.json()["asset_id"]

            # Add clip to timeline
            tl_res = await client.get(f"/api/v1/timelines/by-project/{project_id}")
            tl_data = tl_res.json()
            timeline_id = tl_data["id"]
            tracks = tl_data["tracks_data"]
            tracks["tracks"][0]["clips"].append({
                "id": "c1",
                "asset_id": asset_id,
                "timeline_in": 0.0,
                "timeline_out": 3.0,
                "source_in": 0.0,
                "source_out": 3.0,
                "speed": 1.0,
                "volume": 1.0
            })
            await client.post(f"/api/v1/timelines/by-project/{project_id}", json={
                "tracks_data": tracks,
                "change_summary": "Added clip"
            })

            # Submit first render job
            render_res1 = await client.post("/api/v1/edits/render-jobs", json={
                "project_id": project_id,
                "timeline_id": timeline_id,
                "preset": "fast"
            })
            assert render_res1.status_code == 200
            job1 = render_res1.json()

            # Submit duplicate render job immediately
            render_res2 = await client.post("/api/v1/edits/render-jobs", json={
                "project_id": project_id,
                "timeline_id": timeline_id,
                "preset": "fast"
            })
            assert render_res2.status_code == 200
            job2 = render_res2.json()

            # Confirms returning the existing active job instead of spinning up a redundant worker task
            assert job2["job_id"] == job1["job_id"]
            assert "already in progress" in job2["message"].lower()


@pytest.mark.asyncio
async def test_observability_metrics_endpoint():
    """Verifies operational metrics: CPU, memory, disk, worker limits, queue depths."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with _acting_as(_admin()):
            res = await client.get("/api/v1/observability/metrics")
        assert res.status_code == 200
        metrics = res.json()
        assert metrics["status"] == "operational"
        assert metrics["system_resources"]["cpu_cores"] >= 1
        assert "disk_total_gb" in metrics["system_resources"]
        assert metrics["worker_fleet"]["max_concurrent_renders"] >= 1
        assert "total_jobs" in metrics["queue_metrics"]


@contextmanager
def _acting_as(user):
    from apps.api.src.core.security import get_current_user
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def _admin():
    from apps.api.src.db.models.user import User
    return User(id="admin-1", email="ops@example.com", hashed_password="x", tier="free", is_superuser=True)


@pytest.mark.asyncio
async def test_stale_job_recovery_endpoint():
    """Verifies detecting and failing stale hung jobs (admin only)."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with _acting_as(_admin()):
            res = await client.post("/api/v1/observability/recover-stale-jobs?timeout_seconds=60")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "success"
        assert "recovered_count" in data


@pytest.mark.asyncio
async def test_cleanup_temporary_files_endpoint():
    """Verifies temporary files purge endpoint (admin only)."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with _acting_as(_admin()):
            res = await client.post("/api/v1/observability/cleanup-temp?max_age_seconds=300")
        assert res.status_code == 200
        assert res.json()["status"] == "success"


@pytest.mark.asyncio
async def test_maintenance_endpoints_reject_non_admins():
    from apps.api.src.db.models.user import User
    regular = User(id="u-1", email="user@example.com", hashed_password="x", tier="pro", is_superuser=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        with _acting_as(regular):
            assert (await client.post("/api/v1/observability/recover-stale-jobs")).status_code == 403
            assert (await client.post("/api/v1/observability/cleanup-temp")).status_code == 403
            assert (await client.get("/api/v1/observability/metrics")).status_code == 403


@pytest.mark.asyncio
async def test_concurrent_api_load():
    """Verifies API server handles concurrent requests under load without dropping connections."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Warmup connection & dev user initialization
        warmup = await client.get("/health")
        assert warmup.status_code == 200

        # Launch 25 concurrent requests to /api/v1/templates
        tasks = [client.get("/api/v1/templates") for _ in range(25)]
        responses = await asyncio.gather(*tasks)

        for res in responses:
            assert res.status_code == 200
            assert len(res.json()) >= 7

