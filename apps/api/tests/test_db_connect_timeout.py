"""
A database that is asleep or unreachable must make requests fail in seconds, not hang.

asyncpg's own default connect timeout is 60 s, so without an explicit one every request that
touches the DB waits about a minute while Supabase is paused.
"""
import asyncio
import socket
import time

import pytest
from sqlalchemy import text

from apps.api.src.core.config import settings
from apps.api.src.db.session import build_engine_kwargs, create_engine_and_session


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://u:p@aws-0-eu.pooler.supabase.com:6543/postgres",  # Supabase pooler (NullPool)
        "postgresql+asyncpg://u:p@db.example.com:5432/app",                   # plain Postgres (pooled)
    ],
)
def test_postgres_engines_get_a_short_connect_timeout(url):
    kwargs = build_engine_kwargs(url)
    assert kwargs["connect_args"]["timeout"] == settings.DB_CONNECT_TIMEOUT
    assert settings.DB_CONNECT_TIMEOUT <= 15


def test_sqlite_is_left_alone():
    assert "connect_args" not in build_engine_kwargs("sqlite+aiosqlite:///./x.db")


@pytest.fixture
def silent_server():
    """Accepts TCP connections and never speaks: what a stalled database host looks like."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    yield srv.getsockname()[1]
    srv.close()


async def test_a_stalled_database_fails_fast_instead_of_hanging(silent_server, monkeypatch):
    monkeypatch.setattr(settings, "DB_CONNECT_TIMEOUT", 2)
    engine, _ = create_engine_and_session(f"postgresql+asyncpg://u:p@127.0.0.1:{silent_server}/db")
    t0 = time.monotonic()
    with pytest.raises(Exception):
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    elapsed = time.monotonic() - t0
    await engine.dispose()
    assert elapsed < 10, f"waited {elapsed:.1f}s for a database that never answered"
