"""Regression tests for QA-10: async retry and circuit-breaker helpers.

The ``async with AsyncContextManager.retry(...)`` form can only enter its block
once, so it cannot implement retries. The retry logic now lives in
``retry_call`` (and the ``async_retry`` decorator); the context manager keeps
working as a single attempt that propagates the body's exception with retry
state attached, instead of failing with "generator didn't stop after athrow()".
"""

from __future__ import annotations

import asyncio

import pytest

from bt_api_base.core.async_context import AsyncContextManager, async_circuit_breaker

pytestmark = pytest.mark.asyncio


async def test_retry_call_retries_then_succeeds_with_backoff() -> None:
    attempts = 0
    delays: list[float] = []

    async def op() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise RuntimeError("transient")
        return "ok"

    real_sleep = asyncio.sleep

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)
        await real_sleep(0)

    asyncio.sleep = fake_sleep  # type: ignore[assignment]
    try:
        result = await AsyncContextManager.retry_call(op, max_attempts=5, delay=0.1, backoff=2.0)
    finally:
        asyncio.sleep = real_sleep  # type: ignore[assignment]
    assert result == "ok"
    assert attempts == 3
    assert delays == [0.1, 0.2]  # exponential backoff between attempts only


async def test_retry_call_exhausts_attempts_and_raises_last_error() -> None:
    attempts = 0

    async def op() -> None:
        nonlocal attempts
        attempts += 1
        raise ValueError(f"attempt {attempts}")

    with pytest.raises(ValueError, match="attempt 3"):
        await AsyncContextManager.retry_call(op, max_attempts=3, delay=0.0)
    assert attempts == 3


async def test_retry_call_only_retries_declared_exceptions() -> None:
    attempts = 0

    async def op() -> None:
        nonlocal attempts
        attempts += 1
        raise KeyError("not retried")

    with pytest.raises(KeyError):
        await AsyncContextManager.retry_call(
            op, max_attempts=3, delay=0.0, exceptions=(ValueError,)
        )
    assert attempts == 1


async def test_retry_call_propagates_cancellation() -> None:
    async def op() -> None:
        await asyncio.sleep(10)

    task = asyncio.create_task(AsyncContextManager.retry_call(op, max_attempts=3, delay=0.0))
    await asyncio.sleep(0.01)
    task.cancel()
    assert isinstance(
        (await asyncio.gather(task, return_exceptions=True))[0], asyncio.CancelledError
    )


async def test_retry_context_manager_no_longer_fails_with_athrow_error() -> None:
    # The legacy form: a failing body must surface the body's exception, not
    # "generator didn't stop after athrow()", and must not run the block twice.
    runs = 0

    with pytest.raises(RuntimeError, match="body"):
        async with AsyncContextManager.retry(max_attempts=3, delay=0.0):
            runs += 1
            raise RuntimeError("body")
    assert runs == 1


async def test_retry_context_manager_single_attempt_success() -> None:
    runs = 0
    async with AsyncContextManager.retry(max_attempts=3):
        runs += 1
    assert runs == 1


async def test_circuit_breaker_decorator_accumulates_failures_and_recovers(monkeypatch) -> None:
    import bt_api_base.core.async_context as module

    clock = {"t": 1000.0}
    monkeypatch.setattr(module.time, "monotonic", lambda: clock["t"])

    @async_circuit_breaker(failure_threshold=2, recovery_timeout=60.0)
    async def flaky(fail: bool) -> str:
        if fail:
            raise RuntimeError("down")
        return "up"

    with pytest.raises(RuntimeError):
        await flaky(True)
    with pytest.raises(RuntimeError):
        await flaky(True)
    # Open: no further calls until the recovery window elapses.
    with pytest.raises(RuntimeError, match="OPEN"):
        await flaky(False)
    clock["t"] += 61.0
    assert await flaky(False) == "up"


async def test_circuit_breaker_context_manager_state_is_per_instance_not_shared() -> None:
    # Two distinct circuit_breaker contexts do not share failures (documented
    # behaviour); long-lived state belongs to the decorator above or named keys.
    async def failing() -> None:
        async with AsyncContextManager.circuit_breaker(failure_threshold=1):
            raise RuntimeError("x")

    for _ in range(2):
        with pytest.raises(RuntimeError, match="^x$"):
            await failing()


async def test_bug07_named_circuit_breaker_and_half_open_single_probe(monkeypatch) -> None:
    import bt_api_base.core.async_context as module

    clock = {"t": 500.0}
    monkeypatch.setattr(module.time, "monotonic", lambda: clock["t"])
    AsyncContextManager.reset_circuit_breaker("orders_api")

    for _ in range(2):
        with pytest.raises(ValueError, match="downstream"):
            async with AsyncContextManager.circuit_breaker(
                failure_threshold=2,
                recovery_timeout=10.0,
                expected_exception=ValueError,
                name="orders_api",
            ):
                raise ValueError("downstream")

    with pytest.raises(RuntimeError, match="Circuit breaker is OPEN"):
        async with AsyncContextManager.circuit_breaker(
            failure_threshold=2,
            recovery_timeout=10.0,
            expected_exception=ValueError,
            name="orders_api",
        ):
            pass

    # Advance into HALF_OPEN and verify only one concurrent probe is admitted
    clock["t"] += 11.0
    probe_entered = asyncio.Event()
    release_probe = asyncio.Event()

    async def slow_probe() -> str:
        async with AsyncContextManager.circuit_breaker(
            failure_threshold=2,
            recovery_timeout=10.0,
            expected_exception=ValueError,
            name="orders_api",
        ):
            probe_entered.set()
            await release_probe.wait()
            return "recovered"

    probe_task = asyncio.create_task(slow_probe())
    await probe_entered.wait()

    with pytest.raises(RuntimeError, match="Circuit breaker is OPEN"):
        async with AsyncContextManager.circuit_breaker(
            failure_threshold=2,
            recovery_timeout=10.0,
            expected_exception=ValueError,
            name="orders_api",
        ):
            pass

    release_probe.set()
    assert await probe_task == "recovered"
    AsyncContextManager.reset_circuit_breaker("orders_api")


async def test_bug07_validators_reject_bool_nan_inf_and_float_ints() -> None:
    from bt_api_base.core.async_context import AsyncQueue, AsyncSemaphore, async_retry, async_timeout

    for bad_num in (True, False, float("nan"), float("inf"), float("-inf"), -1.0):
        with pytest.raises(ValueError):
            async_timeout(bad_num)  # type: ignore[arg-type]

    for bad_int in (True, False, 1.5, 0, -2):  # type: ignore[list-item]
        with pytest.raises(ValueError):
            AsyncSemaphore(bad_int)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            async_retry(max_attempts=bad_int)  # type: ignore[arg-type]

    with pytest.raises(ValueError):
        AsyncQueue(maxsize=True)  # type: ignore[arg-type]
