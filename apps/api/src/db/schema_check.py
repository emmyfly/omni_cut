"""
Read-only check that the live database has what the models need.

Startup uses create_all, which only creates missing tables: it never adds a column to an existing one. So when a
model gains a column the live table silently lacks it, and queries fail at runtime. This reports exactly the
differences that break the application:
  * a table or column the models use that the database does not have, and
  * a column that is NOT NULL in the database although the code writes NULLs to it.
Type, index and constraint differences are ignored on purpose: they do not break queries and differ between
databases, so reporting them would only produce false alarms. The check never changes the database.
"""
import logging
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import MetaData, inspect
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

_CACHE_SECONDS = 60.0
_cache: Optional[Dict[str, Any]] = None
_cached_at: float = 0.0


def compare_schema(metadata: MetaData, inspector) -> List[str]:
    """Differences between the models (metadata) and the database (an SQLAlchemy inspector)."""
    existing = set(inspector.get_table_names())
    issues: List[str] = []
    for table in metadata.sorted_tables:
        if table.name not in existing:
            issues.append(f"missing table: {table.name}")
            continue
        db_columns = {c["name"]: c for c in inspector.get_columns(table.name)}
        for column in table.columns:
            db_column = db_columns.get(column.name)
            if db_column is None:
                issues.append(f"missing column: {table.name}.{column.name}")
            elif column.nullable and not column.primary_key and not db_column.get("nullable", True):
                issues.append(
                    f"column {table.name}.{column.name} is NOT NULL in the database but the code writes NULL to it"
                )
    return issues


async def find_schema_issues(engine: Optional[AsyncEngine] = None) -> List[str]:
    from apps.api.src.db.base import Base
    import apps.api.src.db.models  # noqa: F401  (registers every model)

    if engine is None:
        from apps.api.src.db.session import engine as default_engine
        engine = default_engine

    def _inspect(sync_conn) -> List[str]:
        return compare_schema(Base.metadata, inspect(sync_conn))

    async with engine.connect() as conn:
        return await conn.run_sync(_inspect)


def reset_schema_cache() -> None:
    global _cache, _cached_at
    _cache, _cached_at = None, 0.0


async def get_schema_status(force: bool = False) -> Dict[str, Any]:
    """
    {"status": "ok" | "drift" | "unknown", "issues": [...]}. Cached for a minute so readiness probes stay cheap.
    "unknown" means the check itself could not run (for example missing permission); it is not reported as drift.
    """
    global _cache, _cached_at
    now = time.monotonic()
    if not force and _cache is not None and now - _cached_at < _CACHE_SECONDS:
        return _cache
    try:
        issues = await find_schema_issues()
        status = {"status": "drift" if issues else "ok", "issues": issues[:20]}
    except Exception as ex:
        logger.warning(f"Schema check could not run ({type(ex).__name__}): {ex}")
        status = {"status": "unknown", "issues": []}
    _cache, _cached_at = status, now
    return status
