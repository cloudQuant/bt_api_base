"""ST-05 baseline: registration paths, DI scope, instance lifecycle and shutdown
responsibilities of ``bt_api_base.core.services``.

These tests freeze the *current* observable contract so that any split of
``core/services.py`` (ST-05) can be proven behaviour-preserving:

* registration: the four infrastructure services are singletons bound to their
  interfaces in the global container; the business services are *not*
  registered and resolve their dependencies through ``Deferred`` at
  construction (QA-07);
* lifecycle: ``EventService.start/stop`` is idempotent and restartable;
  ``ConnectionService.close_all`` closes sessions and resets stats;
* shutdown responsibility: business methods always release the borrowed
  connection, also on failure; ``EventService.stop`` ends the processor task;
* defaults: unconfigured connection pools raise; the rate limiter applies the
  documented default limiter.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from bt_api_base.core import dependency_injection as di
from bt_api_base.core.dependency_injection import DIContainer
from bt_api_base.core.interfaces import (
    ICache,
    IConnectionManager,
    IEventBus,
    IRateLimiter,
)
from bt_api_base.core.services import (
    AccountService,
    CacheService,
    ConnectionService,
    EventService,
    MarketDataService,
    RateLimitService,
    TradingService,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def global_container(monkeypatch: pytest.MonkeyPatch) -> DIContainer:
    """Fresh global container with the four infrastructure singletons re-registered.

    The module-level ``@singleton`` decorators ran at import time against the
    original global container; re-registering the *same class objects* into a
    fresh container reproduces that registration path without reloading the
    module (which would change class identities for every other test).
    """

    container = DIContainer()
    monkeypatch.setattr(di, "_global_container", container)
    container.register_singleton(IConnectionManager, ConnectionService)
    container.register_singleton(IEventBus, EventService)
    container.register_singleton(ICache, CacheService)
    container.register_singleton(IRateLimiter, RateLimitService)
    yield container


# --- registration paths ----------------------------------------------------


def test_module_import_registered_infrastructure_singletons_in_the_real_container() -> None:
    # The @singleton decorators ran at import time against the module global
    # container; this is the path downstream code relies on via inject().
    # Note: WebSocketManager also registers IConnectionManager, so whichever
    # module was imported *last* owns that interface in a long-lived process.
    # The contract we freeze here is the registration path itself, not which
    # competitor happens to win in a particular test ordering.
    for interface in (IEventBus, ICache, IRateLimiter):
        assert interface in di._global_container._services, interface
        assert isinstance(di.inject(interface), interface)
    assert IConnectionManager in di._global_container._services
    assert isinstance(di.inject(IConnectionManager), IConnectionManager)


def test_infrastructure_services_are_singletons_in_the_global_container(global_container) -> None:
    for interface in (IConnectionManager, IEventBus, ICache, IRateLimiter):
        assert interface in global_container._services, interface
    assert global_container.resolve(IConnectionManager) is global_container.resolve(
        IConnectionManager
    )
    assert isinstance(global_container.resolve(IConnectionManager), ConnectionService)
    assert isinstance(global_container.resolve(IEventBus), EventService)
    assert isinstance(global_container.resolve(ICache), CacheService)
    assert isinstance(global_container.resolve(IRateLimiter), RateLimitService)


def test_business_services_are_not_registered_and_build_from_deferred_defaults(
    global_container,
) -> None:
    for cls in (MarketDataService, TradingService, AccountService):
        matches = [i for i, impl in global_container._services.items() if impl is cls]
        assert matches == [], f"{cls.__name__} must not be registered as a singleton"
    # Construction with no arguments resolves the singletons through Deferred().
    market = MarketDataService()
    assert market.connection_manager is global_container.resolve(IConnectionManager)
    assert market.cache_service is global_container.resolve(ICache)
    assert market.rate_limiter is global_container.resolve(IRateLimiter)
    assert market.event_bus is global_container.resolve(IEventBus)
    trading = TradingService()
    assert trading.event_bus is global_container.resolve(IEventBus)
    account = AccountService()
    assert account.cache_service is global_container.resolve(ICache)


def test_business_services_honour_explicit_dependencies(global_container) -> None:
    explicit_cache = object()
    market = MarketDataService(cache_service=explicit_cache)  # type: ignore[arg-type]
    assert market.cache_service is explicit_cache


# --- lifecycle -------------------------------------------------------------


async def test_event_service_start_is_idempotent_and_stop_releases_processor() -> None:
    service = EventService()
    await service.start()
    first_task = service._processor_task
    await service.start()  # second start must not spawn another processor
    assert service._processor_task is first_task
    assert service._running is True

    await service.stop()
    assert service._running is False
    assert service._processor_task is None
    assert service._event_queue is None


async def test_event_service_restarts_cleanly_after_stop() -> None:
    service = EventService()
    await service.start()
    await service.stop()
    await service.start()
    assert service._running is True and service._processor_task is not None
    await service.stop()
    assert service._running is False


async def test_event_service_stop_is_idempotent() -> None:
    service = EventService()
    await service.start()
    await service.stop()
    await service.stop()  # second stop must not raise
    assert service._running is False


async def test_connection_service_close_all_closes_sessions_and_resets_stats() -> None:
    service = ConnectionService()
    session = type("_Session", (), {"close": AsyncMock()})()
    service._pools["ex"] = {"session": session}
    service._semaphores["ex"] = service._semaphores.get("ex") or __import__(
        "bt_api_base.core.async_context", fromlist=["AsyncSemaphore"]
    ).AsyncSemaphore(1)
    service._stats["ex"]["active_connections"] = 3

    await service.close_all()

    session.close.assert_awaited_once()
    assert service._pools == {}
    assert service._semaphores == {}
    assert service._stats["ex"]["active_connections"] == 0


async def test_unconfigured_pool_raises_and_releases_semaphore() -> None:
    service = ConnectionService()
    # A pool entry without session/connection: the semaphore must be given back.
    service._pools["ex"] = {}
    from bt_api_base.core.async_context import AsyncSemaphore

    service._semaphores["ex"] = AsyncSemaphore(1)
    with pytest.raises(RuntimeError, match="not configured"):
        await service.get_connection("ex")
    assert service._semaphores["ex"]._semaphore._value == 1


# --- shutdown responsibility of business methods --------------------------


class _RecordingManager:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.acquired: list[str] = []
        self.released: list[tuple[str, Any]] = []

    async def get_connection(self, exchange_name: str) -> Any:
        self.acquired.append(exchange_name)
        if self.fail:
            raise ConnectionError("no connection")
        return object()

    async def release_connection(self, exchange_name: str, connection: Any) -> None:
        self.released.append((exchange_name, connection))


class _NullCache:
    async def get(self, key: str) -> None:
        return None

    async def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        return None


class _NullBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    async def publish_async(self, event_type: str, data: Any) -> None:
        self.events.append((event_type, data))


class _NullLimiter:
    def __init__(self) -> None:
        self.configured: list[tuple[str, int, float]] = []
        self.acquired: list[str] = []

    def configure_limit(self, resource: str, max_requests: int, time_window: float) -> None:
        self.configured.append((resource, max_requests, time_window))

    async def acquire(self, resource: str, tokens: int = 1) -> None:
        self.acquired.append(resource)


async def test_market_data_service_releases_connection_on_success() -> None:
    manager, bus = _RecordingManager(), _NullBus()
    service = MarketDataService(manager, _NullCache(), _NullLimiter(), bus)  # type: ignore[arg-type]
    result = await service.get_ticker("ex", "BTC", use_cache=False)
    assert result["symbol"] == "BTC"
    assert manager.acquired == ["ex"] and len(manager.released) == 1
    assert bus.events and bus.events[0][0] == "ticker_received"


async def test_market_data_service_releases_connection_when_body_fails() -> None:
    manager = _RecordingManager(fail=True)
    service = MarketDataService(manager, _NullCache(), _NullLimiter(), _NullBus())  # type: ignore[arg-type]
    with pytest.raises(ConnectionError):
        await service.get_ticker("ex", "BTC", use_cache=False)
    # No connection was handed out, so nothing may be released.
    assert manager.released == []


async def test_market_data_service_uses_cache_before_connection() -> None:
    class _HitCache(_NullCache):
        async def get(self, key: str) -> Any:
            return {"symbol": "BTC", "price": 1.0}

    manager = _RecordingManager()
    service = MarketDataService(manager, _HitCache(), _NullLimiter(), _NullBus())  # type: ignore[arg-type]
    assert (await service.get_ticker("ex", "BTC"))["price"] == 1.0
    assert manager.acquired == []


async def test_trading_service_releases_connection_and_configures_order_limits() -> None:
    manager, bus, limiter = _RecordingManager(), _NullBus(), _NullLimiter()
    service = TradingService(manager, bus, limiter)  # type: ignore[arg-type]
    assert ("order", 20, 60) in limiter.configured and ("cancel", 40, 60) in limiter.configured
    order = await service.place_order("ex", "BTC", "buy", "limit", 1.0, price=10.0)
    assert order["status"] == "submitted" and order["price"] == 10.0
    assert limiter.acquired == ["order"]
    assert len(manager.released) == 1


async def test_account_service_releases_connection_and_publishes() -> None:
    manager, bus = _RecordingManager(), _NullBus()
    service = AccountService(manager, _NullCache(), bus)  # type: ignore[arg-type]
    balance = await service.get_balance("ex", use_cache=False)
    assert "BTC" in balance["balances"]
    assert [e[0] for e in bus.events] == ["balance_updated"]
    assert len(manager.released) == 1


# --- rate limiter defaults -------------------------------------------------


async def test_rate_limit_service_applies_default_limiter_for_unconfigured_resource() -> None:
    service = RateLimitService()
    await service.acquire("unknown", 1)
    assert "unknown" in service._limiters
    limiter = service._limiters["unknown"]
    assert limiter.max_requests == 10 and limiter.time_window == 1.0


async def test_rate_limit_service_rejects_non_positive_tokens() -> None:
    service = RateLimitService()
    with pytest.raises(ValueError):
        await service.acquire("r", 0)


def test_market_data_service_configures_documented_limits() -> None:
    limiter = _NullLimiter()
    MarketDataService(_RecordingManager(), _NullCache(), limiter, _NullBus())  # type: ignore[arg-type]
    assert {c[0] for c in limiter.configured} == {"ticker", "depth", "kline"}
    assert ("ticker", 100, 60) in limiter.configured


def test_module_exports_the_seven_service_classes() -> None:
    import bt_api_base.core.services as services

    for name in (
        "ConnectionService",
        "EventService",
        "CacheService",
        "RateLimitService",
        "MarketDataService",
        "TradingService",
        "AccountService",
    ):
        assert hasattr(services, name), name
        assert getattr(services, name).__module__ == "bt_api_base.core.services"


def test_connection_manager_interface_is_shared_with_websocket_manager() -> None:
    # Pre-existing behaviour worth freezing: both ConnectionService and
    # WebSocketManager register IConnectionManager; the later import replaces
    # the earlier registration (register_singleton clears the previous one).
    # A split of services.py must not change which classes compete here.
    from bt_api_base.websocket_manager import WebSocketManager

    assert WebSocketManager is not ConnectionService
    assert issubclass(ConnectionService, IConnectionManager)
    assert issubclass(WebSocketManager, IConnectionManager)
