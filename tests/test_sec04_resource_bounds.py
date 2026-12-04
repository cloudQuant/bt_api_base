"""Regression tests for SEC-04: bounded decompression, IP rate-limit buckets, wire containers, and Retry-After."""

from __future__ import annotations

import asyncio
import zlib

import msgpack
import pytest

import bt_api_base.feeds.feed as feed_mod
from bt_api_base.error import UnifiedRateLimitError
from bt_api_base.feeds.feed import Feed
from bt_api_base.feeds.http_client import HttpClient
from bt_api_base.rate_limiter import RateLimiter, RateLimitRule, RateLimitScope, RateLimitType
from bt_api_base.service_protocol import WireErrorCode, WireValidationError, decode_envelope
from bt_api_base.websocket_manager import WebSocketConfig, WebSocketConnection, _decompress_bounded


def test_sec04_bounded_zlib_decompression_and_corrupt_frame_handling() -> None:
    valid = zlib.compress(b'{"event":"subscribe"}')
    assert _decompress_bounded(valid, max_bytes=128) == b'{"event":"subscribe"}'

    oversized = zlib.compress(b"x" * 512)
    with pytest.raises(ValueError, match="exceeds maximum allowed size"):
        _decompress_bounded(oversized, max_bytes=64)

    # Corrupt zlib frame inside _process_messages is caught without crashing the task.
    config = WebSocketConfig(url="wss://example.invalid/ws", exchange_name="GENERIC")
    conn = WebSocketConnection(config, connection_id="c_zlib")

    class _CorruptThenCloseWs:
        def __init__(self) -> None:
            self.calls = 0

        async def recv(self) -> bytes:
            self.calls += 1
            if self.calls == 1:
                return b"\x78\x9c\xff\xff\xff"
            conn._running = False
            return b'{"event":"subscribe"}'

    conn._running = True
    conn._websocket = _CorruptThenCloseWs()
    asyncio.run(conn._process_messages())
    assert conn._stats["messages_received"] == 2


def test_sec04_ip_scoped_rate_limiter_caps_bucket_count_with_lru() -> None:
    rule = RateLimitRule(
        name="ip_rule",
        type=RateLimitType.SLIDING_WINDOW,
        interval=60,
        limit=5,
        scope=RateLimitScope.IP,
    )
    limiter = RateLimiter([rule], max_ip_buckets=3)
    for idx in range(10):
        assert limiter.acquire("GET", "/ping", client_ip=f"198.51.100.{idx}") is True

    assert len(limiter._limiters) == 3
    assert ("ip_rule", "198.51.100.9") in limiter._limiters
    assert ("ip_rule", "198.51.100.0") not in limiter._limiters


def test_sec04_service_protocol_rejects_oversized_container_fanout() -> None:
    # Array header declaring 70,000 nil elements (< 1 MiB wire size, > 65,536 container cap).
    oversized_array_frame = cast_bytes = msgpack.packb(
        {"contract": "x", "header": {}, "payload": {"items": [None] * 66000}},
        use_bin_type=True,
    )
    assert len(cast_bytes) < 100_000
    with pytest.raises(WireValidationError) as exc_info:
        decode_envelope(oversized_array_frame)
    assert exc_info.value.code is WireErrorCode.INVALID_JSON


def test_sec04_retry_after_bounds_negative_nonfinite_and_excessive_values(monkeypatch) -> None:
    client = HttpClient(venue="TEST")

    for bad_header in ("-5", "nan", "inf", "-inf"):
        class _Resp:
            status_code = 429
            headers = {"Retry-After": bad_header}

            @staticmethod
            def json():
                return {"code": 429}

        err = client._handle_error(_Resp())
        assert isinstance(err, UnifiedRateLimitError)
        assert err.retry_after is None

    client.close()

    slept: list[float] = []
    monkeypatch.setattr(feed_mod._time, "sleep", lambda s: slept.append(s))
    feed = Feed(exchange_name="TEST")

    huge_err = UnifiedRateLimitError(venue="TEST")
    huge_err.retry_after = 999999.0
    feed._retry_backoff(0, huge_err)

    neg_err = UnifiedRateLimitError(venue="TEST")
    neg_err.retry_after = -3.0
    feed._retry_backoff(0, neg_err)

    nan_err = UnifiedRateLimitError(venue="TEST")
    nan_err.retry_after = float("nan")
    feed._retry_backoff(0, nan_err)

    assert slept == [60.0, 0.5, 0.5]
