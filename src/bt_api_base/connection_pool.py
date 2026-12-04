"""
Connection pool management for WebSocket and HTTP connections.

Provides efficient connection reuse and management to improve performance
and reduce resource usage.
"""

from __future__ import annotations

import asyncio
import inspect as _inspect
import logging
import math as _math
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any, Generic, TypeVar, cast

T = TypeVar("T")

_logger = logging.getLogger(__name__)


def _validate_pool_bounds(max_size: int, min_size: int, max_idle_time: float) -> None:
    if isinstance(max_size, bool) or not isinstance(max_size, int) or max_size <= 0:
        raise ValueError("max_size must be > 0")
    if (
        isinstance(min_size, bool)
        or not isinstance(min_size, int)
        or min_size < 0
        or min_size > max_size
    ):
        raise ValueError("min_size must satisfy 0 <= min_size <= max_size")
    if (
        isinstance(max_idle_time, bool)
        or not isinstance(max_idle_time, (int, float))
        or not _math.isfinite(max_idle_time)
        or max_idle_time < 0
    ):
        raise ValueError("max_idle_time must be a finite number >= 0")


class ConnectionPool(Generic[T]):
    """
    Generic connection pool for managing reusable connections.

    Features:
    - Connection reuse
    - Automatic cleanup of idle connections
    - Thread-safe operations without holding locks across I/O callbacks
    - Health checking
    """

    def __init__(
        self,
        factory: Callable[[], T],
        max_size: int = 10,
        min_size: int = 2,
        max_idle_time: float = 300.0,
        health_check: Callable[[T], bool] | None = None,
    ) -> None:
        """__init__ method"""
        _validate_pool_bounds(max_size, min_size, max_idle_time)
        self._factory = factory
        self._max_size = max_size
        self._min_size = min_size
        self._max_idle_time = float(max_idle_time)
        self._health_check = health_check

        self._pool: deque[tuple[T, float]] = deque()
        self._in_use: set[T] = set()
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._cleanup_thread: threading.Thread | None = None
        self._running = False
        self._stopped = False
        self._creating = 0  # connections being created or checked outside lock

    def start(self) -> None:
        """start method"""
        with self._condition:
            if self._running:
                return
            self._running = True
            self._stopped = False
            needed = max(
                0,
                min(self._min_size, self._max_size)
                - (len(self._pool) + len(self._in_use) + self._creating),
            )
            self._creating += needed

        created: list[T] = []
        try:
            for _ in range(needed):
                created.append(self._factory())
        except Exception:
            for conn in created:
                self._close_connection(conn)
            with self._condition:
                self._creating -= needed
                self._running = False
                self._condition.notify_all()
            raise

        now = time.monotonic()
        with self._condition:
            self._creating -= needed
            if self._running:
                for conn in created:
                    self._pool.append((conn, now))
                self._condition.notify_all()
            else:
                for conn in created:
                    self._close_connection(conn)
                return

        self._cleanup_thread = threading.Thread(target=self._cleanup_loop, daemon=True)
        self._cleanup_thread.start()

    def stop(self) -> None:
        """stop method"""
        with self._condition:
            self._running = False
            self._stopped = True
            self._condition.notify_all()  # wake the cleanup loop immediately (QA-02)

        if self._cleanup_thread:
            self._cleanup_thread.join(timeout=5.0)

        to_close: list[T] = []
        with self._lock:
            while self._pool:
                conn, _ = self._pool.popleft()
                to_close.append(conn)
            to_close.extend(self._in_use)
            self._in_use.clear()

        for conn in to_close:
            self._close_connection(conn)

    def acquire(self, timeout: float | None = None) -> T:
        """acquire method"""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            candidate: T | None = None
            has_candidate = False
            need_create = False

            with self._condition:
                if self._stopped:
                    raise RuntimeError("Connection pool is stopped")
                if self._pool:
                    candidate, _ = self._pool.popleft()
                    has_candidate = True
                    if self._health_check is None:
                        self._in_use.add(candidate)
                        return candidate
                    self._creating += 1
                elif len(self._in_use) + len(self._pool) + self._creating < self._max_size:
                    self._creating += 1
                    need_create = True
                else:
                    if timeout is None:
                        raise RuntimeError("Connection pool exhausted")
                    remaining = cast("float", deadline) - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError("Connection pool acquire timeout")
                    self._condition.wait(timeout=remaining)
                    continue

            if has_candidate:
                checked_conn = cast("T", candidate)
                healthy = False
                try:
                    healthy = bool(self._health_check(checked_conn))  # type: ignore[misc]
                finally:
                    with self._condition:
                        self._creating -= 1
                        if healthy and not self._stopped:
                            self._in_use.add(checked_conn)
                        else:
                            healthy = False
                            self._condition.notify()
                if healthy:
                    return checked_conn
                self._close_connection(checked_conn)
                if self._stopped:
                    raise RuntimeError("Connection pool is stopped")
                continue

            if need_create:
                created_ok = False
                new_conn: T
                try:
                    new_conn = self._factory()
                    created_ok = True
                finally:
                    with self._condition:
                        self._creating -= 1
                        if created_ok and not self._stopped:
                            self._in_use.add(new_conn)
                        else:
                            self._condition.notify()
                if self._stopped:
                    self._close_connection(new_conn)
                    raise RuntimeError("Connection pool is stopped")
                return new_conn

    def release(self, conn: T) -> None:
        """release method"""
        with self._condition:
            if conn not in self._in_use:
                return
            self._in_use.remove(conn)
            if self._stopped:
                self._condition.notify()
                should_close = True
                check_fn = None
            elif self._health_check is None:
                self._pool.append((conn, time.monotonic()))
                self._condition.notify()
                return
            else:
                self._creating += 1
                should_close = False
                check_fn = self._health_check

        if should_close:
            self._close_connection(conn)
            return

        healthy = False
        try:
            healthy = bool(check_fn(conn))  # type: ignore[misc]
        finally:
            close_after = False
            with self._condition:
                self._creating -= 1
                if healthy and not self._stopped:
                    self._pool.append((conn, time.monotonic()))
                else:
                    close_after = True
                self._condition.notify()
            if close_after:
                self._close_connection(conn)

    def _cleanup_loop(self) -> None:
        while True:
            with self._condition:
                if not self._running:
                    return
                self._condition.wait(timeout=60)
                if not self._running:
                    return
            self._cleanup_idle_connections()

    def _cleanup_idle_connections(self) -> None:
        expired: list[T] = []
        with self._condition:
            now = time.monotonic()
            new_pool: deque[tuple[T, float]] = deque()

            for conn, last_used in self._pool:
                if now - last_used > self._max_idle_time:
                    expired.append(conn)
                else:
                    new_pool.append((conn, last_used))

            self._pool = new_pool

        for conn in expired:
            self._close_connection(conn)

        # Refill up to min_size without holding _condition during _factory()
        while True:
            with self._condition:
                total = len(self._pool) + len(self._in_use) + self._creating
                if not self._running or total >= self._min_size or total >= self._max_size:
                    self._condition.notify_all()
                    return
                self._creating += 1

            created_ok = False
            new_conn: T
            try:
                new_conn = self._factory()
                created_ok = True
            finally:
                close_unused = False
                with self._condition:
                    self._creating -= 1
                    if created_ok:
                        if self._running and (
                            len(self._pool) + len(self._in_use) + self._creating < self._max_size
                        ):
                            self._pool.append((new_conn, time.monotonic()))
                        else:
                            close_unused = True
                    self._condition.notify_all()
                if created_ok and close_unused:
                    self._close_connection(new_conn)

    def _close_connection(self, conn: T) -> None:
        if hasattr(conn, "close"):
            try:
                conn.close()
            except (OSError, ConnectionError) as e:
                _logger.debug(f"Error closing connection: {e}")

    def size(self) -> tuple[int, int]:
        """size method"""
        with self._lock:
            return len(self._pool), len(self._in_use)


class AsyncConnectionPool(Generic[T]):
    """Async version of connection pool for asyncio applications."""

    def __init__(
        self,
        factory: Callable[[], Any],
        max_size: int = 10,
        min_size: int | None = None,
        max_idle_time: float = 300.0,
        health_check: Callable[[T], Any] | None = None,
    ) -> None:
        """__init__ method"""
        if isinstance(max_size, bool) or not isinstance(max_size, int) or max_size <= 0:
            raise ValueError("max_size must be > 0")
        resolved_min_size = min(2, max_size) if min_size is None else min_size
        _validate_pool_bounds(max_size, resolved_min_size, max_idle_time)
        self._factory = factory
        self._max_size = max_size
        self._min_size = resolved_min_size
        self._max_idle_time = float(max_idle_time)
        self._health_check = health_check

        self._pool: deque[tuple[T, float]] = deque()
        self._in_use: set[T] = set()
        self._reclaimed_on_close: set[T] = set()
        self._lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(max_size)
        self._closed = False

    async def _close_connection_async(self, conn: T) -> None:
        aclose = getattr(conn, "aclose", None)
        if callable(aclose):
            try:
                res = aclose()
                if _inspect.isawaitable(res):
                    await res
                return
            except (OSError, ConnectionError) as e:
                _logger.debug(f"Error closing async connection: {e}")
                return
        close = getattr(conn, "close", None)
        if callable(close):
            try:
                res = close()
                if _inspect.isawaitable(res):
                    await res
            except (OSError, ConnectionError) as e:
                _logger.debug(f"Error closing async connection: {e}")

    async def _is_healthy_async(self, conn: T) -> bool:
        if self._health_check is None:
            return True
        res = self._health_check(conn)
        if _inspect.isawaitable(res):
            return bool(await res)
        return bool(res)

    async def acquire(self) -> T:
        """acquire method"""
        if self._closed:
            raise RuntimeError("AsyncConnectionPool is closed")
        await self._semaphore.acquire()
        delivered = False
        try:
            while True:
                if self._closed:
                    raise RuntimeError("AsyncConnectionPool is closed")
                expired_to_close: list[T] = []
                candidate: T | None = None
                has_candidate = False

                async with self._lock:
                    now = time.monotonic()
                    while self._pool:
                        conn, last_used = self._pool.popleft()
                        if now - last_used > self._max_idle_time:
                            expired_to_close.append(conn)
                            continue
                        candidate = conn
                        has_candidate = True
                        break

                for expired_conn in expired_to_close:
                    await self._close_connection_async(expired_conn)

                if has_candidate:
                    checked_conn = cast("T", candidate)
                    if await self._is_healthy_async(checked_conn):
                        async with self._lock:
                            if self._closed:
                                await self._close_connection_async(checked_conn)
                                raise RuntimeError("AsyncConnectionPool is closed")
                            self._in_use.add(checked_conn)
                            delivered = True
                            return checked_conn
                    await self._close_connection_async(checked_conn)
                    continue

                # Run factory outside _lock; _semaphore already enforces max_size.
                if asyncio.iscoroutinefunction(self._factory):
                    new_conn = await self._factory()
                else:
                    maybe_coro = self._factory()
                    new_conn = await maybe_coro if _inspect.isawaitable(maybe_coro) else maybe_coro

                async with self._lock:
                    if self._closed:
                        await self._close_connection_async(new_conn)
                        raise RuntimeError("AsyncConnectionPool is closed")
                    self._in_use.add(new_conn)
                    delivered = True
                    return cast("T", new_conn)
        finally:
            if not delivered:
                self._semaphore.release()

    async def release(self, conn: T) -> None:
        """release method"""
        should_close = False
        needs_health_check = False
        async with self._lock:
            if conn in self._reclaimed_on_close:
                self._reclaimed_on_close.discard(conn)
                self._semaphore.release()
                return
            if conn not in self._in_use:
                _logger.warning("AsyncConnectionPool.release called with unknown connection")
                return
            self._in_use.remove(conn)
            if self._closed:
                should_close = True
                self._semaphore.release()
            elif self._health_check is None:
                self._pool.append((conn, time.monotonic()))
                self._semaphore.release()
                return
            else:
                needs_health_check = True

        if should_close:
            await self._close_connection_async(conn)
            return

        if needs_health_check:
            healthy = False
            close_after = True
            try:
                healthy = await self._is_healthy_async(conn)
            finally:
                async with self._lock:
                    if healthy and not self._closed:
                        self._pool.append((conn, time.monotonic()))
                        close_after = False
                    self._semaphore.release()
                if close_after:
                    await self._close_connection_async(conn)

    async def aclose(self) -> None:
        """Close all idle and in-use connections and mark pool closed."""
        to_close: list[T] = []
        async with self._lock:
            self._closed = True
            while self._pool:
                conn, _ = self._pool.popleft()
                to_close.append(conn)
            self._reclaimed_on_close.update(self._in_use)
            to_close.extend(self._in_use)
            self._in_use.clear()

        for conn in to_close:
            await self._close_connection_async(conn)


class PooledConnection(Generic[T]):
    """Context manager for pooled connections."""

    def __init__(self, pool: ConnectionPool[T]) -> None:
        """__init__ method"""
        self._pool = pool
        self._conn: T | None = None
        self._acquired = False

    def __enter__(self) -> T:
        """__enter__ method"""
        conn = self._pool.acquire()
        self._conn = conn
        self._acquired = True
        return conn

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        """__exit__ method"""
        if self._acquired and self._conn is not None:
            conn = self._conn
            self._conn = None
            self._acquired = False
            self._pool.release(conn)


class AsyncPooledConnection(Generic[T]):
    """Async context manager for pooled connections."""

    def __init__(self, pool: AsyncConnectionPool[T]) -> None:
        """__init__ method"""
        self._pool = pool
        self._conn: T | None = None
        self._acquired = False

    async def __aenter__(self) -> T:
        conn = await self._pool.acquire()
        self._conn = conn
        self._acquired = True
        return conn

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        if self._acquired and self._conn is not None:
            conn = self._conn
            self._conn = None
            self._acquired = False
            await self._pool.release(conn)
