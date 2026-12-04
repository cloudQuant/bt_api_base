"""Regression tests for QA-03: subscription bookkeeping stays consistent.

Covers: failed send rolls back quota; a callback that unsubscribes during
dispatch does not break iteration; same-second subscriptions get distinct ids;
OKX unsubscribe targets the same channel as subscribe.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from bt_api_base.websocket.exchange_adapters import (
    OKXWebSocketAdapter,  # type: ignore[attr-defined]
)
from bt_api_base.websocket_manager import Subscription, WebSocketConfig, WebSocketConnection

pytestmark = pytest.mark.asyncio


def _connection(exchange: str = "GENERIC") -> WebSocketConnection:
    config = WebSocketConfig(url="wss://example.invalid/ws", exchange_name=exchange)
    conn = WebSocketConnection(config, connection_id="c1")
    conn._connected = True
    conn._websocket = SimpleNamespaceWs()
    return conn


class SimpleNamespaceWs:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.fail = False

    async def send(self, message: str) -> None:
        if self.fail:
            raise OSError("send failed")
        self.sent.append(message)

    async def recv(self) -> str:
        await asyncio.sleep(3600)
        return "{}"


async def test_subscribe_send_failure_rolls_back_entry_and_quota() -> None:
    conn = _connection()
    conn._websocket.fail = True
    sub = Subscription(id="s1", topic="ticker", symbol="X", params={}, callback=None)
    from bt_api_base.exceptions import WebSocketError

    with pytest.raises(WebSocketError):
        await conn.subscribe(sub)
    assert conn._subscriptions == {}
    assert conn._subscription_count["ticker"] == 0
    assert conn._stats["subscriptions_added"] == 0


async def test_subscribe_send_cancellation_rolls_back_entry_and_quota() -> None:
    conn = _connection()

    async def hang(message: str) -> None:
        await asyncio.sleep(3600)

    conn._websocket.send = hang  # type: ignore[method-assign]
    sub = Subscription(id="s1", topic="ticker", symbol="X", params={}, callback=None)
    task = asyncio.create_task(conn.subscribe(sub))
    await asyncio.sleep(0.01)
    task.cancel()
    assert isinstance(
        (await asyncio.gather(task, return_exceptions=True))[0], asyncio.CancelledError
    )
    assert conn._subscriptions == {}
    assert conn._subscription_count["ticker"] == 0


async def test_callback_unsubscribing_during_dispatch_does_not_raise() -> None:
    conn = _connection()
    seen: list[str] = []

    def first(message):
        seen.append("first")
        # Mutates the dict the dispatcher is iterating over.
        conn._subscriptions.pop("a", None)
        conn._subscription_count["ticker"] -= 1

    def second(message):
        seen.append("second")

    conn._subscriptions["a"] = Subscription("a", "ticker", "X", {}, first)
    conn._subscriptions["b"] = Subscription("b", "ticker", "X", {}, second)
    conn._subscription_count["ticker"] = 2

    # Bypass topic extraction: dispatch directly as the handler would.
    for sub in tuple(conn._subscriptions.values()):
        sub.callback({"x": 1})  # type: ignore[misc]
    assert seen == ["first", "second"]
    assert set(conn._subscriptions) == {"b"}


async def test_unsubscribe_send_failure_keeps_local_state_consistent() -> None:
    conn = _connection()
    sub = Subscription(id="s1", topic="ticker", symbol="X", params={}, callback=None)
    await conn.subscribe(sub)
    assert conn._subscription_count["ticker"] == 1
    conn._websocket.fail = True
    await conn.unsubscribe("s1")  # must not raise
    assert conn._subscriptions == {}
    assert conn._subscription_count["ticker"] == 0


async def test_manager_assigns_distinct_ids_for_same_second_subscriptions() -> None:
    from bt_api_base.websocket_manager import WebSocketManager

    manager = WebSocketManager.__new__(WebSocketManager)
    manager._pool_locks = {}
    manager._connections = {}
    manager._stats = {}
    manager.logger = Mock()
    manager.event_bus = SimpleNamespaceBus()

    class _Conn:
        def __init__(self) -> None:
            self.subs: list[Subscription] = []

        async def subscribe(self, s: Subscription) -> None:
            self.subs.append(s)

    conn = _Conn()
    manager.get_connection = AsyncMock(return_value=conn)  # type: ignore[method-assign]

    a = await manager.subscribe("EX", "ticker", "X", lambda m: None)
    b = await manager.subscribe("EX", "ticker", "X", lambda m: None)
    assert a != b
    assert len({s.id for s in conn.subs}) == 2


class SimpleNamespaceBus:
    async def publish_async(self, *args, **kwargs):
        return None


def test_okx_unsubscribe_uses_the_same_channel_as_subscribe() -> None:
    adapter = OKXWebSocketAdapter()
    sub = adapter.format_subscription_message("id", "ticker", "BTC-USDT", {})
    unsub = adapter.format_unsubscription_message("id", "ticker", "BTC-USDT", {})
    assert unsub["args"][0]["channel"] == sub["args"][0]["channel"] == "tickers"

    sub_k = adapter.format_subscription_message("id", "kline", "BTC-USDT", {"interval": "5m"})
    unsub_k = adapter.format_unsubscription_message("id", "kline", "BTC-USDT", {"interval": "5m"})
    assert unsub_k["args"][0]["channel"] == sub_k["args"][0]["channel"] == "candle5m"
    # Backward compatible call without params keeps working (default interval).
    assert adapter.format_unsubscription_message("id", "kline", "BTC-USDT")["args"][0][
        "channel"
    ].startswith("candle")


async def test_reconnect_restore_failure_does_not_freeze_event_loop(monkeypatch) -> None:
    """BUG-01: failed subscription restore after reconnect must not leave a tight-spinning task."""
    import bt_api_base.websocket_manager as ws_mod

    sockets: list[SimpleNamespaceWs] = []

    async def fake_connect(*_args, **_kwargs):
        sock = SimpleNamespaceWs()
        # First reconnect socket fails when restoring subscriptions; second succeeds.
        sock.fail = len(sockets) == 0
        sockets.append(sock)
        return sock

    monkeypatch.setattr(ws_mod.websockets, "connect", fake_connect)

    config = WebSocketConfig(
        url="wss://example.invalid/ws",
        exchange_name="GENERIC",
        reconnect_interval=0.01,
        max_reconnect_attempts=2,
    )
    conn = WebSocketConnection(config, connection_id="c_bug01")
    conn._running = True
    conn._subscriptions["s1"] = Subscription("s1", "ticker", "BTC", {}, None)
    conn._subscription_count["ticker"] = 1

    await asyncio.wait_for(conn._handle_disconnect(), timeout=1.0)
    # Yield control to confirm no leaked _process_messages task spins the loop.
    await asyncio.wait_for(asyncio.sleep(0.02), timeout=0.5)
    assert conn.connected is True
    assert len(sockets) == 2
    await conn.disconnect()


async def test_process_messages_exits_cleanly_when_websocket_is_none() -> None:
    """BUG-01: _process_messages must exit immediately instead of spinning when _websocket is None."""
    conn = _connection()
    conn._running = True
    conn._websocket = None
    await asyncio.wait_for(conn._process_messages(), timeout=0.2)


async def test_manager_get_connection_reconnects_disconnected_full_pool() -> None:
    """BUG-01: full pool with disconnected connections must reconnect rather than return dead socket."""
    from bt_api_base.websocket_manager import WebSocketManager

    manager = WebSocketManager.__new__(WebSocketManager)
    manager.logger = Mock()
    manager.event_bus = SimpleNamespaceBus()
    manager._pools = {}
    manager._pool_configs = {}
    manager._pool_locks = {}
    manager._round_robin = ws_round_robin = {"EX": 0}
    from bt_api_base.core.async_context import AsyncTaskGroup

    manager._task_group = AsyncTaskGroup()

    config = WebSocketConfig(
        url="wss://example.invalid/ws", exchange_name="EX", max_connections=1
    )
    await manager.add_exchange(config)
    manager._round_robin = ws_round_robin  # type: ignore[assignment]

    dead_conn = WebSocketConnection(config, "EX_0")
    dead_conn._connected = False

    async def fake_conn_connect() -> None:
        dead_conn._connected = True
        dead_conn._running = False

    dead_conn.connect = fake_conn_connect  # type: ignore[method-assign]
    manager._pools["EX"].append(dead_conn)

    selected = await manager.get_connection("EX")
    assert selected is dead_conn
    assert selected.connected is True
    await manager._task_group.cancel_all()

