import uuid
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
settings.ALLOW_MOCK_PAYMENTS = True  # tests use the explicit mock gateway
settings.ALLOW_PLACEHOLDER_AI = True  # older tests exercise the placeholder speech/copilot output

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


@pytest.fixture(autouse=True)
def _hermetic_schema_check():
    """The schema check inspects the app's configured database, which tests replace; default it to 'healthy'."""
    from unittest.mock import AsyncMock, patch
    from apps.api.src.db import schema_check
    schema_check.reset_schema_cache()
    with patch.object(schema_check, "find_schema_issues", AsyncMock(return_value=[])):
        yield
    schema_check.reset_schema_cache()


@pytest.fixture(autouse=True)
def _reset_rate_limiters():
    """Limiter state is process-wide; resetting it keeps tests independent of order and of each other."""
    from apps.api.src.core import rate_limit as rl
    for limiter in (rl.rate_limit_auth, rl.rate_limit_expensive, rl.rate_limit_render):
        limiter.reset()
    rl.login_throttle.reset_all()
    yield


@pytest.fixture(autouse=True)
def _workers_present_by_default():
    """Tests that queue work assume a worker is listening; tests of the no-worker case override _probe."""
    from unittest.mock import AsyncMock, patch
    from apps.api.src.services import worker_presence
    worker_presence.reset_worker_presence_cache()
    with patch.object(worker_presence, "_probe", AsyncMock(return_value=True)):
        yield
    worker_presence.reset_worker_presence_cache()


@pytest.fixture(autouse=True)
def _reset_storage_cache():
    from apps.api.src.services.storage_service import reset_storage_cache
    reset_storage_cache()
    yield
    reset_storage_cache()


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







@pytest_asyncio.fixture
async def make_user():
    """
    Creates a user straight in the test database and returns (auth_headers, login_token, user_id).
    Going through /auth/register and /auth/login would exhaust the in-memory auth rate limiter
    (30 requests/minute) across a full test run.
    """
    from apps.api.src.db.models.user import User
    from apps.api.src.core.security import create_access_token

    async def _make(tag: str = "user", tier: str = "free", password: str = None):
        from apps.api.src.core.security import get_password_hash
        async with TestingSessionLocal() as session:
            user = User(
                email=f"{tag}-{uuid.uuid4().hex[:8]}@example.com",
                # "!" cannot be logged into; pass a password for tests that sign in through /auth/login
                hashed_password=get_password_hash(password) if password else "!",
                full_name=tag,
                tier=tier,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            token = create_access_token({"sub": user.id, "email": user.email})
            return {"Authorization": f"Bearer {token}"}, token, user.id

    return _make
