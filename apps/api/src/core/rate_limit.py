import time
import logging
from typing import Dict, List, Optional
from collections import defaultdict
from threading import Lock
from fastapi import Request, HTTPException, status
from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)


class InMemoryRateLimiter:
    """
    Sliding window in-memory rate limiter.
    Guards against brute-force attacks and resource exhaustion on expensive routes.
    Note: Scope is local to the current process instance.
    """
    def __init__(self, requests_per_minute: int = 60):
        self.requests_per_minute = requests_per_minute
        self.window_seconds = 60.0
        self._requests: Dict[str, List[float]] = defaultdict(list)
        self._lock = Lock()

    def __call__(self, request: Request):
        if not settings.RATE_LIMIT_ENABLED:
            return

        client_ip = request.client.host if request.client else "127.0.0.1"
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            client_ip = forwarded.split(",")[0].strip()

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

        client_id = request.client.host if request.client else "127.0.0.1"
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            client_id = forwarded.split(",")[0].strip()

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


# Standard rate limiters
rate_limit_auth = InMemoryRateLimiter(requests_per_minute=30)
rate_limit_expensive = InMemoryRateLimiter(requests_per_minute=20)
rate_limit_render = InMemoryRateLimiter(requests_per_minute=15)
rate_limit_ai_video = HybridRateLimiter(requests_per_minute=10, prefix="ai_video", fail_closed=True)
