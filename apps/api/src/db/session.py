import os
import logging
from urllib.parse import urlsplit
from typing import AsyncGenerator, Dict, Any
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from apps.api.src.core.config import settings
from apps.api.src.db.base import Base

logger = logging.getLogger(__name__)


def normalize_db_url(url: str) -> str:
    # Automatically normalize managed hosting PostgreSQL URLs (e.g. Railway, Render, Supabase)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


def build_engine_kwargs(url: str) -> Dict[str, Any]:
    engine_kwargs: Dict[str, Any] = {
        "echo": settings.DEBUG,
        "future": True,
    }

    # PostgreSQL enterprise connection pooling
    if "pooler" in url.lower() or "supabase" in url.lower():
        from sqlalchemy.pool import NullPool
        engine_kwargs["poolclass"] = NullPool
    elif "postgresql" in url.lower():
        engine_kwargs.update({
            "pool_size": settings.DB_POOL_SIZE,
            "max_overflow": settings.DB_MAX_OVERFLOW,
            "pool_timeout": settings.DB_POOL_TIMEOUT,
            "pool_recycle": settings.DB_POOL_RECYCLE,
            "pool_pre_ping": settings.DB_POOL_PRE_PING,
        })
    elif "sqlite" in url.lower():
        # SQLite pre-ping connection liveness check
        engine_kwargs["pool_pre_ping"] = settings.DB_POOL_PRE_PING
    if "asyncpg" in url.lower():
        # Fail in seconds when the database is asleep or unreachable, instead of asyncpg's 60 s default.
        engine_kwargs["connect_args"] = {"timeout": settings.DB_CONNECT_TIMEOUT}
    return engine_kwargs


def create_engine_and_session(db_url: str = None):
    url = normalize_db_url(db_url or os.getenv("DATABASE_URL", settings.DATABASE_URL))
    engine_kwargs = build_engine_kwargs(url)

    engine = create_async_engine(url, **engine_kwargs)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False
    )
    return engine, session_factory


engine, AsyncSessionLocal = create_engine_and_session()


def describe_db_failure(exc: BaseException, db_url: str = None) -> str:
    """
    Human-readable diagnosis for a failed database connection. Mentions only the host
    (never the user, password or project reference) so it is safe to log.
    """
    url = db_url or os.getenv("DATABASE_URL", settings.DATABASE_URL)
    try:
        host = urlsplit(url.replace("+asyncpg", "", 1)).hostname or "unknown host"
    except Exception:
        host = "unknown host"
    detail = f"{type(exc).__name__}: {exc}".lower()

    if "tenant/user" in detail or "enotfound" in detail:
        hint = (
            "The pooler does not recognise the project or user. Check that the Supabase project is not "
            "paused (restore it in the dashboard), that the pooler host matches the project's region, "
            "and that the username is in the form postgres.<project-ref>."
        )
    elif "password authentication failed" in detail or "invalid password" in detail:
        hint = "The database rejected the credentials. Check the password in DATABASE_URL."
    elif "name or service not known" in detail or "could not translate host" in detail or "getaddrinfo" in detail:
        hint = "The database host name could not be resolved. Check the host in DATABASE_URL."
    elif "timeout" in detail or "timed out" in detail or "connection refused" in detail:
        hint = "The database host did not answer. Check that it is running and reachable from this service."
    elif "ssl" in detail:
        hint = "The TLS handshake failed. Check the SSL settings for this database."
    else:
        hint = "See the underlying error below."
    return f"Database connection failed (host: {host}). {hint}"


async def init_db() -> None:
    """Initialize database tables for development."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
