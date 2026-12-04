"""Infrastructure: cache and rate limiting (private implementation, ST-05)."""

from __future__ import annotations

import asyncio
import copy
import json
import time
from typing import Any

from bt_api_base.core.async_context import AsyncRateLimiter
from bt_api_base.core.dependency_injection import singleton
from bt_api_base.core.interfaces import ICache, IRateLimiter
from bt_api_base.logging_factory import get_logger


@singleton(ICache)  # type: ignore[type-abstract]
class CacheService(ICache):
    """Distributed cache service with Redis support."""

    def __init__(
        self,
        redis_url: str | None = None,
        logger: Any | None = None,
        *,
        key_prefix: str = "bt_api_cache:",
    ) -> None:
        """__init__ method"""
        if not isinstance(key_prefix, str) or not key_prefix.strip():
            raise ValueError("key_prefix must be a non-empty string")
        self.logger = logger or get_logger("cache_service")
        self._key_prefix = key_prefix
        self._redis_client: Any = None
        self._local_cache: dict[str, Any] = {}
        self._local_ttl: dict[str, float] = {}
        self._lock = asyncio.Lock()

        if redis_url:
            self._init_redis(redis_url)

    def _redis_key(self, key: str) -> str:
        return f"{self._key_prefix}{key}"

    def _init_redis(self, redis_url: str) -> None:
        """Initialize Redis client."""
        try:
            import redis.asyncio as redis

            self._redis_client = redis.from_url(redis_url)
            self.logger.info("Redis cache initialized")
        except ImportError:
            self.logger.warning("Redis not available, using local cache only")

    async def get(self, key: str) -> Any | None:
        """Get value by key."""
        if self._redis_client:
            try:
                value = await self._redis_client.get(self._redis_key(key))
                if value:
                    return json.loads(value)
            except Exception as e:
                self.logger.error(f"Redis get error: {e}")

        # Fallback to local cache
        async with self._lock:
            if key in self._local_ttl and time.monotonic() < self._local_ttl[key]:
                return copy.deepcopy(self._local_cache.get(key))
            else:
                self._local_cache.pop(key, None)
                self._local_ttl.pop(key, None)
                return None

    async def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        """Set value with optional TTL (ttl <= 0 expires immediately; ttl is None never expires)."""
        if ttl is not None and ttl <= 0:
            await self.delete(key)
            return

        serialized = json.dumps(value, default=str)

        if self._redis_client:
            rkey = self._redis_key(key)
            try:
                if ttl is not None:
                    await self._redis_client.setex(rkey, ttl, serialized)
                else:
                    await self._redis_client.set(rkey, serialized)
            except Exception as e:
                self.logger.error(f"Redis set error: {e}")

        # Always update local cache as fallback
        async with self._lock:
            self._local_cache[key] = copy.deepcopy(value)
            if ttl is not None:
                self._local_ttl[key] = time.monotonic() + ttl
            else:
                self._local_ttl[key] = float("inf")

    async def delete(self, key: str) -> None:
        """Delete key."""
        if self._redis_client:
            try:
                await self._redis_client.delete(self._redis_key(key))
            except Exception as e:
                self.logger.error(f"Redis delete error: {e}")

        async with self._lock:
            self._local_cache.pop(key, None)
            self._local_ttl.pop(key, None)

    async def clear(self) -> None:
        """Clear only keys owned by this CacheService namespace prefix."""
        if self._redis_client:
            try:
                batch: list[Any] = []
                async for rkey in self._redis_client.scan_iter(match=f"{self._key_prefix}*"):
                    batch.append(rkey)
                    if len(batch) >= 500:
                        await self._redis_client.delete(*batch)
                        batch.clear()
                if batch:
                    await self._redis_client.delete(*batch)
            except Exception as e:
                self.logger.error(f"Redis clear error: {e}")

        async with self._lock:
            self._local_cache.clear()
            self._local_ttl.clear()

    async def aclose(self) -> None:
        """Close underlying Redis connection if initialized."""
        client = self._redis_client
        self._redis_client = None
        if client is None:
            return
        aclose_fn = getattr(client, "aclose", None)
        if callable(aclose_fn):
            await aclose_fn()
            return
        close_fn = getattr(client, "close", None)
        if callable(close_fn):
            res = close_fn()
            if asyncio.iscoroutine(res):
                await res


@singleton(IRateLimiter)  # type: ignore[type-abstract]
class RateLimitService(IRateLimiter):
    """Advanced rate limiting with multiple strategies."""

    def __init__(self, logger: Any | None = None) -> None:
        """__init__ method"""
        self.logger = logger or get_logger("rate_limit_service")
        self._limiters: dict[str, AsyncRateLimiter] = {}
        self._limits: dict[str, dict[str, Any]] = {}
        self._lock = asyncio.Lock()

    def configure_limit(self, resource: str, max_requests: int, time_window: float) -> None:
        """Configure rate limit for a resource."""
        self._limits[resource] = {"max_requests": max_requests, "time_window": time_window}
        self._limiters.pop(resource, None)

    async def acquire(self, resource: str, tokens: int = 1) -> None:
        """Acquire tokens for a resource."""
        if tokens <= 0:
            raise ValueError("tokens must be > 0")

        async with self._lock:
            if resource not in self._limiters:
                if resource in self._limits:
                    limit = self._limits[resource]
                    self._limiters[resource] = AsyncRateLimiter(
                        limit["max_requests"], limit["time_window"]
                    )
                else:
                    # Default limiter
                    self._limiters[resource] = AsyncRateLimiter(10, 1.0)

        limiter = self._limiters[resource]
        for _ in range(tokens):
            await limiter.acquire()

    def get_remaining_tokens(self, resource: str) -> int:
        """Get remaining tokens for a resource without mutating active limiter state."""
        limiter = self._limiters.get(resource)
        if limiter is None:
            configured_limit = self._limits.get(resource)
            if configured_limit is not None:
                return int(configured_limit["max_requests"])
            return 10

        now = time.monotonic()
        active_requests = [
            req_time for req_time in list(limiter.requests) if now - req_time < limiter.time_window
        ]
        remaining: int = int(limiter.max_requests) - len(active_requests)
        return max(0, remaining)

    def get_reset_time(self, resource: str) -> float | None:
        """Get monotonic reset timestamp for a resource."""
        limiter = self._limiters.get(resource)
        if limiter is None:
            return None

        now = time.monotonic()
        active_requests = [
            req_time for req_time in list(limiter.requests) if now - req_time < limiter.time_window
        ]
        if active_requests:
            reset_at: float = float(active_requests[0]) + float(limiter.time_window)
            return reset_at
        return None


__all__ = ["CacheService", "RateLimitService"]
