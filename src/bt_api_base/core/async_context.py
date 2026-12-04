"""
Async context manager utilities for modern bt_api_py.
"""

from __future__ import annotations

import asyncio
import math as _math
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import wraps
from types import TracebackType
from typing import Any, ParamSpec, TypeVar

# ParamSpec is imported from typing directly: mypy only recognises a
# ParamSpec when it is bound from typing (or typing_extensions) directly,
# not when re-exported through bt_api_base._compat. The public _compat
# surface is unchanged; this module simply does not need the indirection.
T = TypeVar("T")
P = ParamSpec("P")

# Kept as a module attribute because downstream code may probe it. The package
# requires Python >= 3.11, so ``asyncio.timeout`` is always available and the
# legacy ``_TimeoutContext`` fallback was removed (CL-01, 2026-12-02).
HAS_ASYNCIO_TIMEOUT = True


def _validate_positive_number(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number > 0")
    if not _math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be > 0")


def _validate_non_negative_number(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number >= 0")
    if not _math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be >= 0")


def _validate_positive_int(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer > 0")
    if value <= 0:
        raise ValueError(f"{name} must be > 0")


def _validate_timeout(timeout: float | None) -> None:
    if timeout is not None:
        _validate_positive_number("timeout", timeout)


def _validate_exception_types(exceptions: tuple[type[BaseException], ...]) -> None:
    if not exceptions:
        raise ValueError("exceptions must not be empty")
    if not all(isinstance(exc, type) and issubclass(exc, BaseException) for exc in exceptions):
        raise TypeError("exceptions must contain only BaseException subclasses")


def _validate_expected_exception(expected_exception: type[BaseException]) -> None:
    if not isinstance(expected_exception, type) or not issubclass(
        expected_exception, BaseException
    ):
        raise TypeError("expected_exception must be a BaseException subclass")


@dataclass
class _CircuitState:
    """Circuit breaker state using monotonic time and single-probe HALF_OPEN gating."""

    failures: int = 0
    last_failure: float | None = None
    state: str = "CLOSED"
    probe_in_flight: bool = False

    def before_call(self, recovery_timeout: float) -> bool:
        """Return True when this call enters as the exclusive HALF_OPEN probe."""
        if self.state == "CLOSED":
            return False
        if self.state == "OPEN":
            last_f = self.last_failure
            if last_f is not None and time.monotonic() - last_f > recovery_timeout:
                self.state = "HALF_OPEN"
                self.probe_in_flight = True
                return True
            raise RuntimeError("Circuit breaker is OPEN")
        # HALF_OPEN: admit only a single concurrent probe
        if self.probe_in_flight:
            raise RuntimeError("Circuit breaker is OPEN")
        self.probe_in_flight = True
        return True

    def on_success(self) -> None:
        self.failures = 0
        self.last_failure = None
        self.state = "CLOSED"
        self.probe_in_flight = False

    def on_failure(self, failure_threshold: int) -> None:
        self.failures += 1
        self.last_failure = time.monotonic()
        was_half_open = self.state == "HALF_OPEN"
        self.probe_in_flight = False
        if was_half_open or self.failures >= failure_threshold:
            self.state = "OPEN"

    def on_abort(self, was_probe: bool) -> None:
        if was_probe and self.state == "HALF_OPEN":
            self.probe_in_flight = False
            self.state = "OPEN"


class AsyncContextManager:
    """Utilities for async context management."""

    _circuit_states: dict[str, _CircuitState] = {}

    @classmethod
    def reset_circuit_breaker(cls, name: str | None = None) -> None:
        """Clear named circuit breaker state(s)."""
        if name is None:
            cls._circuit_states.clear()
        else:
            cls._circuit_states.pop(name, None)

    @staticmethod
    @asynccontextmanager
    async def timeout(timeout_seconds: float) -> AsyncGenerator[None, None]:
        """Async context manager with timeout.

        Uses :func:`asyncio.timeout` (Python 3.11+, which the package
        requires). On expiry the body's ``CancelledError`` is converted to
        ``TimeoutError``; an external cancellation propagates unchanged.
        """
        _validate_positive_number("timeout_seconds", timeout_seconds)
        async with asyncio.timeout(timeout_seconds):
            yield

    @staticmethod
    async def retry_call(
        operation: Callable[[], Awaitable[T]],
        *,
        max_attempts: int = 3,
        delay: float = 1.0,
        backoff: float = 2.0,
        exceptions: tuple[type[BaseException], ...] = (Exception,),
    ) -> T:
        """Await ``operation`` with retries and exponential backoff (QA-10).

        Retries apply to a *callable*, which can be re-invoked; the retry
        parameters are validated exactly like :func:`async_retry`. The last
        exception is re-raised when ``max_attempts`` is exhausted; cancellation
        propagates unchanged.
        """
        _validate_positive_int("max_attempts", max_attempts)
        _validate_non_negative_number("delay", delay)
        _validate_positive_number("backoff", backoff)
        _validate_exception_types(exceptions)
        current_delay = delay
        for attempt in range(1, max_attempts + 1):
            try:
                return await operation()
            except exceptions:
                if attempt >= max_attempts:
                    raise
                await asyncio.sleep(current_delay)
                current_delay *= backoff
        raise RuntimeError("Unreachable")  # pragma: no cover - loop always returns or raises

    @staticmethod
    @asynccontextmanager
    async def retry(
        max_attempts: int = 3,
        delay: float = 1.0,
        backoff: float = 2.0,
        exceptions: tuple = (Exception,),
    ) -> AsyncGenerator[None, None]:
        """Single-attempt context kept for backward compatibility (QA-10).

        An ``async with`` block is entered once, so a context manager cannot
        re-run it. The previous implementation tried to ``yield`` again from
        ``__aexit__`` and failed with ``generator didn't stop after athrow()``.
        This form now makes exactly one attempt and propagates the body's
        exception unchanged; use :meth:`retry_call` (or :func:`async_retry`)
        to actually retry an operation.
        """
        _validate_positive_int("max_attempts", max_attempts)
        _validate_non_negative_number("delay", delay)
        _validate_positive_number("backoff", backoff)
        _validate_exception_types(exceptions)
        yield

    @classmethod
    @asynccontextmanager
    async def circuit_breaker(
        cls,
        failure_threshold: int = 5,
        recovery_timeout: float = 60.0,
        expected_exception: type[BaseException] = Exception,
        *,
        name: str | None = None,
        state: _CircuitState | None = None,
    ) -> AsyncGenerator[None, None]:
        """Async context manager with circuit breaker pattern.

        Pass ``name`` (or an explicit ``state``) to share breaker state across
        repeated ``async with`` blocks; anonymous calls remain isolated.
        """
        _validate_positive_int("failure_threshold", failure_threshold)
        _validate_non_negative_number("recovery_timeout", recovery_timeout)
        _validate_expected_exception(expected_exception)
        if state is not None:
            resolved_state = state
        elif name is not None:
            resolved_state = cls._circuit_states.setdefault(name, _CircuitState())
        else:
            resolved_state = _CircuitState()

        was_probe = resolved_state.before_call(recovery_timeout)
        completed = False
        try:
            yield
            completed = True
            resolved_state.on_success()
        except expected_exception:
            completed = True
            resolved_state.on_failure(failure_threshold)
            raise
        finally:
            if not completed:
                resolved_state.on_abort(was_probe)


def async_retry(
    max_attempts: int = 3,
    delay: float = 1.0,
    backoff: float = 2.0,
    exceptions: tuple[type[BaseException], ...] = (Exception,),
) -> Callable[[Callable[P, Awaitable[T]]], Callable[P, Awaitable[T]]]:
    """Decorator for async functions with retry logic."""

    _validate_positive_int("max_attempts", max_attempts)
    _validate_non_negative_number("delay", delay)
    _validate_positive_number("backoff", backoff)
    _validate_exception_types(exceptions)

    def decorator(func: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
        @wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
            attempt = 0
            current_delay = delay

            while attempt < max_attempts:
                try:
                    result = await func(*args, **kwargs)
                    return result
                except exceptions:
                    attempt += 1
                    if attempt >= max_attempts:
                        raise

                    await asyncio.sleep(current_delay)
                    current_delay *= backoff

            raise RuntimeError("Unreachable")  # satisfy mypy

        return wrapper

    return decorator


def async_timeout(
    timeout_seconds: float,
) -> Callable[[Callable[P, Awaitable[T]]], Callable[P, Awaitable[T]]]:
    """Decorator for async functions with timeout."""

    _validate_positive_number("timeout_seconds", timeout_seconds)

    def decorator(func: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
        @wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
            try:
                return await asyncio.wait_for(func(*args, **kwargs), timeout=timeout_seconds)
            except TimeoutError:
                raise TimeoutError(f"Operation timed out after {timeout_seconds} seconds") from None

        return wrapper

    return decorator


def async_circuit_breaker(
    failure_threshold: int = 5,
    recovery_timeout: float = 60.0,
    expected_exception: type[BaseException] = Exception,
) -> Callable[[Callable[..., Awaitable[T]]], Callable[..., Awaitable[T]]]:
    """Decorator for async functions with circuit breaker."""

    _validate_positive_int("failure_threshold", failure_threshold)
    _validate_non_negative_number("recovery_timeout", recovery_timeout)
    _validate_expected_exception(expected_exception)

    def decorator(func: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
        state = _CircuitState()

        @wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
            was_probe = state.before_call(recovery_timeout)
            completed = False
            try:
                result = await func(*args, **kwargs)
                completed = True
                state.on_success()
                return result
            except expected_exception:
                completed = True
                state.on_failure(failure_threshold)
                raise
            finally:
                if not completed:
                    state.on_abort(was_probe)

        return wrapper

    return decorator


class AsyncRateLimiter:
    """Async rate limiter implementation."""

    def __init__(self, max_requests: int, time_window: float) -> None:
        """__init__ method"""
        _validate_positive_int("max_requests", max_requests)
        _validate_positive_number("time_window", time_window)
        self.max_requests = max_requests
        self.time_window = time_window
        self.requests: list[float] = []
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Acquire rate limit permission."""
        async with self._lock:
            now = time.monotonic()
            # Remove old requests
            self.requests = [
                req_time for req_time in self.requests if now - req_time < self.time_window
            ]

            # Check if we can make a request
            if len(self.requests) >= self.max_requests:
                sleep_time = self.time_window - (now - self.requests[0])
                if sleep_time > 0:
                    await asyncio.sleep(sleep_time)
                    # Clean up old requests after sleep
                    now = time.monotonic()
                    self.requests = [
                        req_time for req_time in self.requests if now - req_time < self.time_window
                    ]

            # Add current request
            self.requests.append(now)


class AsyncSemaphore:
    """Async semaphore with timeout support."""

    def __init__(self, max_concurrent: int) -> None:
        """__init__ method"""
        _validate_positive_int("max_concurrent", max_concurrent)
        self._semaphore = asyncio.Semaphore(max_concurrent)

    async def acquire(self, timeout: float | None = None) -> None:
        """Acquire semaphore with optional timeout."""
        _validate_timeout(timeout)
        if timeout is not None:
            try:
                await asyncio.wait_for(self._semaphore.acquire(), timeout=timeout)
            except TimeoutError:
                raise TimeoutError(
                    f"Failed to acquire semaphore within {timeout} seconds"
                ) from None
        else:
            await self._semaphore.acquire()

    def release(self) -> None:
        """Release semaphore."""
        self._semaphore.release()

    async def __aenter__(self) -> AsyncSemaphore:
        await self.acquire()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.release()


class AsyncQueue:
    """Async queue with timeout and priority support."""

    def __init__(self, maxsize: int = 0) -> None:
        """__init__ method"""
        if isinstance(maxsize, bool) or not isinstance(maxsize, int) or maxsize < 0:
            raise ValueError("maxsize must be an integer >= 0")
        self._queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=maxsize)

    async def put(self, item: Any, timeout: float | None = None) -> None:
        """Put item with optional timeout."""
        _validate_timeout(timeout)
        if timeout is not None:
            try:
                await asyncio.wait_for(self._queue.put(item), timeout=timeout)
            except TimeoutError:
                raise TimeoutError(f"Failed to put item within {timeout} seconds") from None
        else:
            await self._queue.put(item)

    async def get(self, timeout: float | None = None) -> Any:
        """Get item with optional timeout."""
        _validate_timeout(timeout)
        if timeout is not None:
            try:
                return await asyncio.wait_for(self._queue.get(), timeout=timeout)
            except TimeoutError:
                raise TimeoutError(f"Failed to get item within {timeout} seconds") from None
        return await self._queue.get()

    def qsize(self) -> int:
        """Get queue size."""
        return self._queue.qsize()

    def empty(self) -> bool:
        """Check if queue is empty."""
        return self._queue.empty()

    def full(self) -> bool:
        """Check if queue is full."""
        return self._queue.full()


class AsyncTaskGroup:
    """Manage group of async tasks with proper cleanup."""

    def __init__(self) -> None:
        """__init__ method"""
        self._tasks: set[asyncio.Task[Any]] = set()
        self._shutdown = False

    async def create_task(self, coro: Awaitable[T]) -> asyncio.Task[T]:
        """Create and track a task."""
        if self._shutdown:
            raise RuntimeError("TaskGroup is shutting down")

        task: asyncio.Task[Any] = asyncio.create_task(coro)  # type: ignore[arg-type]
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def wait_all(self, timeout: float | None = None) -> None:
        """Wait for all tasks to complete."""
        _validate_timeout(timeout)
        if not self._tasks:
            return

        tasks_snapshot = set(self._tasks)
        if timeout is not None:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks_snapshot, return_exceptions=True), timeout=timeout
                )
            except TimeoutError:
                # Cancel all tasks on timeout
                for task in set(self._tasks):
                    task.cancel()
                await asyncio.gather(*set(self._tasks), return_exceptions=True)
                raise
        else:
            await asyncio.gather(*tasks_snapshot, return_exceptions=True)

    async def cancel_all(self) -> None:
        """Cancel all tasks."""
        tasks_snapshot = set(self._tasks)
        for task in tasks_snapshot:
            task.cancel()
        await asyncio.gather(*tasks_snapshot, return_exceptions=True)

    def task_count(self) -> int:
        """Get number of active tasks."""
        return len(self._tasks)
