"""Infrastructure: event bus (private implementation, ST-05)."""

from __future__ import annotations

import asyncio
import contextlib
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from bt_api_base.core.dependency_injection import singleton
from bt_api_base.core.interfaces import IEventBus
from bt_api_base.logging_factory import get_logger


@singleton(IEventBus)  # type: ignore[type-abstract]
class EventService(IEventBus):
    """Enhanced event bus with async support and persistence."""

    def __init__(self, logger: Any | None = None) -> None:
        """__init__ method"""
        self.logger = logger or get_logger("event_service")
        self._handlers: dict[str, list[Callable[[Any], Any]]] = defaultdict(list)
        self._async_handlers: dict[str, list[Callable[[Any], Any]]] = defaultdict(list)
        self._event_queue: asyncio.Queue[tuple[str, Any] | None] | None = None
        self._processor_task: asyncio.Task[Any] | None = None
        self._running = False
        self._stats: dict[str, int] = defaultdict(int)
        # asyncio.Lock() eagerly resolves an event loop on Python 3.9.  The
        # synchronous publish API is valid before any event loop exists, so
        # defer lock creation until start/stop runs inside one.
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    def _get_lock(self) -> asyncio.Lock:
        """Return the lifecycle lock for the active event loop."""
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock_loop is not loop:
            if self._running:
                raise RuntimeError("EventService cannot move to another event loop while running")
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    async def start(self) -> None:
        """Start the event processing loop."""
        async with self._get_lock():
            if not self._running:
                self._event_queue = asyncio.Queue()
                self._running = True
                self._processor_task = asyncio.create_task(self._process_events())
                self.logger.info("Event service started")

    async def stop(self) -> None:
        """Stop the event processing loop."""
        async with self._get_lock():
            self._running = False
            if self._event_queue:
                # Signal stop with None
                await self._event_queue.put(None)
            if self._processor_task:
                with contextlib.suppress(asyncio.CancelledError):
                    await self._processor_task
                self._processor_task = None
            self._event_queue = None
            self.logger.info("Event service stopped")

    def publish(self, event_type: str, data: Any) -> None:
        """Publish an event (sync for backward compatibility)."""
        if self._event_queue and self._running:
            # Add to async queue if available
            with contextlib.suppress(RuntimeError):
                loop = asyncio.get_running_loop()
                loop.create_task(self._event_queue.put((event_type, data)))
                self._stats[f"events_{event_type}_published"] += 1
                return
            self._emit_sync(event_type, data)
        else:
            # Direct call if not running
            self._emit_sync(event_type, data)

        self._stats[f"events_{event_type}_published"] += 1

    async def publish_async(self, event_type: str, data: Any) -> None:
        """Publish an event asynchronously."""
        if self._event_queue and self._running:
            await self._event_queue.put((event_type, data))
        else:
            await self._emit_async(event_type, data)

        self._stats[f"events_{event_type}_published"] += 1

    def subscribe(self, event_type: str, handler: Callable[[Any], Any]) -> None:
        """Subscribe to an event type."""
        if asyncio.iscoroutinefunction(handler):
            self._async_handlers[event_type].append(handler)
        else:
            self._handlers[event_type].append(handler)
        self.logger.debug(f"Subscribed {handler} to {event_type}")

    def unsubscribe(self, event_type: str, handler: Callable[[Any], Any]) -> None:
        """Unsubscribe from an event type."""
        with contextlib.suppress(ValueError):
            self._handlers[event_type].remove(handler)

        with contextlib.suppress(ValueError):
            self._async_handlers[event_type].remove(handler)

    async def _process_events(self) -> None:
        """Process events from the queue, draining queued items until stop sentinel."""
        queue = self._event_queue
        if queue is None:
            return
        while True:
            try:
                event_data = await queue.get()
                if event_data is None:  # Stop signal
                    break

                event_type, data = event_data
                await self._emit_async(event_type, data)

            except Exception as e:
                self.logger.error(f"Error processing event: {e}")
                if not self._running and queue.empty():
                    break

    def _emit_sync(self, event_type: str, data: Any) -> None:
        """Emit event to sync handlers."""
        for handler in self._handlers[event_type]:
            try:
                handler(data)
            except Exception as e:
                self.logger.error(f"Sync handler error: {e}")

    async def _emit_async(self, event_type: str, data: Any) -> None:
        """Emit event to async handlers."""
        # Process sync handlers
        self._emit_sync(event_type, data)

        # Process async handlers
        tasks = [
            asyncio.create_task(self._safe_call_handler(handler, data))
            for handler in self._async_handlers[event_type]
        ]

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _safe_call_handler(self, handler: Callable[[Any], Any], data: Any) -> None:
        """Safely call async handler."""
        try:
            await handler(data)
        except Exception as e:
            self.logger.error(f"Async handler error: {e}")

    def get_stats(self) -> dict[str, Any]:
        """Get event statistics."""
        return dict(self._stats)


__all__ = ["EventService"]
