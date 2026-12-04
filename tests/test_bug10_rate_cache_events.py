"""Regression tests for BUG-10: weighted rate-limiter wait_time, CacheService ttl<=0, RateLimitService & EventService drain."""

from __future__ import annotations

import asyncio

import pytest

from bt_api_base.core.services import CacheService, EventService, RateLimitService
from bt_api_base.rate_limiter import (
    RateLimiter,
    RateLimitRule,
    RateLimitScope,
    RateLimitType,
)


def test_bug10_rate_limiter_wait_time_accounts_for_endpoint_and_call_weight(monkeypatch) -> None:
    import bt_api_base.rate_limiter as rl_mod

    clock = {"t": 100.0}
    monkeypatch.setattr(rl_mod.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(rl_mod.time, "time", lambda: clock["t"])

    limiter = RateLimiter(
        [
            RateLimitRule(
                name="orders_tb",
                type=RateLimitType.TOKEN_BUCKET,
                interval=10,
                limit=10,
                scope=RateLimitScope.ENDPOINT,
                endpoint="/api/v3/order*",
                weight_map={"POST": 5, "GET": 1},
            ),
            RateLimitRule(
                name="orders_sw",
                type=RateLimitType.SLIDING_WINDOW,
                interval=10,
                limit=10,
                scope=RateLimitScope.GLOBAL,
                weight_map={"POST": 5, "GET": 1},
            ),
        ]
    )

    assert limiter.acquire("POST", "/api/v3/order", weight=1) is True  # consumes 5 tokens, 5 left
    clock["t"] += 1.0  # refills 1 token -> 6 tokens left; SW has 5 at t=100
    assert limiter.acquire("POST", "/api/v3/order", weight=1) is True  # consumes 5 tokens, 1 left; SW has 5@100 + 5@101 = 10

    # Requiring another POST (weight 5):
    # - TokenBucket needs 4 more tokens at 1 token/s -> 4.0s wait
    # - SlidingWindow needs 5 weight freed, which happens when t=100 expires at t=110 -> 9.0s wait
    wait_post = limiter._get_max_wait_time("POST", "/api/v3/order", weight=1)
    assert wait_post == pytest.approx(9.0, abs=0.05)

    # With timeout=1.0s < 9.0s wait, wait_and_acquire fails fast without busy-polling 50ms loops
    assert limiter.wait_and_acquire("POST", "/api/v3/order", weight=1, timeout=1.0) is False


@pytest.mark.asyncio
async def test_bug10_cache_service_ttl_zero_or_negative_expires_immediately() -> None:
    cache = CacheService()
    await cache.set("k1", {"v": 1}, ttl=60)
    assert await cache.get("k1") == {"v": 1}

    # ttl=0 and ttl<0 must delete/expire immediately rather than becoming immortal (inf)
    await cache.set("k1", {"v": 2}, ttl=0)
    assert await cache.get("k1") is None

    await cache.set("k2", {"v": 3}, ttl=-5)
    assert await cache.get("k2") is None

    # ttl=None still stores without expiry
    await cache.set("k_inf", {"v": 4}, ttl=None)
    assert await cache.get("k_inf") == {"v": 4}


@pytest.mark.asyncio
async def test_bug10_rate_limit_service_remaining_tokens_and_reset_time() -> None:
    svc = RateLimitService()
    # Unconfigured unused resource reflects the 10-token default limiter
    assert svc.get_remaining_tokens("default_res") == 10
    assert svc.get_reset_time("default_res") is None

    svc.configure_limit("orders", max_requests=5, time_window=30.0)
    assert svc.get_remaining_tokens("orders") == 5
    await svc.acquire("orders", tokens=2)
    assert svc.get_remaining_tokens("orders") == 3
    assert svc.get_reset_time("orders") is not None


@pytest.mark.asyncio
async def test_bug10_event_service_stop_drains_queued_events() -> None:
    svc = EventService()
    await svc.start()
    delivered: list[int] = []

    async def slow_handler(val: int) -> None:
        await asyncio.sleep(0.01)
        delivered.append(val)

    svc.subscribe("tick", slow_handler)
    for idx in range(5):
        await svc.publish_async("tick", idx)

    # Immediately stop before processor finishes draining all 5 queued events
    await svc.stop()
    assert delivered == [0, 1, 2, 3, 4]
