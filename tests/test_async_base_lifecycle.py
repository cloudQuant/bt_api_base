"""Regression tests for BUG-03: AsyncBase thread shutdown and HTTP status handling."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from bt_api_base.error import ServerError, UnifiedAuthError, UnifiedRateLimitError
from bt_api_base.feeds.feed import Feed
from bt_api_base.functions.async_base import AsyncBase


def test_bug03_async_base_and_feed_release_terminates_background_thread() -> None:
    base = AsyncBase()
    thread = base._loop_thread
    assert thread is not None and thread.is_alive()

    base.close()
    assert not thread.is_alive()

    feed = Feed(exchange_name="TEST")
    feed_thread = feed._loop_thread
    assert feed_thread is not None and feed_thread.is_alive()

    feed.disconnect()
    assert not feed_thread.is_alive()


def test_bug03_async_http_request_propagates_status_errors() -> None:
    class _Ctx:
        def __init__(self, status: int, body: object, headers: dict[str, str] | None = None):
            self.status = status
            self._body = body
            self.headers = headers or {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def json(self, content_type=None):
            if isinstance(self._body, Exception):
                raise self._body
            return self._body

        async def text(self) -> str:
            return "non-json-error"

    transport = object.__new__(AsyncBase)
    transport.exchange_name = "TEST"
    transport.async_proxy = None

    # 429 raises UnifiedRateLimitError with parsed Retry-After
    transport.session = SimpleNamespace(
        closed=False,
        get=lambda *_a, **_kw: _Ctx(429, {"msg": "slow down"}, {"Retry-After": "3"}),
    )
    with pytest.raises(UnifiedRateLimitError) as rl_exc:
        asyncio.run(transport.async_http_request("GET", "https://example.invalid/v1"))
    assert rl_exc.value.retry_after == 3.0

    # Non-JSON 401 raises UnifiedAuthError instead of generic JSONDecodeError
    transport.session = SimpleNamespace(
        closed=False,
        get=lambda *_a, **_kw: _Ctx(401, ValueError("not json")),
    )
    with pytest.raises(UnifiedAuthError):
        asyncio.run(transport.async_http_request("GET", "https://example.invalid/v1"))

    # 503 raises ServerError
    transport.session = SimpleNamespace(
        closed=False,
        get=lambda *_a, **_kw: _Ctx(503, {"msg": "overloaded"}),
    )
    with pytest.raises(ServerError):
        asyncio.run(transport.async_http_request("GET", "https://example.invalid/v1"))
