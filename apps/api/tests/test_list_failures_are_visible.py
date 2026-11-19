"""
A failing database query must not look like "you have no projects". The list endpoints used to catch every
exception and return [], so an outage was indistinguishable from data loss. They now log the error and answer 503.
"""
from unittest.mock import patch

import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_project_list_answers_503_and_logs_when_the_query_fails(make_user, caplog):
    headers, _, _ = await make_user("lp")
    async with _client() as c:
        with patch("apps.api.src.api.v1.projects.select", side_effect=RuntimeError("connection lost")), \
             caplog.at_level("ERROR"):
            res = await c.get("/api/v1/projects", headers=headers)
    assert res.status_code == 503
    assert "try again" in res.json()["detail"].lower()
    assert any("connection lost" in (r.exc_text or "") or "list projects" in r.getMessage().lower() for r in caplog.records)


@pytest.mark.asyncio
async def test_brand_profile_list_answers_503_when_the_query_fails(make_user):
    headers, _, _ = await make_user("lb")
    async with _client() as c:
        with patch("apps.api.src.api.v1.branding.select", side_effect=RuntimeError("connection lost")):
            res = await c.get("/api/v1/branding", headers=headers)
    assert res.status_code == 503


@pytest.mark.asyncio
async def test_listing_still_works_when_nothing_is_wrong(make_user):
    headers, _, _ = await make_user("ok")
    async with _client() as c:
        await c.post("/api/v1/projects", headers=headers, json={"title": "Mine", "aspect_ratio": "16:9"})
        res = await c.get("/api/v1/projects", headers=headers)
    assert res.status_code == 200 and [p["title"] for p in res.json()] == ["Mine"]
