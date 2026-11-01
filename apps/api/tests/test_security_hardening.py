import os
import tempfile
import pytest
import sqlite3
from unittest.mock import patch
from httpx import AsyncClient, ASGITransport

from apps.api.src.main import app
from apps.api.src.db.models.user import User
from apps.api.src.core.security import get_current_user
from apps.api.src.core.config import settings
from apps.api.src.services.storage_service import LocalStorageService
from apps.worker.src.media.ffmpeg_render_engine import build_ass_force_style
from packages.timeline_spec.src.timeline_schema import CaptionStyle
from apps.api.src.core.rate_limit import InMemoryRateLimiter
from scripts.backup_manager import BackupManager


# ── 1. Authentication Enforcement Tests ────────────────────────

@pytest.mark.asyncio
async def test_strict_auth_enforcement_rejects_unauthenticated():
    """When REQUIRE_AUTH is enabled, requests without Bearer token must receive HTTP 401."""
    with patch.object(settings, "REQUIRE_AUTH", True):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            res = await ac.get("/api/v1/projects")
            assert res.status_code == 401
            assert "Could not validate credentials" in res.json()["detail"]


# ── 2. Cross-User Authorization Tests ──────────────────────────

@pytest.mark.asyncio
async def test_cross_user_resource_access_denied():
    """User B cannot access or mutate User A's projects."""
    user_a = User(id="user_alpha_1", email="alpha@omnicut.africa", tier="free")
    user_b = User(id="user_beta_2", email="beta@omnicut.africa", tier="free")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        try:
            # User A creates a project
            app.dependency_overrides[get_current_user] = lambda: user_a
            create_res = await ac.post(
                "/api/v1/projects",
                json={"title": "Alpha Confidential Video", "aspect_ratio": "16:9"}
            )
            assert create_res.status_code == 201
            project_id = create_res.json()["id"]

            # Switch to User B (intruder)
            app.dependency_overrides[get_current_user] = lambda: user_b

            # User B attempts to read User A's project
            b_read_res = await ac.get(f"/api/v1/projects/{project_id}")
            assert b_read_res.status_code == 404
            assert b_read_res.json()["detail"] == "Project not found"

            # User B attempts to delete User A's project
            b_del_res = await ac.delete(f"/api/v1/projects/{project_id}")
            assert b_del_res.status_code == 404
        finally:
            app.dependency_overrides.pop(get_current_user, None)


# ── 3. Administrative Privilege Enforcement ────────────────────

@pytest.mark.asyncio
async def test_admin_privilege_enforced_on_maintenance_endpoints():
    """Regular users cannot trigger system recovery, but admins can."""
    regular_user = User(id="user_reg_1", email="reg@omnicut.africa", tier="free")
    admin_user = User(id="user_admin_1", email="admin@omnicut.africa", tier="admin")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        try:
            # Regular user attempt -> 403 Forbidden
            app.dependency_overrides[get_current_user] = lambda: regular_user
            user_res = await ac.post("/api/v1/observability/recover-stale-jobs")
            assert user_res.status_code == 403
            assert "Administrative privileges required" in user_res.json()["detail"]

            # Admin user attempt -> 200 OK
            app.dependency_overrides[get_current_user] = lambda: admin_user
            admin_res = await ac.post("/api/v1/observability/recover-stale-jobs")
            assert admin_res.status_code == 200
            assert admin_res.json()["status"] == "success"
        finally:
            app.dependency_overrides.pop(get_current_user, None)


# ── 4. Path Traversal Hardening Tests ──────────────────────────

def test_local_storage_path_traversal_prevention():
    """LocalStorageService strictly rejects relative path traversal attempts."""
    with tempfile.TemporaryDirectory() as temp_dir:
        storage = LocalStorageService(base_dir=temp_dir)

        # Standard safe path
        safe_path = storage._get_abs_path("projects/p1/raw/video.mp4")
        assert safe_path.startswith(temp_dir)

        # Classic traversal
        with pytest.raises(ValueError, match="Path traversal attempt detected"):
            storage._get_abs_path("../../../../etc/passwd")

        # Nested relative traversal
        with pytest.raises(ValueError, match="Path traversal attempt detected"):
            storage._get_abs_path("projects/../../etc/shadow")


# ── 5. Media Magic Bytes Validation Tests ──────────────────────

@pytest.mark.asyncio
async def test_upload_magic_bytes_inspection():
    """Uploading spoofed text files disguised as video is rejected with graceful failure."""
    user = User(id="user_uploader_1", email="uploader@omnicut.africa", tier="pro")
    app.dependency_overrides[get_current_user] = lambda: user

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        try:
            # 0. Create project first
            p_res = await ac.post(
                "/api/v1/projects",
                json={"title": "Test Security Upload Project", "aspect_ratio": "16:9"}
            )
            assert p_res.status_code == 201
            project_id = p_res.json()["id"]

            # 1. Initialize upload
            init_res = await ac.post(
                "/api/v1/assets/init-upload",
                json={
                    "project_id": project_id,
                    "file_name": "malicious.mp4",
                    "mime_type": "video/mp4",
                    "file_size_bytes": 1024
                }
            )
            assert init_res.status_code == 200
            asset_id = init_res.json()["asset_id"]

            # 2. Upload fake content (plain ASCII text without container header)
            fake_video_bytes = b"Hello, this is not an MP4 container! It is raw script."
            files = {"file": ("malicious.mp4", fake_video_bytes, "video/mp4")}
            direct_res = await ac.post(
                f"/api/v1/assets/upload-direct/{asset_id}",
                files=files
            )
            assert direct_res.status_code == 200
            res_data = direct_res.json()
            assert res_data["status"] == "failed"
            assert "Invalid media file" in res_data["error_message"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)


# ── 6. ASS Filter Injection Sanitization Tests ─────────────────

def test_ass_force_style_font_sanitization():
    """Font family inputs with special characters are sanitized to prevent filter injection."""
    malicious_style = CaptionStyle(
        font_family="Impact'; rm -rf /; font='Evil",
        font_size=48,
        color="#FFFFFF"
    )
    result = build_ass_force_style(malicious_style, canvas_height=1080)
    assert "FontName=Impact rm -rf  fontEvil" in result
    assert "'" not in result.split("FontName=")[1].split(",")[0]
    assert ";" not in result.split("FontName=")[1].split(",")[0]


# ── 7. Rate Limiter Tests ──────────────────────────────────────

def test_rate_limiter_blocks_burst_abuse():
    """Rate limiter enforces request ceiling and sets Retry-After header."""
    limiter = InMemoryRateLimiter(requests_per_minute=3)
    from fastapi import Request

    scope = {"type": "http", "client": ("192.168.1.100", 12345), "headers": []}
    req = Request(scope)

    # 3 allowed requests
    limiter(req)
    limiter(req)
    limiter(req)

    # 4th request must raise HTTP 429
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc_info:
        limiter(req)
    assert exc_info.value.status_code == 429
    assert "Rate limit exceeded" in exc_info.value.detail
    assert "Retry-After" in exc_info.value.headers


# ── 8. Production Configuration Validation Tests ───────────────

def test_production_secret_key_validation():
    """Running in production mode with default SECRET_KEY fails fast on startup."""
    with patch.object(settings, "ENVIRONMENT", "production"):
        with patch.object(settings, "SECRET_KEY", "dev-super-secret-key-change-in-production-1234567890"):
            with pytest.raises(ValueError, match="CRITICAL SECURITY ERROR"):
                settings.validate_production_config()

        # Valid strong secret passes
        with patch.object(settings, "SECRET_KEY", "a" * 32):
            # Should not raise
            settings.validate_production_config()


# ── 9. Disaster Recovery Backup & Restoration Test ─────────────

def test_disaster_recovery_backup_and_restore():
    """Performs an actual database backup, restores it to a new location, and verifies integrity."""
    with tempfile.TemporaryDirectory() as temp_dir:
        src_db = os.path.join(temp_dir, "test_source.db")
        backup_folder = os.path.join(temp_dir, "backups")
        restored_db = os.path.join(temp_dir, "restored.db")

        # 1. Populate source DB
        conn = sqlite3.connect(src_db)
        cursor = conn.cursor()
        cursor.execute("CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT);")
        cursor.execute("CREATE TABLE projects (id TEXT PRIMARY KEY, title TEXT);")
        cursor.execute("INSERT INTO users VALUES ('u1', 'test@omnicut.africa');")
        cursor.execute("INSERT INTO projects VALUES ('p1', 'Verified Project');")
        conn.commit()
        conn.close()

        # 2. Run Backup
        backup_file = BackupManager.backup_sqlite_db(src_db, backup_folder)
        assert os.path.exists(backup_file)

        # 3. Restore Backup to clean location
        BackupManager.restore_sqlite_db(backup_file, restored_db)
        assert os.path.exists(restored_db)

        # 4. Verify Restored Database
        stats = BackupManager.verify_restored_db(restored_db)
        assert stats["integrity"] == "ok"
        assert stats["tables"]["users"] == 1
        assert stats["tables"]["projects"] == 1
