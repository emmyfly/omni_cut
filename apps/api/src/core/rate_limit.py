import hashlib
import ipaddress
import time
import logging
from typing import Dict, List, Optional
from collections import defaultdict
from threading import Lock
from fastapi import Request, HTTPException, status
from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)


def get_client_ip(request: Request) -> str:
    """
    The address to rate-limit by.

    X-Forwarded-For is a list that every proxy appends to, so its left side is whatever the caller sent. Only
    the entries added by our own proxies are trustworthy: with TRUSTED_PROXY_HOPS = N, the client is the Nth
    entry from the right. With 0 the header is ignored and the connection address is used.
    """
    peer = request.client.host if request.client else "127.0.0.1"
    hops = settings.TRUSTED_PROXY_HOPS
    if hops <= 0:
        return peer
    header = request.headers.get("x-forwarded-for")
    if not header:
        return peer
    parts = [p.strip() for p in header.split(",") if p.strip()]
    if not parts:
        return peer
    candidate = parts[max(0, len(parts) - hops)]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return peer


def _evict(store: Dict[str, List[float]], cutoff: float, max_keys: int) -> None:
    """Keeps a per-key timestamp store bounded: drop expired keys first, then the least recently active."""
    if len(store) <= max_keys:
        return
    for key in [k for k, v in store.items() if not v or v[-1] <= cutoff]:
        del store[key]
    if len(store) > max_keys:
        target = int(max_keys * 0.9)  # trim below the cap so this does not run on every request
        for key in sorted(store, key=lambda k: store[k][-1])[: len(store) - target]:
            del store[key]


class InMemoryRateLimiter:
    """
    Sliding window in-memory rate limiter.
    Guards against brute-force attacks and resource exhaustion on expensive routes.
    Note: Scope is local to the current process instance.
    """
    def __init__(self, requests_per_minute: int = 60, max_keys: int = 10000):
        self.requests_per_minute = requests_per_minute
        self.max_keys = max_keys
        self.window_seconds = 60.0
        self._requests: Dict[str, List[float]] = defaultdict(list)
        self._lock = Lock()

    def reset(self) -> None:
        with self._lock:
            self._requests.clear()

    def __call__(self, request: Request):
        if not settings.RATE_LIMIT_ENABLED:
            return

        client_ip = get_client_ip(request)

        now = time.time()
        cutoff = now - self.window_seconds

        with self._lock:
            timestamps = [t for t in self._requests[client_ip] if t > cutoff]
            if len(timestamps) >= self.requests_per_minute:
                retry_after = int(self.window_seconds - (now - timestamps[0])) + 1
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Rate limit exceeded. Maximum {self.requests_per_minute} requests per minute. Try again in {retry_after} seconds.",
                    headers={"Retry-After": str(max(1, retry_after))}
                )
            timestamps.append(now)
            self._requests[client_ip] = timestamps
            _evict(self._requests, cutoff, self.max_keys)


class HybridRateLimiter:
    """
    Production-grade rate limiter that uses distributed Redis sliding window.
    When fail_closed=True (e.g. for expensive AI generation endpoints), if Redis is
    unreachable or fails, it strictly rejects requests with HTTP 503 rather than
    falling back to an in-memory counter, preventing bypass of distributed limits
    in multi-process or multi-instance environments.
    When fail_closed=False (e.g. lightweight endpoints), it falls back gracefully
    to an in-memory sliding window.
    """
    def __init__(self, requests_per_minute: int = 10, prefix: str = "rate_limit", fail_closed: bool = False):
        self.requests_per_minute = requests_per_minute
        self.window_seconds = 60.0
        self.prefix = prefix
        self.fail_closed = fail_closed
        self._in_memory = InMemoryRateLimiter(requests_per_minute=requests_per_minute)
        self._redis_client = None
        self._redis_tested = False

    def reset(self):
        """Reset cached client and memory counters for deterministic testing."""
        self._redis_client = None
        self._redis_tested = False
        self._in_memory = InMemoryRateLimiter(requests_per_minute=self.requests_per_minute)

    def _get_redis(self):
        if not self._redis_tested:
            self._redis_tested = True
            try:
                import redis
                client = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=0.5, socket_connect_timeout=0.5)
                client.ping()
                self._redis_client = client
                logger.info("HybridRateLimiter connected to distributed Redis broker.")
            except Exception as e:
                logger.warning("Redis broker unavailable (%s). fail_closed=%s", e, self.fail_closed)
                self._redis_client = None
        return self._redis_client

    def __call__(self, request: Request):
        if not settings.RATE_LIMIT_ENABLED:
            return

        client_id = get_client_ip(request)

        r = self._get_redis()
        if r is not None:
            now = time.time()
            cutoff = now - self.window_seconds
            key = f"{self.prefix}:{client_id}"
            try:
                pipe = r.pipeline()
                pipe.zremrangebyscore(key, 0, cutoff)
                pipe.zcard(key)
                pipe.zadd(key, {str(now): now})
                pipe.expire(key, int(self.window_seconds) + 5)
                results = pipe.execute()
                current_count = results[1]
                if current_count >= self.requests_per_minute:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"Rate limit exceeded. Maximum {self.requests_per_minute} requests per minute.",
                        headers={"Retry-After": "60"}
                    )
                return
            except HTTPException:
                raise
            except Exception as exc:
                if self.fail_closed:
                    logger.error(
                        "Distributed Redis rate limiter failed during request evaluation (%s). Rejecting request to prevent distributed limit bypass.",
                        exc
                    )
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Rate limiting service encountered an error. Request rejected to prevent distributed limit bypass.",
                        headers={"Retry-After": "30"}
                    )
                logger.warning("Redis rate limiter call failed (%s). Falling back to in-memory limiter.", exc)
        else:
            if self.fail_closed:
                logger.error(
                    "Distributed rate limiter required for '%s' but Redis is unavailable. Rejecting request to prevent distributed limit bypass.",
                    self.prefix
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Rate limiting service is temporarily unavailable. Request rejected to prevent distributed limit bypass.",
                    headers={"Retry-After": "30"}
                )

        # Fallback to in-memory rate limiting only when fail_closed=False
        self._in_memory(request)


class LoginThrottle:
    """
    Limits failed sign-ins per account, whatever address they come from. This is what stops password
    guessing: an IP-based limit can be rotated around, an account cannot be. A successful sign-in clears the
    count. Emails are stored only as hashes. State is per process (the API runs a single worker).

    Trade-off: someone can deliberately fail logins to lock a victim out for up to `window_seconds`. The
    window is kept short, and only failures count.
    """
    def __init__(self, max_failures: int = 8, window_seconds: float = 300.0, max_keys: int = 10000):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._failures: Dict[str, List[float]] = {}
        self._lock = Lock()

    @staticmethod
    def _key(email: str) -> str:
        return hashlib.sha256((email or "").strip().lower().encode("utf-8")).hexdigest()[:32]

    def reset_all(self) -> None:
        with self._lock:
            self._failures.clear()

    def check(self, email: str) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        now = time.time()
        with self._lock:
            recent = [t for t in self._failures.get(self._key(email), []) if t > now - self.window_seconds]
            if len(recent) >= self.max_failures:
                retry_after = max(1, int(self.window_seconds - (now - recent[0])) + 1)
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many failed sign-in attempts. Try again in {retry_after} seconds.",
                    headers={"Retry-After": str(retry_after)},
                )

    def record_failure(self, email: str) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        now = time.time()
        key = self._key(email)
        with self._lock:
            self._failures[key] = [t for t in self._failures.get(key, []) if t > now - self.window_seconds] + [now]
            _evict(self._failures, now - self.window_seconds, self.max_keys)

    def reset(self, email: str) -> None:
        with self._lock:
            self._failures.pop(self._key(email), None)


# Standard rate limiters
login_throttle = LoginThrottle()
rate_limit_auth = InMemoryRateLimiter(requests_per_minute=30)
rate_limit_expensive = InMemoryRateLimiter(requests_per_minute=20)
rate_limit_render = InMemoryRateLimiter(requests_per_minute=15)
rate_limit_ai_video = HybridRateLimiter(requests_per_minute=10, prefix="ai_video", fail_closed=True)
