"""Regression tests for OCR-07: stopped sync pool fail-fast acquire and async pool release health check."""

from __future__ import annotations

import logging

import pytest

from bt_api_base.connection_pool import AsyncConnectionPool, AsyncPooledConnection, ConnectionPool


class _Conn:
    def __init__(self) -> None:
        self.healthy = True
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_ocr07_stopped_sync_pool_fails_fast_without_invoking_factory() -> None:
    created = 0

    def factory() -> _Conn:
        nonlocal created
        created += 1
        return _Conn()

    pool = ConnectionPool(factory, max_size=2, min_size=0)
    pool.start()
    pool.stop()
    assert created == 0

    with pytest.raises(RuntimeError, match="Connection pool is stopped"):
        pool.acquire()
    assert created == 0


@pytest.mark.asyncio
async def test_ocr07_async_pool_release_evicts_unhealthy_and_handles_post_aclose_release(
    caplog,
) -> None:
    async def check(conn: _Conn) -> bool:
        return conn.healthy

    pool = AsyncConnectionPool(_Conn, max_size=2, min_size=0, health_check=check)
    c1 = await pool.acquire()
    c1.healthy = False
    await pool.release(c1)

    # Unhealthy connection must be closed on release and never re-pooled.
    assert c1.closed is True
    assert len(pool._pool) == 0

    # Borrow a healthy connection via context manager, close pool while borrowed,
    # then exit context manager -> must not emit unknown-connection warning.
    caplog.set_level(logging.WARNING, logger="bt_api_base.connection_pool")
    async with AsyncPooledConnection(pool) as c2:
        await pool.aclose()
        assert c2.closed is True

    assert "unknown connection" not in caplog.text
