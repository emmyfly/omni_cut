"""Media tokens let <video>/<img> tags authenticate without exposing the login token in URLs."""
import uuid
from unittest.mock import patch

import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.config import settings


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _login(client) -> tuple[dict, str]:
    email = f"media-{uuid.uuid4().hex[:8]}@example.com"
    await client.post("/api/v1/auth/register", json={"email": email, "password": "correct-horse-battery"})
    res = await client.post("/api/v1/auth/login", json={"email": email, "password": "correct-horse-battery"})
    token = res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, token


@pytest.mark.asyncio
async def test_media_token_requires_authentication_when_auth_is_required():
    with patch.object(settings, "REQUIRE_AUTH", True):
        async with _client() as c:
            assert (await c.post("/api/v1/auth/media-token")).status_code == 401


@pytest.mark.asyncio
async def test_media_token_works_on_media_endpoints_via_query_string():
    with patch.object(settings, "REQUIRE_AUTH", True):
        async with _client() as c:
            headers, _ = await _login(c)
            res = await c.post("/api/v1/auth/media-token", headers=headers)
            assert res.status_code == 200
            body = res.json()
            assert body["expires_in"] == 15 * 60
            media = body["access_token"]

            missing = f"/api/v1/assets/{uuid.uuid4()}/preview"
            # No credentials -> 401; valid media token -> authenticated (then 404: no such asset).
            assert (await c.get(missing)).status_code == 401
            assert (await c.get(missing, params={"access_token": media})).status_code == 404


@pytest.mark.asyncio
async def test_login_token_is_not_accepted_in_the_query_string():
    with patch.object(settings, "REQUIRE_AUTH", True):
        async with _client() as c:
            _, login_token = await _login(c)
            res = await c.get(f"/api/v1/assets/{uuid.uuid4()}/preview", params={"access_token": login_token})
            assert res.status_code == 401


@pytest.mark.asyncio
async def test_media_token_is_not_a_login_token():
    with patch.object(settings, "REQUIRE_AUTH", True):
        async with _client() as c:
            headers, _ = await _login(c)
            media = (await c.post("/api/v1/auth/media-token", headers=headers)).json()["access_token"]
            as_bearer = await c.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {media}"})
            assert as_bearer.status_code == 401
            # ...nor on non-media endpoints via the query string
            via_query = await c.get("/api/v1/auth/me", params={"access_token": media})
            assert via_query.status_code == 401
