"""Business services: market data, trading and account (private implementation, ST-05).

Dependencies are resolved through ``Deferred`` at construction (QA-07); the
singletons they point at are owned by the infrastructure modules.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from bt_api_base.core.async_context import async_circuit_breaker, async_retry, async_timeout
from bt_api_base.core.dependency_injection import Deferred, resolve_deferred
from bt_api_base.core.interfaces import (
    ICache,
    IConnectionManager,
    IEventBus,
    IRateLimiter,
)
from bt_api_base.logging_factory import get_logger


class MarketDataService:
    """Service for market data operations with caching and batching."""

    def __init__(
        self,
        connection_manager: IConnectionManager = Deferred(IConnectionManager),  # type: ignore[type-abstract]
        cache_service: ICache = Deferred(ICache),  # type: ignore[type-abstract]
        rate_limiter: IRateLimiter = Deferred(IRateLimiter),  # type: ignore[type-abstract]
        event_bus: IEventBus = Deferred(IEventBus),  # type: ignore[type-abstract]
    ) -> None:
        """__init__ method"""
        _resolved = resolve_deferred(
            {
                "connection_manager": connection_manager,
                "cache_service": cache_service,
                "rate_limiter": rate_limiter,
                "event_bus": event_bus,
            }
        )
        connection_manager, cache_service, rate_limiter, event_bus = (
            _resolved[k]
            for k in (
                "connection_manager",
                "cache_service",
                "rate_limiter",
                "event_bus",
            )
        )
        self.connection_manager = connection_manager
        self.cache_service = cache_service
        self.rate_limiter = rate_limiter
        self.event_bus = event_bus
        self.logger = get_logger("market_data_service")

        # Configure rate limits
        self.rate_limiter.configure_limit("ticker", 100, 60)  # 100 requests per minute
        self.rate_limiter.configure_limit("depth", 50, 60)  # 50 requests per minute
        self.rate_limiter.configure_limit("kline", 30, 60)  # 30 requests per minute

    @async_retry(max_attempts=3, delay=0.5)
    @async_timeout(10.0)
    async def get_ticker(
        self, exchange_name: str, symbol: str, use_cache: bool = True
    ) -> dict[str, Any]:
        """Get ticker with caching."""
        cache_key = f"ticker:{exchange_name}:{symbol}"

        # Try cache first
        if use_cache:
            cached_data = await self.cache_service.get(cache_key)
            if cached_data is not None and isinstance(cached_data, dict):
                return dict(cached_data)

        # Rate limit
        await self.rate_limiter.acquire("ticker")

        # Get connection and fetch data
        connection = await self.connection_manager.get_connection(exchange_name)
        try:
            # This would use the actual exchange adapter
            # For now, return mock data
            ticker_data = {
                "symbol": symbol,
                "price": 50000.0,
                "timestamp": time.time(),
                "exchange": exchange_name,
            }

            # Cache the result
            if use_cache:
                await self.cache_service.set(cache_key, ticker_data, ttl=5)  # 5 seconds TTL

            # Publish event
            await self.event_bus.publish_async(
                "ticker_received",
                {"exchange": exchange_name, "symbol": symbol, "data": ticker_data},
            )

            return ticker_data

        finally:
            await self.connection_manager.release_connection(exchange_name, connection)

    async def get_multiple_tickers(
        self, requests: list[dict[str, str]]
    ) -> dict[str, dict[str, Any]]:
        """Batch ticker requests."""
        tasks = []
        for req in requests:
            task = self.get_ticker(req["exchange"], req["symbol"])
            tasks.append(task)

        results = await asyncio.gather(*tasks, return_exceptions=True)

        output: dict[str, dict[str, Any]] = {}
        for i, req in enumerate(requests):
            key = f"{req['exchange']}:{req['symbol']}"
            r = results[i]
            if not isinstance(r, Exception) and isinstance(r, dict):
                output[key] = r
            else:
                self.logger.error(f"Error getting ticker for {key}: {r}")

        return output


class TradingService:
    """Service for trading operations with risk management."""

    def __init__(
        self,
        connection_manager: IConnectionManager = Deferred(IConnectionManager),  # type: ignore[type-abstract]
        event_bus: IEventBus = Deferred(IEventBus),  # type: ignore[type-abstract]
        rate_limiter: IRateLimiter = Deferred(IRateLimiter),  # type: ignore[type-abstract]
    ) -> None:
        """__init__ method"""
        _resolved = resolve_deferred(
            {
                "connection_manager": connection_manager,
                "event_bus": event_bus,
                "rate_limiter": rate_limiter,
            }
        )
        connection_manager, event_bus, rate_limiter = (
            _resolved[k]
            for k in (
                "connection_manager",
                "event_bus",
                "rate_limiter",
            )
        )
        self.connection_manager = connection_manager
        self.event_bus = event_bus
        self.rate_limiter = rate_limiter
        self.logger = get_logger("trading_service")

        # Rate limits for trading
        self.rate_limiter.configure_limit("order", 20, 60)  # 20 orders per minute
        self.rate_limiter.configure_limit("cancel", 40, 60)  # 40 cancels per minute

    @async_circuit_breaker(failure_threshold=5, recovery_timeout=60.0)
    @async_retry(max_attempts=3, delay=1.0)
    async def place_order(
        self,
        exchange_name: str,
        symbol: str,
        side: str,
        order_type: str,
        quantity: float,
        price: float | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Place an order with circuit breaker and retry."""
        await self.rate_limiter.acquire("order")

        connection = await self.connection_manager.get_connection(exchange_name)
        try:
            # Mock order placement
            order_data = {
                "order_id": f"order_{int(time.time())}_{hash(symbol)}",
                "symbol": symbol,
                "side": side,
                "type": order_type,
                "quantity": quantity,
                "price": price,
                "status": "submitted",
                "exchange": exchange_name,
                "timestamp": time.time(),
            }

            # Publish event
            await self.event_bus.publish_async("order_placed", order_data)

            return order_data

        finally:
            await self.connection_manager.release_connection(exchange_name, connection)


class AccountService:
    """Service for account operations."""

    def __init__(
        self,
        connection_manager: IConnectionManager = Deferred(IConnectionManager),  # type: ignore[type-abstract]
        cache_service: ICache = Deferred(ICache),  # type: ignore[type-abstract]
        event_bus: IEventBus = Deferred(IEventBus),  # type: ignore[type-abstract]
    ) -> None:
        """__init__ method"""
        _resolved = resolve_deferred(
            {
                "connection_manager": connection_manager,
                "cache_service": cache_service,
                "event_bus": event_bus,
            }
        )
        connection_manager, cache_service, event_bus = (
            _resolved[k]
            for k in (
                "connection_manager",
                "cache_service",
                "event_bus",
            )
        )
        self.connection_manager = connection_manager
        self.cache_service = cache_service
        self.event_bus = event_bus
        self.logger = get_logger("account_service")

    async def get_balance(self, exchange_name: str, use_cache: bool = True) -> dict[str, Any]:
        """Get account balance."""
        cache_key = f"balance:{exchange_name}"

        if use_cache:
            cached_data = await self.cache_service.get(cache_key)
            if cached_data is not None and isinstance(cached_data, dict):
                return dict(cached_data)

        connection = await self.connection_manager.get_connection(exchange_name)
        try:
            # Mock balance data
            balance_data = {
                "exchange": exchange_name,
                "balances": {
                    "BTC": {"free": 1.5, "locked": 0.5},
                    "USDT": {"free": 10000.0, "locked": 2000.0},
                },
                "timestamp": time.time(),
            }

            await self.cache_service.set(cache_key, balance_data, ttl=30)  # 30 seconds TTL
            await self.event_bus.publish_async("balance_updated", balance_data)

            return balance_data

        finally:
            await self.connection_manager.release_connection(exchange_name, connection)


__all__ = ["AccountService", "MarketDataService", "TradingService"]
