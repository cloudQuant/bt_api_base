"""Regression tests for SEC-06: Redis prefix-scoped clear (no flushdb), .env non-override & env var compatibility, and WebSocket global state isolation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
import websocket

from bt_api_base.core.services import CacheService
from bt_api_base.feeds.my_websocket_app import MyWebsocketApp
from bt_api_base.functions import utils as utils_mod


class _FakeRedis:
    def __init__(self) -> None:
        self.store: dict[str, str] = {"foreign_service:token": "keep_me"}
        self.flushdb_called = False
        self.closed = False

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def set(self, key: str, value: str) -> None:
        self.store[key] = value

    async def setex(self, key: str, _ttl: int, value: str) -> None:
        self.store[key] = value

    async def delete(self, *keys: str) -> None:
        for k in keys:
            self.store.pop(k, None)

    async def flushdb(self) -> None:
        self.flushdb_called = True
        self.store.clear()

    async def scan_iter(self, match: str = "*"):
        prefix = match[:-1] if match.endswith("*") else match
        for key in list(self.store):
            if key.startswith(prefix):
                yield key

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_sec06_cache_service_clear_only_deletes_prefixed_keys_never_flushdb() -> None:
    cache = CacheService(key_prefix="bt_test:")
    fake_redis = _FakeRedis()
    cache._redis_client = fake_redis

    await cache.set("ticker:BTC", {"p": 100}, ttl=30)
    assert "bt_test:ticker:BTC" in fake_redis.store
    assert await cache.get("ticker:BTC") == {"p": 100}

    await cache.clear()
    assert fake_redis.flushdb_called is False
    assert "bt_test:ticker:BTC" not in fake_redis.store
    assert fake_redis.store["foreign_service:token"] == "keep_me"

    await cache.aclose()
    assert fake_redis.closed is True


def test_sec06_read_account_config_preserves_injected_env_and_supports_canonical_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "BINANCE_API_KEY=dotenv_key\nBINANCE_SECRET=dotenv_secret\nOKX_PASSPHRASE=dotenv_pass\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(utils_mod, "get_package_path", lambda _name="bt_api_base": None)
    monkeypatch.setattr(utils_mod, "find_dotenv", lambda usecwd=True: str(dotenv_file))
    monkeypatch.setenv("BINANCE_API_KEY", "injected_prod_key")
    monkeypatch.delenv("BINANCE_SECRET", raising=False)
    monkeypatch.delenv("BINANCE_PASSWORD", raising=False)
    monkeypatch.delenv("OKX_PASSPHRASE", raising=False)
    monkeypatch.delenv("OKX_PASSWORD", raising=False)
    monkeypatch.setenv("IB_WEB_LOGIN_TIMEOUT", "bad_int")

    cfg = utils_mod.read_account_config()
    # Process env wins over .env by default
    assert cfg["binance"]["public_key"] == "injected_prod_key"
    # Canonical BINANCE_SECRET and OKX_PASSPHRASE are supported
    assert cfg["binance"]["private_key"] == "dotenv_secret"
    assert cfg["okx"]["passphrase"] == "dotenv_pass"
    # Malformed IB_WEB_LOGIN_TIMEOUT falls back safely to 180 instead of crashing
    assert cfg["ib_web"]["login_timeout"] == 180


def test_sec06_websocket_run_does_not_mutate_global_timeout_or_proxy_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://corp-proxy.example.invalid:8080")
    original_timeout = websocket.getdefaulttimeout()
    captured_kwargs: list[dict[str, Any]] = []

    app = MyWebsocketApp(
        wss_url="wss://example.invalid/ws",
        http_proxy_host="",
        ping_timeout=17,
        max_reconnect_attempts=1,
    )

    class _DummyWS:
        def run_forever(self, **kwargs: Any) -> None:
            captured_kwargs.append(kwargs)
            app._stop_event.set()

        def close(self) -> None:
            pass

    monkeypatch.setattr(app, "_create_websocket_app", lambda: _DummyWS())
    app.run()

    assert os.environ.get("HTTPS_PROXY") == "http://corp-proxy.example.invalid:8080"
    assert websocket.getdefaulttimeout() == original_timeout
    assert captured_kwargs and captured_kwargs[0]["http_no_proxy"] == ["*"]
