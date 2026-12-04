"""Regression tests for OCR-03: RateLimiter IP bucket thread-safety, FixedWindow expiry, and bounds validation."""

from __future__ import annotations

import threading

import pytest

from bt_api_base.rate_limiter import (
    FixedWindowLimiter,
    RateLimiter,
    RateLimitRule,
    RateLimitScope,
    RateLimitType,
    SlidingWindowLimiter,
    TokenBucketLimiter,
)


def test_ocr03_window_and_bucket_limiters_reject_invalid_bounds_and_weights() -> None:
    for cls in (SlidingWindowLimiter, FixedWindowLimiter, TokenBucketLimiter):
        for interval, limit in (
            (0, 10),
            (-1, 10),
            (True, 10),
            (float("nan"), 10),
            (1, 0),
            (1, -5),
            (1, False),
        ):
            with pytest.raises(ValueError):
                cls(interval, limit)  # type: ignore[arg-type]

    limiter = RateLimiter(
        [RateLimitRule(name="g", type=RateLimitType.SLIDING_WINDOW, interval=10, limit=5)]
    )
    for bad_weight in (0, -1, True):
        with pytest.raises(ValueError):
            limiter.acquire("GET", "/x", weight=bad_weight)  # type: ignore[arg-type]


def test_ocr03_fixed_window_current_usage_resets_after_window_expires(monkeypatch) -> None:
    import bt_api_base.rate_limiter as rl_mod

    clock = {"t": 100.2}
    monkeypatch.setattr(rl_mod.time, "time", lambda: clock["t"])

    fw = FixedWindowLimiter(interval=10, limit=5)
    assert fw.acquire(3) is True
    assert fw.current_usage == 3

    # Advance into next fixed window without calling acquire()
    clock["t"] = 115.0
    assert fw.current_usage == 0


def test_ocr03_concurrent_ip_bucket_eviction_wait_and_status_are_thread_safe() -> None:
    limiter = RateLimiter(
        [
            RateLimitRule(
                name="ip_rule",
                type=RateLimitType.TOKEN_BUCKET,
                interval=60,
                limit=1,
                scope=RateLimitScope.IP,
            )
        ],
        max_ip_buckets=8,
    )
    errors: list[BaseException] = []

    def worker(tid: int) -> None:
        try:
            for idx in range(60):
                ip = f"10.0.{tid}.{idx % 16}"
                limiter.wait_and_acquire("GET", "/ping", timeout=0.001, client_ip=ip)
                _ = limiter.get_status()
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert errors == []
    assert len(limiter._ip_bucket_order) <= 8
