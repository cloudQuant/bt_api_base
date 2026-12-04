""".

、， glob 。
 HTTP 。
"""

from __future__ import annotations

import asyncio
import contextlib  # noqa: F401 - retained implicit module attribute
import fnmatch
import math
import threading
import time
from collections import OrderedDict as _OrderedDict, deque
from dataclasses import dataclass
from enum import StrEnum, unique
from typing import Any, Literal

_DEFAULT_MAX_IP_BUCKETS = 4096

__all__ = [
    "RateLimitType",
    "RateLimitScope",
    "RateLimitRule",
    "SlidingWindowLimiter",
    "FixedWindowLimiter",
    "RateLimiter",
]


@unique
class RateLimitType(StrEnum):
    """Class RateLimitType"""

    SLIDING_WINDOW = "sliding_window"
    FIXED_WINDOW = "fixed_window"
    TOKEN_BUCKET = "token_bucket"


@unique
class RateLimitScope(StrEnum):
    """Class RateLimitScope"""

    GLOBAL = "global"
    ENDPOINT = "endpoint"
    IP = "ip"


@dataclass
class RateLimitRule:
    """."""

    name: str
    type: RateLimitType
    interval: int  # （）
    limit: int  #
    scope: RateLimitScope = RateLimitScope.GLOBAL
    endpoint: str | None = None  # （ glob）
    weight_map: dict[str, int] | None = None  # {method_or_key: weight}
    weight: int = 1  #

    def match(self, method: str, path: str) -> bool:
        """Whether this rule applies to the call (scope + endpoint glob).

        ``RateLimitScope.IP`` rules apply to every call; the bucket is selected
        per client address by :meth:`RateLimiter.acquire` (``client_ip``).
        """
        if self.scope in (RateLimitScope.GLOBAL, RateLimitScope.IP):
            return True
        if self.scope == RateLimitScope.ENDPOINT and self.endpoint:
            return fnmatch.fnmatch(path, self.endpoint)
        return False

    def get_weight(self, method: str, path: str) -> int:
        """."""
        if self.weight_map:
            key = f"{method} {path}"
            if key in self.weight_map:
                return self.weight_map[key]
            if method in self.weight_map:
                return self.weight_map[method]
        return self.weight


def _validate_limiter_bounds(interval: float, limit: int) -> None:
    if (
        isinstance(interval, bool)
        or not isinstance(interval, (int, float))
        or not math.isfinite(interval)
        or interval <= 0
    ):
        raise ValueError("interval and limit must be > 0")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("interval and limit must be > 0")


def _validate_weight(weight: int) -> int:
    if isinstance(weight, bool) or not isinstance(weight, int) or weight <= 0:
        raise ValueError("weight must be a positive integer")
    return weight


class SlidingWindowLimiter:
    """."""

    def __init__(self, interval: int, limit: int) -> None:
        """__init__ method"""
        _validate_limiter_bounds(interval, limit)
        self.interval = interval
        self.limit = limit
        self._requests: deque[tuple[float, int]] = deque()
        self._lock = threading.Lock()

    def _prune_expired_locked(self, now: float) -> None:
        cutoff = now - self.interval
        while self._requests and self._requests[0][0] < cutoff:
            self._requests.popleft()

    def acquire(self, weight: int = 1) -> bool:
        """acquire method"""
        _validate_weight(weight)
        with self._lock:
            now = time.time()
            self._prune_expired_locked(now)
            current_weight = sum(w for _, w in self._requests)
            if current_weight + weight <= self.limit:
                self._requests.append((now, weight))
                return True
            return False

    def release(self, weight: int = 1) -> None:
        """release method"""
        with self._lock:
            now = time.time()
            self._prune_expired_locked(now)
            if self._requests and self._requests[-1][1] == weight:
                self._requests.pop()

    def wait_time(self, weight: int = 1) -> float:
        """Return seconds until ``weight`` fits in the sliding window."""
        _validate_weight(weight)
        with self._lock:
            now = time.time()
            self._prune_expired_locked(now)
            current_weight = sum(w for _, w in self._requests)
            if current_weight + weight <= self.limit:
                return 0.0
            if weight > self.limit:
                return float(self.interval)
            freed = 0
            for req_ts, req_weight in self._requests:
                freed += req_weight
                if current_weight - freed + weight <= self.limit:
                    return max(0.0, req_ts + self.interval - now)
            return float(self.interval)

    @property
    def current_usage(self) -> int:
        """current_usage method"""
        with self._lock:
            now = time.time()
            self._prune_expired_locked(now)
            return sum(w for _, w in self._requests)


class FixedWindowLimiter:
    """."""

    def __init__(self, interval: int, limit: int) -> None:
        """__init__ method"""
        _validate_limiter_bounds(interval, limit)
        self.interval = interval
        self.limit = limit
        self._window_start = 0.0
        self._window_count = 0
        self._lock = threading.Lock()

    def acquire(self, weight: int = 1) -> bool:
        """acquire method"""
        _validate_weight(weight)
        with self._lock:
            now = time.time()
            window_start = int(now // self.interval) * self.interval

            if window_start != self._window_start:
                self._window_start = window_start
                self._window_count = 0

            if self._window_count + weight <= self.limit:
                self._window_count += weight
                return True
            return False

    def release(self, weight: int = 1) -> None:
        """release method"""
        with self._lock:
            self._window_count = max(0, self._window_count - weight)

    def wait_time(self, weight: int = 1) -> float:
        """Return seconds until ``weight`` fits in the fixed window."""
        _validate_weight(weight)
        with self._lock:
            now = time.time()
            window_start = int(now // self.interval) * self.interval
            if window_start != self._window_start:
                return 0.0
            if self._window_count + weight <= self.limit:
                return 0.0
            window_end = self._window_start + self.interval
            return max(0.0, window_end - now)

    @property
    def current_usage(self) -> int:
        """current_usage method"""
        with self._lock:
            now = time.time()
            window_start = int(now // self.interval) * self.interval
            if window_start != self._window_start:
                return 0
            return self._window_count


class TokenBucketLimiter:
    """Token bucket: ``limit`` capacity refilled continuously at ``limit/interval``.

    QA-04: ``RateLimitType.TOKEN_BUCKET`` was accepted in configuration but
    never produced a limiter, so such rules silently allowed every request.
    """

    def __init__(self, interval: float, limit: int) -> None:
        """__init__ method"""
        _validate_limiter_bounds(interval, limit)
        self.interval = float(interval)
        self.limit = int(limit)
        self._tokens = float(limit)
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last
        if elapsed > 0:
            self._tokens = min(
                float(self.limit), self._tokens + elapsed * self.limit / self.interval
            )
            self._last = now

    def acquire(self, weight: int = 1) -> bool:
        """acquire method"""
        with self._lock:
            self._refill()
            if self._tokens >= weight:
                self._tokens -= weight
                return True
            return False

    def release(self, weight: int = 1) -> None:
        """release method"""
        with self._lock:
            self._tokens = min(float(self.limit), self._tokens + weight)

    def wait_time(self, weight: int = 1) -> float:
        """wait_time method"""
        with self._lock:
            self._refill()
            missing = weight - self._tokens
            if missing <= 0:
                return 0.0
            return missing / (self.limit / self.interval)

    @property
    def current_usage(self) -> int:
        """current_usage method"""
        with self._lock:
            self._refill()
            return int(math.ceil(self.limit - self._tokens))


class RateLimiter:
    """.

    ::

        rules = [
            RateLimitRule(name="global", type=RateLimitType.SLIDING_WINDOW,
                          interval=60, limit=1200, scope=RateLimitScope.GLOBAL),
            RateLimitRule(name="order", type=RateLimitType.FIXED_WINDOW,
                          interval=1, limit=100, scope=RateLimitScope.ENDPOINT,
                          endpoint="/api/v3/order*",
                          weight_map={"POST": 10, "DELETE": 5, "GET": 1}),
        ]
        limiter = RateLimiter(rules)

        #
        if limiter.acquire("POST", "/api/v3/order"):
            #
            ...
        else:
            limiter.wait_and_acquire("POST", "/api/v3/order")

        #
        await limiter.async_acquire("POST", "/api/v3/order")

        # （）
        with limiter:
            #
            ...
    """

    def __init__(
        self,
        rules: list[RateLimitRule] | None = None,
        *,
        max_ip_buckets: int = _DEFAULT_MAX_IP_BUCKETS,
    ) -> None:
        """__init__ method

        Every rule must map to a limiter. An unsupported ``RateLimitType`` is a
        configuration error and is rejected here instead of being skipped
        silently (QA-04). IP-scoped rules get one bucket per client address,
        created lazily under ``("name", ip)`` with bounded LRU eviction.
        """
        if isinstance(max_ip_buckets, bool) or not isinstance(max_ip_buckets, int) or max_ip_buckets <= 0:
            raise ValueError("max_ip_buckets must be a positive integer")
        self.rules = rules or []
        self._limiters: dict[Any, Any] = {}
        self._ip_bucket_order: _OrderedDict[Any, None] = _OrderedDict()
        self._max_ip_buckets = max_ip_buckets
        self._lock = threading.Lock()

        for rule in self.rules:
            if rule.scope == RateLimitScope.IP:
                # Validated eagerly so a bad type still fails at construction;
                # the per-address buckets themselves are created on first use.
                self._new_limiter(rule)
                continue
            self._limiters[rule.name] = self._new_limiter(rule)

    def _get_matched_rules(self, method: str, path: str) -> list[RateLimitRule]:
        return [rule for rule in self.rules if rule.match(method, path)]

    def _bucket_key(self, rule: RateLimitRule, client_ip: str | None) -> Any:
        if rule.scope == RateLimitScope.IP:
            return (rule.name, client_ip or "unknown")
        return rule.name

    def _get_limiter(self, rule: RateLimitRule, client_ip: str | None) -> Any:
        """Return the limiter for ``rule`` (and ``client_ip`` for IP rules)."""
        key = self._bucket_key(rule, client_ip)
        limiter = self._limiters.get(key)
        if rule.scope == RateLimitScope.IP:
            if limiter is not None:
                if key in self._ip_bucket_order:
                    self._ip_bucket_order.move_to_end(key)
                return limiter
            while len(self._ip_bucket_order) >= self._max_ip_buckets:
                evicted_key, _ = self._ip_bucket_order.popitem(last=False)
                self._limiters.pop(evicted_key, None)
            limiter = self._new_limiter(rule)
            self._limiters[key] = limiter
            self._ip_bucket_order[key] = None
        return limiter

    @staticmethod
    def _new_limiter(rule: RateLimitRule) -> Any:
        if rule.type == RateLimitType.SLIDING_WINDOW:
            return SlidingWindowLimiter(rule.interval, rule.limit)
        if rule.type == RateLimitType.FIXED_WINDOW:
            return FixedWindowLimiter(rule.interval, rule.limit)
        if rule.type == RateLimitType.TOKEN_BUCKET:
            return TokenBucketLimiter(rule.interval, rule.limit)
        raise ValueError(f"unsupported rate limit type {rule.type!r} for rule {rule.name!r}")

    def _get_max_wait_time(
        self,
        method: str,
        path: str,
        client_ip: str | None = None,
        weight: int = 1,
    ) -> float:
        _validate_weight(weight)
        matched = self._get_matched_rules(method, path)
        if not matched:
            return 0.0
        pairs: list[tuple[Any, int]] = []
        with self._lock:
            for rule in matched:
                limiter = self._get_limiter(rule, client_ip)
                if limiter is not None:
                    pairs.append((limiter, rule.get_weight(method, path) * weight))
        max_wait = 0.0
        for limiter, request_weight in pairs:
            max_wait = max(max_wait, limiter.wait_time(request_weight))
        return max_wait

    def __enter__(self) -> RateLimiter:
        """（）."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> Literal[False]:
        """."""
        return False

    def acquire(
        self,
        method: str = "",
        path: str = "",
        weight: int = 1,
        client_ip: str | None = None,
    ) -> bool:
        """Try to acquire ``weight`` on every matching rule.

        ``client_ip`` selects the bucket for ``RateLimitScope.IP`` rules; when
        it is omitted all such calls share the ``"unknown"`` bucket.
        """
        _validate_weight(weight)
        if not self.rules:
            return True

        matched_rules = self._get_matched_rules(method, path)
        if not matched_rules:
            return True

        with self._lock:
            acquired_limiters: list[tuple[Any, int]] = []
            for rule in matched_rules:
                limiter = self._get_limiter(rule, client_ip)
                if limiter is None:
                    continue
                request_weight = rule.get_weight(method, path) * weight
                if limiter.acquire(request_weight):
                    acquired_limiters.append((limiter, request_weight))
                    continue
                for acquired_limiter, acquired_weight in reversed(acquired_limiters):
                    release = getattr(acquired_limiter, "release", None)
                    if release is not None:
                        release(acquired_weight)
                return False
            return True

    def wait_and_acquire(
        self,
        method: str = "",
        path: str = "",
        weight: int = 1,
        timeout: float | None = None,
        client_ip: str | None = None,
    ) -> bool:
        """."""
        _validate_weight(weight)
        start = time.monotonic()
        while True:
            if self.acquire(method, path, weight, client_ip=client_ip):
                return True
            wait_interval = self._get_max_wait_time(method, path, client_ip, weight=weight)
            effective_wait = wait_interval if wait_interval > 0 else 0.05
            if timeout is not None and (time.monotonic() - start + effective_wait) > timeout:
                return False
            time.sleep(min(effective_wait, 1.0))

    async def async_acquire(
        self,
        method: str = "",
        path: str = "",
        weight: int = 1,
        timeout: float | None = None,
        client_ip: str | None = None,
    ) -> bool:
        """（）."""
        _validate_weight(weight)
        start = time.monotonic()
        while True:
            if self.acquire(method, path, weight, client_ip=client_ip):
                return True
            wait_interval = self._get_max_wait_time(method, path, client_ip, weight=weight)
            effective_wait = wait_interval if wait_interval > 0 else 0.05
            if timeout is not None and (time.monotonic() - start + effective_wait) > timeout:
                return False
            await asyncio.sleep(effective_wait)

    def get_status(self) -> dict[str, dict]:
        """（）."""
        rule_by_name = {r.name: r for r in self.rules}
        with self._lock:
            snapshot = list(self._limiters.items())
        status = {}
        for key, limiter in snapshot:
            name = key if isinstance(key, str) else f"{key[0]}/{key[1]}"
            rule_name = key if isinstance(key, str) else key[0]
            rule = rule_by_name.get(rule_name)
            if rule is None:
                continue
            status[name] = {
                "type": rule.type.value,
                "limit": rule.limit,
                "interval": rule.interval,
                "current": limiter.current_usage,
            }
        return status
