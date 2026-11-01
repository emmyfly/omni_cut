import os
import logging
from typing import AsyncGenerator
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from apps.api.src.core.config import settings
from apps.api.src.db.base import Base

logger = logging.getLogger(__name__)


def create_engine_and_session(db_url: str = None):
    url = db_url or os.getenv("DATABASE_URL", settings.DATABASE_URL)
    engine = create_async_engine(
        url,
        echo=False,
        future=True
    )
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False
    )
    return engine, session_factory


engine, AsyncSessionLocal = create_engine_and_session()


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
