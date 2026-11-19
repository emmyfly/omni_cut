"""Startup database failures are explained in plain language without leaking credentials."""
import pytest

from apps.api.src.db.session import describe_db_failure

URL = "postgresql+asyncpg://postgres.abcdefghijklmnop:s3cretPassw0rd@aws-0-eu-west-1.pooler.supabase.com:5432/postgres"


@pytest.mark.parametrize("error,expected", [
    ("(ENOTFOUND) tenant/user postgres.abcdefghijklmnop not found", "paused"),
    ("password authentication failed for user", "credentials"),
    ("[Errno -2] Name or service not known", "could not be resolved"),
    ("connection timed out", "did not answer"),
])
def test_known_failures_get_a_specific_hint(error, expected):
    assert expected in describe_db_failure(Exception(error), URL)


def test_message_contains_host_but_never_credentials():
    msg = describe_db_failure(Exception("something odd"), URL)
    assert "aws-0-eu-west-1.pooler.supabase.com" in msg
    assert "s3cretPassw0rd" not in msg
    assert "abcdefghijklmnop" not in msg
    assert "postgres." not in msg.replace("postgres.<project-ref>", "")


@pytest.mark.asyncio
async def test_startup_logs_diagnosis_and_still_fails(caplog):
    from unittest.mock import patch, AsyncMock
    from apps.api.src import main as main_module

    boom = AsyncMock(side_effect=RuntimeError("(ENOTFOUND) tenant/user postgres.xyz not found"))
    with patch.object(main_module, "init_db", boom), caplog.at_level("CRITICAL"):
        with pytest.raises(RuntimeError):
            async with main_module.lifespan(main_module.app):
                pass
    assert any("Database connection failed" in r.getMessage() for r in caplog.records)
