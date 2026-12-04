"""Regression tests for OCR-01: ConnectionService lock isolation and null-safe shutdown."""

from __future__ import annotations

import asyncio

import pytest

from bt_api_base.core.async_context import AsyncSemaphore
from bt_api_base.core.services import ConnectionService

pytestmark = pytest.mark.asyncio


class _ClosableSession:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


async def test_ocr01_saturated_exchange_does_not_block_other_venues_or_close_all() -> None:
    service = ConnectionService()
    session_a = _ClosableSession()
    session_b = _ClosableSession()
    service._pools["VENUE_A"] = {"session": session_a}
    service._semaphores["VENUE_A"] = AsyncSemaphore(max_concurrent=1)
    service._pools["VENUE_B"] = {"session": session_b}
    service._semaphores["VENUE_B"] = AsyncSemaphore(max_concurrent=1)

    held_a = await service.get_connection("VENUE_A")
    assert held_a is session_a

    # Second caller on VENUE_A blocks on VENUE_A's semaphore, NOT service._lock.
    waiter_a = asyncio.create_task(service.get_connection("VENUE_A"))
    await asyncio.sleep(0.02)
    assert not waiter_a.done()

    # VENUE_B must remain immediately acquirable and releasable.
    conn_b = await asyncio.wait_for(service.get_connection("VENUE_B"), timeout=0.5)
    assert conn_b is session_b
    await asyncio.wait_for(service.release_connection("VENUE_B", conn_b), timeout=0.5)

    # Releasing VENUE_A unblocks waiter_a without deadlock.
    await asyncio.wait_for(service.release_connection("VENUE_A", held_a), timeout=0.5)
    resumed_a = await asyncio.wait_for(waiter_a, timeout=0.5)
    assert resumed_a is session_a

    # Even when a waiter is blocked on VENUE_A, close_all() must not deadlock.
    blocked_again = asyncio.create_task(service.get_connection("VENUE_A"))
    await asyncio.sleep(0.02)
    await asyncio.wait_for(service.close_all(), timeout=0.5)
    assert session_a.closed is True
    assert session_b.closed is True

    blocked_again.cancel()
    await asyncio.gather(blocked_again, return_exceptions=True)


async def test_ocr01_close_all_handles_none_session_and_connection_entries() -> None:
    service = ConnectionService()
    service._pools["EMPTY_SESSION"] = {"session": None}
    service._pools["EMPTY_CONN"] = {"connection": None}
    await service.close_all()
    assert service._pools == {}
