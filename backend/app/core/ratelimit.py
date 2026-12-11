"""Fixed-window rate limiting backed by Redis.

Policy (ADR-002): login/callback limits *fail closed* (503 when Redis is unavailable); the general
per-IP API limit *fails open* with an error log, so a Redis outage does not take down the API for
already-authenticated users.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.clock import Clock
from app.core.errors import RateLimited, error_json
from app.core.logging import get_logger

log = get_logger("kbt.ratelimit")


class RateLimiterUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    count: int
    limit: int
    retry_after_seconds: int


class RateLimiter:
    def __init__(self, redis: Redis, clock: Clock, *, key_prefix: str = "rl") -> None:
        self._redis = redis
        self._clock = clock
        self._prefix = key_prefix

    async def hit(
        self, bucket: str, identifier: str, *, limit: int, window_seconds: int
    ) -> RateLimitDecision:
        now = self._clock.now().timestamp()
        window = int(now // window_seconds)
        # Identifiers (IPs, session ids) are hashed so raw values are not stored in Redis keys.
        digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:32]
        key = f"{self._prefix}:{bucket}:{digest}:{window}"
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window_seconds + 5)
                count, _ = await pipe.execute()
        except (RedisError, OSError, TimeoutError) as exc:
            raise RateLimiterUnavailable(type(exc).__name__) from exc
        retry_after = int(window_seconds - (now % window_seconds)) + 1
        return RateLimitDecision(
            allowed=int(count) <= limit, count=int(count), limit=limit, retry_after_seconds=retry_after
        )


class IpRateLimitMiddleware:
    """Coarse per-IP limit for ``/api/*``. Fails open (see module docstring)."""

    def __init__(
        self, app: ASGIApp, *, limiter: RateLimiter, limit_per_minute: int, prefix: str = "/api/"
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.limit = limit_per_minute
        self.prefix = prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.prefix):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        ip = client[0] if client else "unknown"
        try:
            decision = await self.limiter.hit("api_ip", ip, limit=self.limit, window_seconds=60)
        except RateLimiterUnavailable as exc:
            log.error("rate_limiter_unavailable_fail_open", error=str(exc))
            await self.app(scope, receive, send)
            return
        if not decision.allowed:
            log.warning("rate_limited", bucket="api_ip", path=scope["path"])
            response = error_json(
                429,
                RateLimited.code,
                RateLimited.message,
                headers={"Retry-After": str(decision.retry_after_seconds)},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
