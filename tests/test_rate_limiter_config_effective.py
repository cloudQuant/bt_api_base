"""Regression tests for QA-04: rate limit configuration must actually take effect."""

from __future__ import annotations

import pytest

from bt_api_base.rate_limiter import (
    RateLimiter,
    RateLimitRule,
    RateLimitScope,
    RateLimitType,
    TokenBucketLimiter,
)


def test_token_bucket_rule_limits_the_second_request() -> None:
    rule = RateLimitRule(
        name="tb",
        type=RateLimitType.TOKEN_BUCKET,
        interval=60,
        limit=1,
        scope=RateLimitScope.GLOBAL,
    )
    limiter = RateLimiter([rule])
    assert limiter.acquire("GET", "/api/x") is True
    assert limiter.acquire("GET", "/api/x") is False, "limit=1 must refuse the second request"


def test_ip_scoped_token_buckets_are_independent_per_client() -> None:
    rule = RateLimitRule(
        name="per_ip",
        type=RateLimitType.TOKEN_BUCKET,
        interval=60,
        limit=1,
        scope=RateLimitScope.IP,
    )
    limiter = RateLimiter([rule])
    assert limiter.acquire("GET", "/x", client_ip="1.1.1.1") is True
    assert limiter.acquire("GET", "/x", client_ip="1.1.1.1") is False
    assert limiter.acquire("GET", "/x", client_ip="2.2.2.2") is True, "other IP has its own bucket"
    # Calls without an address share the "unknown" bucket.
    assert limiter.acquire("GET", "/x") is True
    assert limiter.acquire("GET", "/x") is False


def test_ip_scoped_fixed_window_rule_is_partitioned_too() -> None:
    rule = RateLimitRule(
        name="fw_ip", type=RateLimitType.FIXED_WINDOW, interval=60, limit=1, scope=RateLimitScope.IP
    )
    limiter = RateLimiter([rule])
    # A non-token-bucket IP rule is created lazily like the token bucket one.
    assert limiter.acquire("GET", "/x", client_ip="a") is True
    assert limiter.acquire("GET", "/x", client_ip="a") is False
    assert limiter.acquire("GET", "/x", client_ip="b") is True


def test_unsupported_rule_type_is_rejected_at_construction() -> None:
    # The public enum rejects unknown values when the rule is built, so a
    # silently-skipped rule can no longer be expressed through configuration.
    with pytest.raises(ValueError):
        RateLimitType("bogus")  # type: ignore[arg-type]
    # Defensive path: a rule carrying a non-enum type is refused by RateLimiter.
    rule = RateLimitRule(name="bad", type="bogus", interval=1, limit=1)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="unsupported rate limit type"):
        RateLimiter([rule])


def test_token_bucket_refills_over_time() -> None:
    bucket = TokenBucketLimiter(interval=0.2, limit=2)
    assert bucket.acquire(2) is True
    assert bucket.acquire(1) is False
    assert bucket.wait_time(1) > 0
    import time

    time.sleep(0.12)
    assert bucket.acquire(1) is True


def test_existing_window_rules_still_enforce_limit_one() -> None:
    for kind in (RateLimitType.SLIDING_WINDOW, RateLimitType.FIXED_WINDOW):
        rule = RateLimitRule(name=kind.value, type=kind, interval=60, limit=1)
        limiter = RateLimiter([rule])
        assert limiter.acquire("GET", "/x") is True
        assert limiter.acquire("GET", "/x") is False


def test_status_reports_ip_buckets_per_address() -> None:
    rule = RateLimitRule(
        name="ip", type=RateLimitType.TOKEN_BUCKET, interval=60, limit=5, scope=RateLimitScope.IP
    )
    limiter = RateLimiter([rule])
    limiter.acquire("GET", "/x", client_ip="9.9.9.9")
    status = limiter.get_status()
    assert "ip/9.9.9.9" in status
    assert status["ip/9.9.9.9"]["current"] == 1
