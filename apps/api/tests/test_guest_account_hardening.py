"""
The shared guest account (dev@omnicut.africa) must never become a privileged or
loginable identity, and anonymous access must be refused whenever auth is required.
"""
from unittest.mock import patch

import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.config import settings

GUEST_EMAIL = "dev@omnicut.africa"


def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
@pytest.mark.parametrize("require_auth,environment", [(True, "development"), (False, "production")])
async def test_anonymous_asset_access_refused_when_auth_required(require_auth, environment):
    with patch.object(settings, "REQUIRE_AUTH", require_auth), patch.object(settings, "ENVIRONMENT", environment):
        async with _client() as c:
            assert (await c.get("/api/v1/assets/library")).status_code == 401
            init = await c.post(
                "/api/v1/assets/upload-direct?key=users/x/raw/x.mp4",
                files={"file": ("x.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, "video/mp4")},
            )
            assert init.status_code == 401


@pytest.mark.asyncio
async def test_guest_mode_still_works_in_development():
    with patch.object(settings, "REQUIRE_AUTH", False), patch.object(settings, "ENVIRONMENT", "development"):
        async with _client() as c:
            assert (await c.get("/api/v1/assets/library")).status_code == 200


@pytest.mark.asyncio
async def test_guest_account_is_not_a_superuser_and_cannot_log_in():
    with patch.object(settings, "REQUIRE_AUTH", False), patch.object(settings, "ENVIRONMENT", "development"):
        async with _client() as c:
            me = await c.get("/api/v1/auth/me")  # auto-provisions the guest
            assert me.status_code == 200 and me.json()["email"] == GUEST_EMAIL
            assert me.json().get("is_superuser") in (False, None)

            for password in ("omnicut123", "mock", ""):
                res = await c.post("/api/v1/auth/login", json={"email": GUEST_EMAIL, "password": password})
                assert res.status_code == 401


@pytest.mark.asyncio
async def test_existing_superuser_guest_row_is_still_not_admin():
    """Databases created by older code have the guest row flagged is_superuser=True."""
    from apps.api.src.core.security import is_admin
    from apps.api.src.db.models.user import User
    legacy = User(email=GUEST_EMAIL, hashed_password="x", tier="pro", is_superuser=True)
    assert is_admin(legacy) is False
    assert is_admin(User(email="ops@example.com", hashed_password="x", tier="free", is_superuser=True)) is True


@pytest.mark.asyncio
async def test_guest_cannot_use_admin_endpoints():
    with patch.object(settings, "REQUIRE_AUTH", False), patch.object(settings, "ENVIRONMENT", "development"):
        async with _client() as c:
            await c.get("/api/v1/auth/me")
            res = await c.post("/api/v1/observability/recover-stale-jobs")
            assert res.status_code == 403, res.text
