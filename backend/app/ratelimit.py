"""Rate limiting: sliding-window counter, in-memory by default, Redis when REDIS_URL is set."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import Request

from .config import get_settings
from .errors import APIError


class InMemoryLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: float = 60.0) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                retry = int(window - (now - q[0])) + 1
                return False, retry
            q.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


class RedisLimiter:  # pragma: no cover - requires redis
    def __init__(self, url: str) -> None:
        import redis

        self._r = redis.Redis.from_url(url)

    def hit(self, key: str, limit: int, window: float = 60.0) -> tuple[bool, int]:
        bucket = int(time.time() // window)
        k = f"rl:{key}:{bucket}"
        n = self._r.incr(k)
        if n == 1:
            self._r.expire(k, int(window) + 1)
        return (n <= limit, 0 if n <= limit else int(window - time.time() % window) + 1)

    def reset(self) -> None:
        pass


_limiter = None


def get_limiter():
    global _limiter
    if _limiter is None:
        url = get_settings().redis_url
        _limiter = RedisLimiter(url) if url else InMemoryLimiter()
    return _limiter


def _identity(request: Request) -> str:
    auth = request.headers.get("authorization") or request.headers.get("x-llmwatch-key") or ""
    if auth:
        import hashlib

        return hashlib.sha256(auth.encode()).hexdigest()[:24]
    return request.client.host if request.client else "anon"


def rate_limit(scope: str):
    def _dep(request: Request) -> None:
        s = get_settings()
        limit = s.rate_limit_ingest_per_min if scope == "ingest" else s.rate_limit_api_per_min
        ok, retry = get_limiter().hit(f"{scope}:{_identity(request)}", limit)
        if not ok:
            raise APIError(429, "rate_limited", "Too many requests", {"retry_after_seconds": retry}, headers={"Retry-After": str(retry)})

    return _dep
