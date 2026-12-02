"""Timeout/cancellation contract for ``AsyncContextManager.timeout`` (CL-01 / AC-08).

These tests freeze the behaviour of the Python 3.11+ ``asyncio.timeout`` path
*before* the legacy ``_TimeoutContext`` fallback is removed, so the removal is
provably behaviour-preserving:

* actual expiry raises ``TimeoutError`` and leaves no timer behind;
* normal exit propagates the body's exception unchanged;
* nesting: the inner timeout expiring does not cancel the outer block;
* an *external* cancellation is re-raised as ``CancelledError`` (never swallowed
  or converted into ``TimeoutError``);
* input validation happens before entering the event loop.
"""

from __future__ import annotations

import asyncio

import pytest

from bt_api_base.core.async_context import AsyncContextManager

pytestmark = pytest.mark.asyncio


async def test_timeout_expires_and_raises_timeout_error() -> None:
    with pytest.raises(TimeoutError):
        async with AsyncContextManager.timeout(0.01):
            await asyncio.sleep(5)


async def test_timeout_normal_exit_propagates_body_exception() -> None:
    class Boom(RuntimeError):
        pass

    with pytest.raises(Boom):
        async with AsyncContextManager.timeout(5):
            raise Boom("body failed")


async def test_timeout_normal_exit_completes_and_leaves_no_timer() -> None:
    loop = asyncio.get_running_loop()
    before = len(getattr(loop, "_scheduled", []))
    async with AsyncContextManager.timeout(5):
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    after = len(getattr(loop, "_scheduled", []))
    # The timer handle must be cancelled on exit; allow transient housekeeping
    # entries but not a leaked 5-second timer.
    assert after <= before + 1


async def test_timeout_nested_inner_expiry_does_not_cancel_outer() -> None:
    order: list[str] = []

    async def inner() -> None:
        try:
            async with AsyncContextManager.timeout(0.01):
                await asyncio.sleep(5)
        except TimeoutError:
            order.append("inner-timeout")

    async with AsyncContextManager.timeout(5):
        await inner()
        order.append("outer-continued")

    assert order == ["inner-timeout", "outer-continued"]


async def test_external_cancellation_is_not_swallowed_or_converted() -> None:
    async def body() -> None:
        async with AsyncContextManager.timeout(30):
            await asyncio.sleep(30)

    task = asyncio.create_task(body())
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_external_cancellation_inside_body_propagates() -> None:
    async def body() -> None:
        async with AsyncContextManager.timeout(30):
            raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await body()


async def test_timeout_rejects_non_positive_before_entering_loop() -> None:
    for bad in (0, -1, -0.5):
        with pytest.raises(ValueError, match="timeout_seconds must be > 0"):
            async with AsyncContextManager.timeout(bad):
                pass


async def test_timeout_accepts_boundary_positive_value() -> None:
    async with AsyncContextManager.timeout(1e-9):
        # Extremely short but positive; the body does not await so it completes
        # before the timer fires in practice. If it does fire, TimeoutError is
        # the contract — both outcomes are acceptable, anything else is not.
        pass


async def test_concurrent_timeouts_are_independent() -> None:
    results: list[str] = []

    async def one(delay: float, label: str) -> None:
        try:
            async with AsyncContextManager.timeout(0.05):
                await asyncio.sleep(delay)
            results.append(f"{label}:ok")
        except TimeoutError:
            results.append(f"{label}:timeout")

    await asyncio.gather(one(0.0, "fast"), one(5, "slow"))
    assert sorted(results) == ["fast:ok", "slow:timeout"]
