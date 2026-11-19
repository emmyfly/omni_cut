"""CORS policy: only configured origins are allowed; broad third-party wildcards are rejected."""
import pytest
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.core.config import Settings


def _prod(**overrides) -> Settings:
    base = dict(
        ENVIRONMENT="production",
        SECRET_KEY="e4b2d3c1" * 8,
        REQUIRE_AUTH=True,
        DATABASE_URL="postgresql+asyncpg://user:pass@db-cluster.internal:5432/omnicut",
        USE_LOCAL_STORAGE_FALLBACK=False,
        S3_ACCESS_KEY="AKIA_PROD_ACCESS_KEY",
        S3_SECRET_KEY="PROD_SECRET_KEY_NOT_DEFAULT",
        S3_BUCKET_NAME="omnicut-production-media",
        PAYMENT_WEBHOOK_SECRET="cryptographic-webhook-secret-production-key",
        CORS_ORIGINS=["https://app.omnicut.africa"],
    )
    base.update(overrides)
    return Settings(**base)


async def _preflight(origin: str):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.options(
            "/api/v1/projects",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )


@pytest.mark.asyncio
async def test_arbitrary_vercel_subdomain_is_not_allowed():
    res = await _preflight("https://attacker-controlled.vercel.app")
    assert "access-control-allow-origin" not in res.headers


@pytest.mark.asyncio
async def test_configured_origin_is_allowed():
    res = await _preflight("http://localhost:3000")
    assert res.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_empty_cors_origins_env_does_not_fall_back_to_wildcard():
    s = Settings(CORS_ORIGINS="   ")
    assert "*" not in s.CORS_ORIGINS


def test_production_rejects_broad_vercel_regex():
    s = _prod(CORS_ORIGIN_REGEX=r"^https://.*\.vercel\.app$")
    with pytest.raises(ValueError, match="CORS_ORIGIN_REGEX matches arbitrary third-party"):
        s.validate_production_config(strict_checks=True)


def test_production_accepts_scoped_regex():
    s = _prod(CORS_ORIGIN_REGEX=r"^https://omnicut-[a-z0-9-]+-myteam\.vercel\.app$")
    s.validate_production_config(strict_checks=True)


def test_trusted_frontends_are_allowed_even_when_cors_origins_is_overridden():
    """A host-side CORS_ORIGINS value replaces the defaults; the project's own sites must survive it."""
    s = Settings(CORS_ORIGINS="https://somewhere-else.example")
    assert "https://omni-cut.vercel.app" in s.effective_cors_origins
    assert "https://omnicut.vercel.app" in s.effective_cors_origins
    assert "https://somewhere-else.example" in s.effective_cors_origins


def test_effective_origins_are_deduplicated_and_never_contain_a_wildcard_by_default():
    s = Settings(CORS_ORIGINS="https://omni-cut.vercel.app,https://omni-cut.vercel.app")
    assert s.effective_cors_origins.count("https://omni-cut.vercel.app") == 1
    assert "*" not in s.effective_cors_origins


@pytest.mark.asyncio
async def test_live_frontend_origin_gets_the_allow_origin_header():
    res = await _preflight("https://omni-cut.vercel.app")
    assert res.status_code == 200
    assert res.headers.get("access-control-allow-origin") == "https://omni-cut.vercel.app"
