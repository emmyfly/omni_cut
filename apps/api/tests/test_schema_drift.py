"""
Models and the database schema must not drift apart unnoticed.
  * CI fails when a model changes without a migration (migrations == models).
  * The running app reports missing tables/columns and NOT NULL columns the code writes NULLs to.
create_all (used at startup) never alters an existing table, so a new column on a live database is silent
until a query fails at runtime.
"""
import asyncio
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.config import Config
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine

from apps.api.src.main import app
from apps.api.src.db.base import Base
import apps.api.src.db.models  # noqa: F401  (registers every model)
from apps.api.src.db import schema_check
from apps.api.src.db.schema_check import compare_schema, find_schema_issues

ROOT = Path(__file__).resolve().parents[3]


# ── CI guard: migrations == models ────────────────────────────────────────────

def test_migrations_produce_exactly_the_schema_the_models_describe(tmp_path):
    db_file = tmp_path / "migrated.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db_file}"}
    run = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-800:]

    engine = sa.create_engine(f"sqlite:///{db_file}")
    with engine.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diffs == [], (
        "A model changed without a migration. Run `alembic revision --autogenerate -m '<what changed>'`, "
        f"review it, and commit it. Differences: {diffs}"
    )


def test_there_is_a_single_migration_head():
    heads = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_heads()
    assert len(heads) == 1, f"migration history has branched: {heads}"


# ── the schema comparison ─────────────────────────────────────────────────────

class StubInspector:
    def __init__(self, tables):
        self._tables = tables  # {table: {column: nullable}}

    def get_table_names(self):
        return list(self._tables)

    def get_columns(self, table):
        return [{"name": n, "nullable": nullable} for n, nullable in self._tables[table].items()]


def _metadata():
    md = sa.MetaData()
    sa.Table("jobs", md, sa.Column("id", sa.String, primary_key=True),
             sa.Column("project_id", sa.String, nullable=True), sa.Column("status", sa.String, nullable=False))
    sa.Table("exports", md, sa.Column("id", sa.String, primary_key=True))
    return md


def test_a_matching_schema_has_no_issues():
    insp = StubInspector({"jobs": {"id": False, "project_id": True, "status": False}, "exports": {"id": False}})
    assert compare_schema(_metadata(), insp) == []


def test_missing_tables_and_columns_are_reported():
    insp = StubInspector({"jobs": {"id": False, "status": False}})
    issues = compare_schema(_metadata(), insp)
    assert "missing column: jobs.project_id" in issues
    assert "missing table: exports" in issues


def test_a_not_null_column_the_code_writes_nulls_to_is_reported():
    insp = StubInspector({"jobs": {"id": False, "project_id": False, "status": False}, "exports": {"id": False}})
    issues = compare_schema(_metadata(), insp)
    assert any("jobs.project_id" in i and "NOT NULL" in i for i in issues)


def test_harmless_differences_are_not_reported():
    # database column is nullable where the model says NOT NULL, and an extra column exists: neither breaks the app
    insp = StubInspector({"jobs": {"id": False, "project_id": True, "status": True, "legacy": True}, "exports": {"id": False}})
    assert compare_schema(_metadata(), insp) == []


@pytest.mark.asyncio
async def test_against_a_real_database_missing_pieces_are_found(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'live.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    assert await find_schema_issues(engine) == []

    async with engine.begin() as conn:
        await conn.execute(sa.text("ALTER TABLE jobs DROP COLUMN error_message"))
        await conn.execute(sa.text("DROP TABLE exports"))
    issues = await find_schema_issues(engine)
    assert "missing column: jobs.error_message" in issues
    assert "missing table: exports" in issues
    await engine.dispose()


# ── how the app reports it ────────────────────────────────────────────────────

def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_readiness_reports_schema_drift_without_taking_the_service_down():
    schema_check.reset_schema_cache()
    with patch.object(schema_check, "find_schema_issues", AsyncMock(return_value=["missing column: jobs.foo"])):
        async with _client() as c:
            res = await c.get("/health/ready")
    assert res.status_code == 200
    body = res.json()
    assert body["schema"]["status"] == "drift" and body["schema"]["issues"] == ["missing column: jobs.foo"]


@pytest.mark.asyncio
async def test_readiness_reports_ok_when_the_schema_matches():
    schema_check.reset_schema_cache()
    with patch.object(schema_check, "find_schema_issues", AsyncMock(return_value=[])):
        async with _client() as c:
            body = (await c.get("/health/ready")).json()
    assert body["schema"] == {"status": "ok", "issues": []}


@pytest.mark.asyncio
async def test_a_failing_schema_check_is_reported_as_unknown_not_as_drift():
    schema_check.reset_schema_cache()
    with patch.object(schema_check, "find_schema_issues", AsyncMock(side_effect=RuntimeError("no permission"))):
        status = await schema_check.get_schema_status(force=True)
    assert status["status"] == "unknown"


@pytest.mark.asyncio
async def test_the_schema_check_result_is_cached():
    schema_check.reset_schema_cache()
    check = AsyncMock(return_value=[])
    with patch.object(schema_check, "find_schema_issues", check):
        await schema_check.get_schema_status()
        await schema_check.get_schema_status()
        await schema_check.get_schema_status()
    assert check.await_count == 1


@pytest.mark.asyncio
async def test_startup_logs_a_critical_message_when_the_schema_has_drifted(caplog):
    from apps.api.src import main as main_module
    from apps.api.src.core.config import settings

    schema_check.reset_schema_cache()
    with patch.object(main_module, "init_db", AsyncMock()), \
         patch.object(main_module, "run_job_reaper", AsyncMock()), \
         patch.object(main_module, "recover_jobs_after_restart", AsyncMock(return_value=[])), \
         patch.object(schema_check, "find_schema_issues", AsyncMock(return_value=["missing column: jobs.foo"])), \
         patch.object(settings, "JOB_RECOVER_ON_STARTUP", False), caplog.at_level("CRITICAL"):
        async with main_module.lifespan(main_module.app):
            pass
    assert any("jobs.foo" in r.getMessage() and "migration" in r.getMessage().lower() for r in caplog.records)
