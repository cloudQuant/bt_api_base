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


class _FalsyConn:
    def __init__(self) -> None:
        self.closed = False

    def __bool__(self) -> bool:
        return False

    def close(self) -> None:
        self.closed = True


async def test_bug09_falsy_connection_is_released_by_context_managers() -> None:
    from bt_api_base.connection_pool import AsyncPooledConnection, PooledConnection

    sync_pool: ConnectionPool[_FalsyConn] = ConnectionPool(_FalsyConn, max_size=1, min_size=0)
    with PooledConnection(sync_pool) as conn:
        assert not bool(conn)
    assert sync_pool.size() == (1, 0)

    async_pool: AsyncConnectionPool[_FalsyConn] = AsyncConnectionPool(
        _FalsyConn, max_size=1, min_size=0
    )
    async with AsyncPooledConnection(async_pool) as aconn:
        assert not bool(aconn)
    assert len(async_pool._pool) == 1 and len(async_pool._in_use) == 0


def test_bug09_sync_factory_and_health_check_run_outside_pool_lock() -> None:
    lock_states: list[bool] = []
    pool_ref: list[ConnectionPool[_Conn]] = []

    def factory() -> _Conn:
        if pool_ref:
            lock_states.append(pool_ref[0]._lock.locked())
        return _Conn()

    def health_check(_c: _Conn) -> bool:
        lock_states.append(pool_ref[0]._lock.locked())
        return True

    pool = ConnectionPool(factory, max_size=2, min_size=0, health_check=health_check)
    pool_ref.append(pool)
    c = pool.acquire()
    pool.release(c)
    c2 = pool.acquire()
    pool.release(c2)
    assert lock_states and all(state is False for state in lock_states)


async def test_bug09_async_pool_validates_bounds_evicts_idle_and_acloses(monkeypatch) -> None:
    import bt_api_base.connection_pool as cp_mod

    for bad_kwargs in (
        {"max_size": 0},
        {"max_size": True},
        {"max_size": 2, "min_size": 3},
        {"max_size": 2, "min_size": -1},
        {"max_size": 2, "max_idle_time": -0.1},
    ):
        with pytest.raises(ValueError):
            AsyncConnectionPool(_Conn, **bad_kwargs)  # type: ignore[arg-type]

    clock = {"t": 100.0}
    monkeypatch.setattr(cp_mod.time, "monotonic", lambda: clock["t"])
    pool = AsyncConnectionPool(_Conn, max_size=2, min_size=0, max_idle_time=5.0)
    first = await pool.acquire()
    await pool.release(first)
    clock["t"] += 10.0  # expire idle connection
    second = await pool.acquire()
    assert first.closed is True
    assert second is not first
    await pool.release(second)
    await pool.aclose()
    assert second.closed is True
