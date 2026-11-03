import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import StaticPool

from apps.api.src.main import app
from apps.api.src.db.base import Base
from apps.api.src.db.session import get_db
from apps.api.src.core.config import settings

# Force local storage and mock AI for all tests
settings.USE_LOCAL_STORAGE_FALLBACK = True
settings.AI_PROVIDER = "mock"

TEST_DB_URL = "sqlite+aiosqlite:///file:testdb_mem?mode=memory&cache=shared&uri=true"
test_engine = create_async_engine(
    TEST_DB_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    echo=False
)

TestingSessionLocal = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False
)


async def override_get_db():
    async with TestingSessionLocal() as session:
        yield session


app.dependency_overrides[get_db] = override_get_db


@pytest_asyncio.fixture(autouse=True)
async def setup_test_db():
    app.dependency_overrides[get_db] = override_get_db
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    try:
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    finally:
        app.dependency_overrides[get_db] = override_get_db
        await test_engine.dispose()





