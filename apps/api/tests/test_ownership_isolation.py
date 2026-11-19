"""
Regression tests: one user must never reach another user's projects, assets or jobs.
Guards against re-introducing `OR user_id IS NULL` style ownership checks.
"""
import uuid
import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.db.session import get_db
from apps.api.src.db.models.asset import Asset
from apps.api.src.db.models.job import Job


async def _register_and_login(client: AsyncClient, tag: str) -> dict:
    email = f"{tag}-{uuid.uuid4().hex[:8]}@example.com"
    password = "correct-horse-battery"
    reg = await client.post("/api/v1/auth/register", json={"email": email, "password": password, "full_name": tag})
    assert reg.status_code == 200, reg.text
    login = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _db_session():
    gen = app.dependency_overrides[get_db]()
    session = await gen.__anext__()
    return gen, session


@pytest.mark.asyncio
async def test_users_cannot_access_each_others_resources():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        alice = await _register_and_login(client, "alice")
        bob = await _register_and_login(client, "bob")

        created = await client.post(
            "/api/v1/projects", headers=alice, json={"title": "Alice private", "aspect_ratio": "16:9"}
        )
        assert created.status_code == 201, created.text
        project_id = created.json()["id"]

        # Owner can read; another user gets 404 for every project-scoped operation.
        assert (await client.get(f"/api/v1/projects/{project_id}", headers=alice)).status_code == 200
        assert (await client.get(f"/api/v1/projects/{project_id}", headers=bob)).status_code == 404
        assert (
            await client.patch(f"/api/v1/projects/{project_id}", headers=bob, json={"title": "hijacked"})
        ).status_code == 404
        assert (await client.get(f"/api/v1/timelines/by-project/{project_id}", headers=bob)).status_code == 404
        assert (await client.delete(f"/api/v1/projects/{project_id}", headers=bob)).status_code == 404

        # Alice's project is intact and untouched.
        still = await client.get(f"/api/v1/projects/{project_id}", headers=alice)
        assert still.status_code == 200
        assert still.json()["title"] == "Alice private"

        # Bob's listings never include Alice's data.
        listing = await client.get("/api/v1/projects", headers=bob)
        assert project_id not in [p["id"] for p in listing.json()]


@pytest.mark.asyncio
async def test_job_status_is_scoped_to_owner_including_projectless_jobs():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        alice = await _register_and_login(client, "alice")
        bob = await _register_and_login(client, "bob")

        alice_id = (await client.get("/api/v1/auth/me", headers=alice)).json()["id"]

        gen, session = await _db_session()
        try:
            asset = Asset(
                id=str(uuid.uuid4()),
                user_id=alice_id,
                storage_key=f"users/{alice_id}/raw/x.mp4",
                file_name="x.mp4",
                mime_type="video/mp4",
                file_size_bytes=10,
                status="ready",
            )
            session.add(asset)
            await session.commit()

            library_job = Job(project_id=None, task_type="INGEST", status="completed",
                              progress_percentage=100, result_data={"asset_id": asset.id})
            orphan_job = Job(project_id=None, task_type="ANALYZE", status="queued",
                             progress_percentage=0, result_data={"stage": "no owner recorded"})
            session.add_all([library_job, orphan_job])
            await session.commit()
            library_job_id, orphan_job_id = library_job.id, orphan_job.id
        finally:
            await session.close()
            await gen.aclose()

        # Owner (via asset) can see the project-less job; another user cannot.
        assert (await client.get(f"/api/v1/jobs/{library_job_id}", headers=alice)).status_code == 200
        assert (await client.get(f"/api/v1/jobs/{library_job_id}", headers=bob)).status_code == 404
        # A job with no resolvable owner is not exposed to ordinary users.
        assert (await client.get(f"/api/v1/jobs/{orphan_job_id}", headers=alice)).status_code == 404
        assert (await client.get(f"/api/v1/jobs/{orphan_job_id}", headers=bob)).status_code == 404
