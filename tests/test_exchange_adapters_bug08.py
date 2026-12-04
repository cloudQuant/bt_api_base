"""Regression tests for BUG-08: WebSocket adapter rate limits, OKX empty fields, factory init and zlib levels."""

from __future__ import annotations

import asyncio
import zlib

import pytest

from bt_api_base.exceptions import RateLimitError
from bt_api_base.websocket.exchange_adapters import (
    ExchangeCredentials,
    GenericWebSocketAdapter,
    OKXWebSocketAdapter,
    WebSocketAdapterFactory,
)
from bt_api_base.websocket_manager import WebSocketConfig, WebSocketConnection


def test_bug08_unlisted_topic_rate_limit_raises_rate_limit_error() -> None:
    adapter = GenericWebSocketAdapter("TEST")
    adapter._subscription_counts["account_custom"] = 100
    with pytest.raises(RateLimitError, match="100/100"):
        asyncio.run(adapter.check_rate_limits("account_custom"))


def test_bug08_okx_adapter_handles_missing_channel_and_empty_strings() -> None:
    adapter = OKXWebSocketAdapter()
    assert adapter.extract_topic_symbol({"arg": {}}) == (None, None)
    assert adapter._convert_okx_channel_to_generic(None) == ""

    normalized = adapter.normalize_message(
        {
            "arg": {"channel": "tickers", "instId": "BTC-USDT"},
            "data": [
                {
                    "last": "65000.5",
                    "vol24h": "",
                    "high24h": "",
                    "low24h": None,
                    "chg": "",
                    "ts": "",
                }
            ],
        }
    )
    assert normalized["topic"] == "ticker"
    assert normalized["symbol"] == "BTC-USDT"
    assert normalized["last_price"] == 65000.5
    assert normalized["change_24h"] == 0.0
    assert isinstance(normalized["timestamp"], int)


def test_bug08_factory_passes_exchange_name_to_custom_subclass_init() -> None:
    class _CustomAdapter(GenericWebSocketAdapter):
        def __init__(
            self, exchange_name: str, credentials: ExchangeCredentials | None = None
        ) -> None:
            super().__init__(exchange_name, credentials)
            self.custom_flag = True

    WebSocketAdapterFactory.register_adapter("CUSTOM_EX", _CustomAdapter)
    try:
        created = WebSocketAdapterFactory.create_adapter("CUSTOM_EX___SWAP")
        assert isinstance(created, _CustomAdapter)
        assert created.exchange_name == "CUSTOM_EX___SWAP"
        assert created.custom_flag is True
    finally:
        WebSocketAdapterFactory._adapters.pop("CUSTOM_EX", None)


def test_bug08_websocket_manager_decompresses_all_zlib_levels() -> None:
    config = WebSocketConfig(url="wss://example.invalid/ws", exchange_name="BINANCE")
    conn = WebSocketConnection(config, connection_id="c_zlib_lvl")
    received: list[dict] = []
    from bt_api_base.websocket_manager import Subscription

    conn._subscriptions["s1"] = Subscription(
        id="s1",
        topic="ticker",
        symbol="BTCUSDT",
        params={},
        callback=lambda msg: received.append(msg),
    )

    payload = b'{"stream":"btcusdt@ticker","data":{"c":"100"}}'
    frames = [zlib.compress(payload, level=1), zlib.compress(payload, level=9)]
    assert frames[0][:2] == b"\x78\x01"
    assert frames[1][:2] == b"\x78\xda"

    class _ZlibWs:
        def __init__(self) -> None:
            self.idx = 0

        async def recv(self) -> bytes:
            if self.idx >= len(frames):
                conn._running = False
                return b'{"event":"unsubscribe"}'
            frame = frames[self.idx]
            self.idx += 1
            return frame

    conn._running = True
    conn._websocket = _ZlibWs()
    asyncio.run(conn._process_messages())
    assert len(received) == 2
