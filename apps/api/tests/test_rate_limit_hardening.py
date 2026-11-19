"""
Rate limiting must not be bypassable by the client:
  * the client identity comes from the entry our own proxy appended, never from a value the caller can set;
  * failed logins are throttled per account, whatever IP they come from;
  * limiter memory stays bounded however many distinct identities show up.
"""
import time
import uuid
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from httpx import AsyncClient, ASGITransport
from starlette.requests import Request

from apps.api.src.main import app
from apps.api.src.core.config import settings
from apps.api.src.core import rate_limit as rl
from apps.api.src.core.rate_limit import InMemoryRateLimiter, LoginThrottle, get_client_ip


def _request(xff=None, peer="10.0.0.1") -> Request:
    headers = [(b"x-forwarded-for", xff.encode())] if xff is not None else []
    return Request({"type": "http", "method": "POST", "path": "/", "headers": headers, "client": (peer, 5000)})


# ── client identity ───────────────────────────────────────────────────────────

def test_the_client_is_the_entry_added_by_our_proxy_not_the_one_the_caller_supplied():
    with patch.object(settings, "TRUSTED_PROXY_HOPS", 1):
        assert get_client_ip(_request("6.6.6.6, 203.0.113.9")) == "203.0.113.9"
        assert get_client_ip(_request("1.1.1.1, 2.2.2.2, 203.0.113.9")) == "203.0.113.9"
        assert get_client_ip(_request("203.0.113.9")) == "203.0.113.9"


def test_two_trusted_hops_take_the_second_entry_from_the_right():
    with patch.object(settings, "TRUSTED_PROXY_HOPS", 2):
        assert get_client_ip(_request("spoof, 198.51.100.4, 203.0.113.9")) == "198.51.100.4"


def test_without_trusted_proxies_the_header_is_ignored():
    with patch.object(settings, "TRUSTED_PROXY_HOPS", 0):
        assert get_client_ip(_request("6.6.6.6", peer="10.0.0.1")) == "10.0.0.1"


def test_missing_or_malformed_values_fall_back_to_the_connection_address():
    with patch.object(settings, "TRUSTED_PROXY_HOPS", 1):
        assert get_client_ip(_request(None, peer="10.0.0.1")) == "10.0.0.1"
        assert get_client_ip(_request("not-an-ip", peer="10.0.0.1")) == "10.0.0.1"
        assert get_client_ip(_request("", peer="10.0.0.1")) == "10.0.0.1"


def test_rotating_the_spoofable_part_of_the_header_does_not_create_new_buckets():
    limiter = InMemoryRateLimiter(requests_per_minute=3)
    with patch.object(settings, "TRUSTED_PROXY_HOPS", 1), patch.object(settings, "RATE_LIMIT_ENABLED", True):
        for i in range(3):
            limiter(_request(f"203.0.113.{i + 10}, 198.51.100.77"))  # different fake prefix, same real client
        with pytest.raises(HTTPException) as exc:
            limiter(_request("203.0.113.99, 198.51.100.77"))
    assert exc.value.status_code == 429


# ── bounded memory ────────────────────────────────────────────────────────────

def test_limiter_memory_is_bounded_when_many_distinct_clients_appear():
    limiter = InMemoryRateLimiter(requests_per_minute=5, max_keys=100)
    with patch.object(settings, "TRUSTED_PROXY_HOPS", 1), patch.object(settings, "RATE_LIMIT_ENABLED", True):
        for i in range(2000):
            limiter(_request(f"x, 10.{i // 250}.{i % 250}.1"))
    assert len(limiter._requests) <= 100


# ── per-account failed login throttle ─────────────────────────────────────────

def test_login_throttle_blocks_after_repeated_failures_for_that_account_only():
    t = LoginThrottle(max_failures=3, window_seconds=300)
    with patch.object(settings, "RATE_LIMIT_ENABLED", True):
        for _ in range(3):
            t.check("Victim@Example.com")
            t.record_failure("Victim@Example.com")
        with pytest.raises(HTTPException) as exc:
            t.check("victim@example.com")  # same account, different casing
        assert exc.value.status_code == 429 and int(exc.value.headers["Retry-After"]) > 0
        t.check("someone-else@example.com")  # other accounts are unaffected


def test_a_successful_login_clears_the_failure_count():
    t = LoginThrottle(max_failures=3, window_seconds=300)
    with patch.object(settings, "RATE_LIMIT_ENABLED", True):
        t.record_failure("a@example.com"); t.record_failure("a@example.com")
        t.reset("a@example.com")
        t.record_failure("a@example.com"); t.record_failure("a@example.com")
        t.check("a@example.com")  # still allowed: only 2 failures since the reset


def test_login_throttle_expires_and_does_not_keep_raw_emails():
    t = LoginThrottle(max_failures=2, window_seconds=300)
    now = [1000.0]
    with patch.object(settings, "RATE_LIMIT_ENABLED", True), patch.object(rl.time, "time", lambda: now[0]):
        t.record_failure("a@example.com"); t.record_failure("a@example.com")
        with pytest.raises(HTTPException):
            t.check("a@example.com")
        assert all("a@example.com" not in key for key in t._failures)
        now[0] += 301
        t.check("a@example.com")  # window passed


def test_login_throttle_memory_is_bounded():
    t = LoginThrottle(max_failures=3, window_seconds=300, max_keys=50)
    with patch.object(settings, "RATE_LIMIT_ENABLED", True):
        for i in range(500):
            t.record_failure(f"user{i}@example.com")
    assert len(t._failures) <= 50


# ── through the real endpoint ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_password_guessing_against_one_account_is_stopped_even_when_the_ip_changes(make_user):
    password = "correct-horse-battery"
    headers, _, _ = await make_user("victim", password=password)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        email = (await c.get("/api/v1/auth/me", headers=headers)).json()["email"]
        statuses = []
        for i in range(12):
            # a different spoofed prefix every time defeats a first-entry IP limiter
            res = await c.post("/api/v1/auth/login", json={"email": email, "password": f"wrong-{i}-guess"},
                               headers={"X-Forwarded-For": f"203.0.113.{i + 1}, 198.51.100.50"})
            statuses.append(res.status_code)
        assert statuses[:8] == [401] * 8 and 429 in statuses[8:]

        # even the right password is refused while the account is throttled
        locked = await c.post("/api/v1/auth/login", json={"email": email, "password": password},
                              headers={"X-Forwarded-For": "203.0.113.200, 198.51.100.51"})
        assert locked.status_code == 429


@pytest.mark.asyncio
async def test_normal_sign_in_still_works_and_resets_the_failure_count(make_user):
    password = "correct-horse-battery"
    headers, _, _ = await make_user("ok", password=password)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        email = (await c.get("/api/v1/auth/me", headers=headers)).json()["email"]
        for i in range(3):
            assert (await c.post("/api/v1/auth/login", json={"email": email, "password": f"bad-{i}-guess!"})).status_code == 401
        ok = await c.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert ok.status_code == 200 and "access_token" in ok.json()
