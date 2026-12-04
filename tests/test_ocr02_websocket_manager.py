"""Regression tests for OCR-02: WebSocketManager frame resilience, reconnect restore, and config validation."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from unittest.mock import Mock

import pytest
from websockets import ConnectionClosed

from bt_api_base.core.async_context import AsyncTaskGroup
from bt_api_base.exceptions import WebSocketError
from bt_api_base.websocket_manager import (
    Subscription,
    WebSocketConfig,
    WebSocketConnection,
    WebSocketManager,
)

pytestmark = pytest.mark.asyncio


class _QueuedWs:
    def __init__(self, frames: list[str] | None = None, *, fail_send: bool = False) -> None:
        self._frames: deque[str] = deque(frames or [])
        self.sent: list[str] = []
        self.fail_send = fail_send
        self.closed = False

    async def recv(self) -> str:
        if self._frames:
            return self._frames.popleft()
        raise ConnectionClosed(None, None)

    async def send(self, payload: str) -> None:
        if self.fail_send:
            raise OSError("send failed")
        self.sent.append(payload)

    async def close(self) -> None:
        self.closed = True


def test_ocr02_websocket_config_rejects_bools_and_non_finite_intervals() -> None:
    base = {"url": "wss://example.invalid/ws", "exchange_name": "OKX"}
    for bad in (
        {"max_connections": True},
        {"max_reconnect_attempts": False},
        {"message_queue_size": True},
        {"heartbeat_interval": True},
        {"heartbeat_interval": float("nan")},
        {"heartbeat_interval": float("inf")},
        {"reconnect_interval": False},
        {"reconnect_interval": float("nan")},
    ):
        with pytest.raises(ValueError):
            WebSocketConfig(**base, **bad)  # type: ignore[arg-type]


async def test_ocr02_process_messages_survives_array_scalar_and_malformed_arg_frames() -> None:
    received: list[dict] = []
    config = WebSocketConfig(
        url="wss://example.invalid/ws",
        exchange_name="OKX",
        max_reconnect_attempts=0,
    )
    conn = WebSocketConnection(config, "okx_0")
    conn._running = True
    conn._connected = True
    conn._subscriptions["s1"] = Subscription(
        id="s1",
        topic="tickers",
        symbol="BTC-USDT",
        params={},
        callback=lambda msg: received.append(msg),
    )
    conn._websocket = _QueuedWs(
        [
            json.dumps([{"e": "24hrTicker"}]),
            json.dumps("pong"),
            json.dumps({"arg": None, "data": []}),
            json.dumps({"arg": {"channel": "tickers", "instId": "BTC-USDT"}, "data": [{"last": "1"}]}),
        ]
    )

    await asyncio.wait_for(conn._process_messages(), timeout=1.0)
    assert len(received) == 1
    assert received[0]["data"] == [{"last": "1"}]

    # Also verify BINANCE non-string stream field does not raise AttributeError.
    b_cfg = WebSocketConfig(
        url="wss://example.invalid/ws",
        exchange_name="BINANCE",
        max_reconnect_attempts=0,
    )
    b_conn = WebSocketConnection(b_cfg, "bin_0")
    assert b_conn._extract_topic_symbol({"stream": 12345, "data": {}}) == (None, None)


async def test_ocr02_get_connection_restores_subscriptions_on_disconnected_pool_slot(
    monkeypatch,
) -> None:
    import bt_api_base.websocket_manager as ws_mod

    sockets: list[_QueuedWs] = []

    async def fake_connect(*_args, **_kwargs):
        sock = _QueuedWs()
        sockets.append(sock)
        return sock

    monkeypatch.setattr(ws_mod.websockets, "connect", fake_connect)

    manager = WebSocketManager.__new__(WebSocketManager)
    manager.logger = Mock()
    manager.event_bus = Mock()
    manager._pools = {}
    manager._pool_configs = {}
    manager._pool_locks = {}
    manager._round_robin = {"OKX": 0}  # type: ignore[assignment]
    manager._task_group = AsyncTaskGroup()

    cfg = WebSocketConfig(
        url="wss://example.invalid/ws",
        exchange_name="OKX",
        max_connections=1,
        max_reconnect_attempts=0,
    )
    await manager.add_exchange(cfg)

    dead_conn = WebSocketConnection(cfg, "OKX_0")
    dead_conn._connected = False
    dead_conn._subscriptions["sub1"] = Subscription("sub1", "tickers", "BTC-USDT", {})
    dead_conn._subscription_count["tickers"] = 1
    manager._pools["OKX"].append(dead_conn)

    reconnected = await manager.get_connection("OKX")
    assert reconnected is dead_conn
    assert reconnected.connected is True
    assert len(sockets) == 1
    assert [json.loads(frame) for frame in sockets[0].sent] == [
        {"op": "subscribe", "args": [{"channel": "tickers", "instId": "BTC-USDT"}]}
    ]
    await manager.close_all()


async def test_ocr02_get_connection_disconnects_slot_when_subscription_restore_fails(
    monkeypatch,
) -> None:
    import bt_api_base.websocket_manager as ws_mod

    async def fake_connect(*_args, **_kwargs):
        return _QueuedWs(fail_send=True)

    monkeypatch.setattr(ws_mod.websockets, "connect", fake_connect)

    manager = WebSocketManager.__new__(WebSocketManager)
    manager.logger = Mock()
    manager.event_bus = Mock()
    manager._pools = {}
    manager._pool_configs = {}
    manager._pool_locks = {}
    manager._round_robin = {"OKX": 0}  # type: ignore[assignment]
    manager._task_group = AsyncTaskGroup()

    cfg = WebSocketConfig(
        url="wss://example.invalid/ws",
        exchange_name="OKX",
        max_connections=1,
        max_reconnect_attempts=0,
    )
    await manager.add_exchange(cfg)

    dead_conn = WebSocketConnection(cfg, "OKX_0")
    dead_conn._connected = False
    dead_conn._subscriptions["sub1"] = Subscription("sub1", "tickers", "BTC-USDT", {})
    dead_conn._subscription_count["tickers"] = 1
    manager._pools["OKX"].append(dead_conn)

    with pytest.raises(WebSocketError):
        await manager.get_connection("OKX")
    assert dead_conn.connected is False
    assert dead_conn.running is False
    await manager.close_all()
