import time
from typing import Dict, List
from collections import defaultdict
from threading import Lock
from fastapi import Request, HTTPException, status
from apps.api.src.core.config import settings


class InMemoryRateLimiter:
    """
    Sliding window in-memory rate limiter.
    Guards against brute-force attacks and resource exhaustion on expensive routes.
    """
    def __init__(self, requests_per_minute: int = 60):
        self.requests_per_minute = requests_per_minute
        self.window_seconds = 60.0
        self._requests: Dict[str, List[float]] = defaultdict(list)
        self._lock = Lock()

    def __call__(self, request: Request):
        if not settings.RATE_LIMIT_ENABLED:
            return

        # Identify client by IP or Forwarded header
        client_ip = request.client.host if request.client else "127.0.0.1"
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            client_ip = forwarded.split(",")[0].strip()

        now = time.time()
        cutoff = now - self.window_seconds

        with self._lock:
            # Purge timestamps outside the sliding window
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


# Standard rate limiters
rate_limit_auth = InMemoryRateLimiter(requests_per_minute=30)
rate_limit_expensive = InMemoryRateLimiter(requests_per_minute=20)
rate_limit_render = InMemoryRateLimiter(requests_per_minute=15)

