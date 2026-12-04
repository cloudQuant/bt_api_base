"""Infrastructure: connection pools (private implementation, ST-05).

Moved from ``bt_api_base.core.services``; that module re-exports the class and
pins ``__module__`` so the public path, repr and pickle identity are unchanged.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from bt_api_base.core.async_context import AsyncSemaphore
from bt_api_base.core.dependency_injection import singleton
from bt_api_base.core.interfaces import IConnectionManager
from bt_api_base.logging_factory import get_logger


@dataclass
class ConnectionConfig:
    """Connection configuration."""

    exchange_name: str
    base_url: str
    timeout: float = 30.0
    max_connections: int = 10
    retry_attempts: int = 3
    retry_delay: float = 1.0


@singleton(IConnectionManager)  # type: ignore[type-abstract]
class ConnectionService(IConnectionManager):
    """Manages connection pools for multiple exchanges."""

    def __init__(self, logger: Any | None = None) -> None:
        """__init__ method"""
        self.logger = logger or get_logger("connection_service")
        self._pools: dict[str, dict[str, Any]] = {}
        self._semaphores: dict[str, AsyncSemaphore] = {}
        self._lock = asyncio.Lock()
        self._stats: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "active_connections": 0,
                "total_requests": 0,
                "failed_requests": 0,
                "avg_response_time": 0.0,
            }
        )

    async def get_connection(self, exchange_name: str) -> Any:
        """Get or create a connection for the exchange."""
        async with self._lock:
            if exchange_name not in self._pools:
                await self._create_pool(exchange_name)
            semaphore = self._semaphores[exchange_name]

        # Acquire per-exchange permit outside _lock so saturation on one venue
        # never starves other venues or deadlocks close_all().
        await semaphore.acquire()

        try:
            async with self._lock:
                pool = self._pools.get(exchange_name)
                current_semaphore = self._semaphores.get(exchange_name)
                if pool is None or current_semaphore is not semaphore:
                    raise RuntimeError(
                        f"Connection pool for {exchange_name} was closed while waiting"
                    )
                if "session" in pool and pool["session"] is not None:
                    self._stats[exchange_name]["active_connections"] += 1
                    return pool["session"]
                if "connection" in pool and pool["connection"] is not None:
                    self._stats[exchange_name]["active_connections"] += 1
                    return pool["connection"]
                raise RuntimeError(f"Connection pool for {exchange_name} is not configured")
        except BaseException:
            semaphore.release()
            raise

    async def release_connection(self, exchange_name: str, connection: Any) -> None:
        """Release a connection back to the pool."""
        async with self._lock:
            if exchange_name not in self._semaphores:
                return

            pool = self._pools.get(exchange_name, {})
            managed_connection = None
            if "session" in pool:
                managed_connection = pool["session"]
            elif "connection" in pool:
                managed_connection = pool["connection"]

            if managed_connection is not connection:
                return

            self._semaphores[exchange_name].release()
            self._stats[exchange_name]["active_connections"] = max(
                0, self._stats[exchange_name]["active_connections"] - 1
            )

    async def close_all(self) -> None:
        """Close all connections."""
        async with self._lock:
            for exchange_name, pool in self._pools.items():
                try:
                    session = pool.get("session")
                    connection = pool.get("connection")
                    if session is not None:
                        await session.close()
                    elif connection is not None:
                        await connection.close()
                    self.logger.info(f"Closed connections for {exchange_name}")
                except Exception as e:
                    self.logger.error(f"Error closing {exchange_name}: {e}")
                finally:
                    self._stats[exchange_name]["active_connections"] = 0

            self._pools.clear()
            self._semaphores.clear()

    async def _create_pool(self, exchange_name: str) -> None:
        """Create a connection pool for an exchange."""
        # This would be configured based on exchange-specific requirements
        # For now, create a basic structure
        self._pools[exchange_name] = {}
        self._semaphores[exchange_name] = AsyncSemaphore(max_concurrent=10)

    def get_connection_stats(self) -> dict[str, Any]:
        """Get connection statistics."""
        return dict(self._stats)


__all__ = ["ConnectionConfig", "ConnectionService"]
