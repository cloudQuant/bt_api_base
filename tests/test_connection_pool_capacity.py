"""Regression tests for QA-02: pool capacity and shutdown guarantees."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest

from bt_api_base.connection_pool import AsyncConnectionPool, ConnectionPool

pytestmark = pytest.mark.asyncio


class _Conn:
    counter = 0

    def __init__(self) -> None:
        _Conn.counter += 1
        self.id = _Conn.counter
        self.closed = False

    def close(self) -> None:
        self.closed = True


def setup_function() -> None:
    _Conn.counter = 0


# --- async -----------------------------------------------------------------


async def test_async_factory_failure_returns_the_permit() -> None:
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("boom")
        return _Conn()

    pool = AsyncConnectionPool(flaky, max_size=1, min_size=0)
    with pytest.raises(OSError):
        await pool.acquire()
    # Before the fix the single permit was leaked and this would hang.
    conn = await asyncio.wait_for(pool.acquire(), timeout=1.0)
    assert isinstance(conn, _Conn)


async def test_async_cancellation_during_factory_returns_the_permit() -> None:
    started = asyncio.Event()

    async def slow():
        started.set()
        await asyncio.sleep(10)
        return _Conn()

    pool = AsyncConnectionPool(slow, max_size=1, min_size=0)
    task = asyncio.create_task(pool.acquire())
    await started.wait()
    task.cancel()
    result = (await asyncio.gather(task, return_exceptions=True))[0]
    assert isinstance(result, asyncio.CancelledError)
    # The permit is back: with a fast factory the next acquire succeeds at once.
    pool._factory = lambda: _Conn()
    assert isinstance(await asyncio.wait_for(pool.acquire(), timeout=1.0), _Conn)


async def test_async_pool_never_exceeds_max_size_under_concurrency() -> None:
    pool = AsyncConnectionPool(_Conn, max_size=3, min_size=0)
    conns = await asyncio.gather(*(pool.acquire() for _ in range(3)))
    assert len({id(c) for c in conns}) == 3
    # A fourth acquire must wait, not create a fourth connection.
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(pool.acquire(), timeout=0.1)
    await pool.release(conns[0])
    assert await asyncio.wait_for(pool.acquire(), timeout=1.0) is conns[0]


# --- sync ------------------------------------------------------------------


def test_sync_refill_respects_max_size_with_borrowed_connections() -> None:
    pool = ConnectionPool(_Conn, max_size=2, min_size=2, max_idle_time=0.0)
    pool.start()
    try:
        a = pool.acquire()
        b = pool.acquire()
        assert _Conn.counter == 2
        # Both are borrowed; an expired-idle cleanup must not create a third.
        pool._cleanup_idle_connections()
        assert _Conn.counter == 2, "cleanup overfilled the pool beyond max_size"
        pool.release(a)
        pool.release(b)
    finally:
        pool.stop()


def test_sync_acquire_factory_failure_does_not_leak_capacity() -> None:
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("boom")
        return _Conn()

    pool = ConnectionPool(flaky, max_size=1, min_size=0)
    pool.start()
    try:
        with pytest.raises(OSError):
            pool.acquire()
        assert pool.acquire() is not None
    finally:
        pool.stop()


def test_stop_while_cleanup_is_paused_prevents_new_connections_after_resume() -> None:
    pool = ConnectionPool(_Conn, max_size=2, min_size=2, max_idle_time=0.0)
    pool.start()
    pool.stop()
    # After stop() the cleanup thread must have exited; a late cleanup pass
    # (which could still run if it was mid-wait) must not create connections.
    pool._cleanup_idle_connections()
    assert _Conn.counter == 2, "cleanup created connections after stop()"


def test_restart_keeps_a_single_cleanup_thread() -> None:
    pool = ConnectionPool(_Conn, max_size=1, min_size=1)
    pool.start()
    first = pool._cleanup_thread
    pool.stop()
    pool.start()
    second = pool._cleanup_thread
    try:
        assert first is not second
        assert not first.is_alive(), "old cleanup thread still running after stop()"
        assert second.is_alive()
    finally:
        pool.stop()
    assert not second.is_alive()


def test_invalid_size_configuration_is_rejected() -> None:
    with pytest.raises(ValueError):
        ConnectionPool(_Conn, max_size=0)
    with pytest.raises(ValueError):
        ConnectionPool(_Conn, max_size=1, min_size=2)


def test_stop_wakes_the_cleanup_loop_quickly() -> None:
    pool = ConnectionPool(_Conn, max_size=1, min_size=1)
    pool.start()
    t0 = time.monotonic()
    pool.stop()
    assert time.monotonic() - t0 < 2.0, "stop() waited for the 60s sleep instead of waking the loop"
    assert threading.active_count() >= 1
