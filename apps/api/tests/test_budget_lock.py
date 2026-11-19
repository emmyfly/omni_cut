"""
The AI video budget/quota check must run under its lock. The lock call used to sit in `try/except: pass` so that
SQLite (which has no advisory locks) kept working, but on PostgreSQL a lock that failed was swallowed as well:
the budget check then ran unlocked, concurrent requests could overspend the pilot budget, and the failed
statement had aborted the transaction anyway.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest

from apps.api.src.services import ai_video_service as svc


def _session(dialect: str, execute=None):
    session = MagicMock()
    session.get_bind.return_value.dialect.name = dialect
    session.execute = execute or AsyncMock()
    return session


@pytest.mark.asyncio
async def test_on_postgresql_a_failing_lock_is_an_error_not_silently_skipped():
    session = _session("postgresql", AsyncMock(side_effect=RuntimeError("could not obtain lock")))
    with pytest.raises(RuntimeError, match="could not obtain lock"):
        await svc._lock_pilot_budget(session, "user-1")


@pytest.mark.asyncio
async def test_on_postgresql_the_advisory_lock_and_the_user_row_lock_are_taken():
    session = _session("postgresql")
    await svc._lock_pilot_budget(session, "user-1")
    statements = [str(call.args[0]) for call in session.execute.await_args_list]
    assert any("pg_advisory_xact_lock" in s for s in statements)
    assert any("FOR UPDATE" in s.upper() for s in statements)


@pytest.mark.asyncio
async def test_sqlite_has_no_such_locks_so_nothing_is_attempted():
    session = _session("sqlite")
    await svc._lock_pilot_budget(session, "user-1")
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_retry_path_takes_only_the_advisory_lock():
    session = _session("postgresql")
    await svc._lock_pilot_budget(session, "user-1", lock_user_row=False)
    statements = [str(call.args[0]) for call in session.execute.await_args_list]
    assert len(statements) == 1 and "pg_advisory_xact_lock" in statements[0]
