"""Regression tests for SEC-03: redaction of cookies, sessions, auth_code, AuthConfig repr and WS URLs."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import httpx
import pytest

from bt_api_base.auth_config import CtpAuthConfig, IbWebAuthConfig
from bt_api_base.exceptions import RequestFailedError, WebSocketError
from bt_api_base.feeds.http_client import HttpClient
from bt_api_base.feeds.transport_safety import is_sensitive_key, sanitize_value
from bt_api_base.websocket_manager import WebSocketConfig, WebSocketConnection


def test_sec03_sensitive_keys_and_mapping_redaction() -> None:
    assert is_sensitive_key("Cookie") is True
    assert is_sensitive_key("Set-Cookie") is True
    assert is_sensitive_key("session_id") is True
    assert is_sensitive_key("auth_code") is True

    cookie_secret = "cookie-token-must-not-leak"
    auth_code_secret = "ctp-auth-code-must-not-leak"
    cleaned = sanitize_value(
        {
            "Cookie": f"sid={cookie_secret}",
            "Set-Cookie": f"sid={cookie_secret}; HttpOnly",
            "auth_code": auth_code_secret,
        }
    )
    assert cookie_secret not in str(cleaned)
    assert auth_code_secret not in str(cleaned)


def test_sec03_auth_config_repr_and_redacted_dict_mask_secrets() -> None:
    auth_code_secret = "ctp-auth-code-must-not-leak"
    cookie_secret = "cookie-token-must-not-leak"

    ctp_cfg = CtpAuthConfig(
        broker_id="9999",
        user_id="user01",
        password="ctp-password-secret",
        auth_code=auth_code_secret,
        md_front="tcp://127.0.0.1:10211",
        td_front="tcp://127.0.0.1:10201",
    )
    assert "ctp-password-secret" not in repr(ctp_cfg)
    assert auth_code_secret not in repr(ctp_cfg)
    assert auth_code_secret not in str(ctp_cfg.to_redacted_dict())
    assert ctp_cfg.to_dict()["auth_code"] == auth_code_secret

    ib_cfg = IbWebAuthConfig(
        access_token="ib-oauth-secret",
        cookies={"x_sess": cookie_secret},
    )
    assert "ib-oauth-secret" not in repr(ib_cfg)
    assert cookie_secret not in repr(ib_cfg)


def test_sec03_http_client_and_ws_connection_redact_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    cookie_secret = "cookie-token-must-not-leak"
    client = object.__new__(HttpClient)
    client._venue = "TEST"
    client._sync_client = Mock()
    client._sync_client.request.side_effect = httpx.ConnectError(f"failed sid={cookie_secret}")

    with pytest.raises(RequestFailedError) as exc_info:
        client.request("GET", "https://example.invalid/account", cookies={"sid": cookie_secret})
    assert cookie_secret not in str(exc_info.value)

    import bt_api_base.websocket_manager as ws_mgr_mod

    listen_key = "listen-key-secret-value"
    ws_url = f"wss://demo-fstream.binance.com/ws/{listen_key}"
    ws_conn = WebSocketConnection(
        WebSocketConfig(url=ws_url, exchange_name="BINANCE"), connection_id="c_sec03"
    )

    async def fail_ws_connect(*_a, **_kw):
        raise OSError(f"handshake failed for {ws_url}")

    monkeypatch.setattr(ws_mgr_mod.websockets, "connect", fail_ws_connect)
    with pytest.raises(WebSocketError) as ws_exc:
        asyncio.run(ws_conn.connect())
    assert listen_key not in str(ws_exc.value)
