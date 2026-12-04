"""— 。

API Key，CTP  Broker/User/Password，IB  TWS .
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

__all__ = [
    "AuthConfig",
    "CryptoAuthConfig",
    "CtpAuthConfig",
    "IbAuthConfig",
    "IbWebAuthConfig",
]


def _require_non_empty_str(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


def _validate_port(port: int, field_name: str = "port") -> int:
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        raise ValueError(f"{field_name} must be in range 1-65535")
    return port


def _validate_url(value: str, field_name: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{field_name} must be a valid http/https URL")
    return value


def _validate_tcp_front(value: str, field_name: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "tcp" or not parsed.hostname or parsed.port is None:
        raise ValueError(f"{field_name} must be a valid tcp://host:port address")
    return value


class AuthConfig:
    """."""

    def __init__(self, exchange: str, asset_type: str = "SWAP", **kwargs: Any) -> None:
        """__init__ method"""
        self.exchange = _require_non_empty_str(exchange, "exchange")
        self.asset_type = _require_non_empty_str(asset_type, "asset_type")

    def get_exchange_name(self) -> str:
        """get_exchange_name method"""
        return f"{self.exchange}___{self.asset_type}"

    def to_dict(self, *, redact_secrets: bool = False) -> dict[str, Any]:
        """to_dict method"""
        raw = {k: v for k, v in self.__dict__.items() if not k.startswith("_")}
        if not redact_secrets:
            return raw
        from bt_api_base.feeds.transport_safety import sanitize_value

        sanitized: dict[str, Any] = sanitize_value(raw)
        return sanitized

    def to_redacted_dict(self) -> dict[str, Any]:
        """Return a dictionary representation with all credential fields redacted."""
        return self.to_dict(redact_secrets=True)

    def __repr__(self) -> str:
        safe = self.to_dict(redact_secrets=True)
        fields = ", ".join(f"{k}={v!r}" for k, v in safe.items())
        return f"{type(self).__name__}({fields})"


class CryptoAuthConfig(AuthConfig):
    """（Binance, OKX ）."""

    def __init__(
        self,
        exchange: str,
        asset_type: str = "SWAP",
        public_key: str | None = None,
        private_key: str | None = None,
        passphrase: str | None = None,
        **kwargs: Any,
    ) -> None:
        """__init__ method"""
        super().__init__(exchange, asset_type, **kwargs)
        if public_key is not None:
            public_key = _require_non_empty_str(public_key, "public_key")
        if private_key is not None:
            private_key = _require_non_empty_str(private_key, "private_key")
        if public_key is None and private_key is not None:
            raise ValueError("public_key is required when private_key is provided")
        if private_key is None and public_key is not None:
            raise ValueError("private_key is required when public_key is provided")
        self.public_key = public_key
        self.private_key = private_key
        self.passphrase = (
            _require_non_empty_str(passphrase, "passphrase") if passphrase is not None else None
        )


class CtpAuthConfig(AuthConfig):
    """CTP ."""

    def __init__(
        self,
        exchange: str = "CTP",
        asset_type: str = "FUTURE",
        broker_id: str = "",
        user_id: str = "",
        password: str = "",
        auth_code: str = "",
        app_id: str = "",
        md_front: str = "",
        td_front: str = "",
        product_info: str = "",
        **kwargs: Any,
    ) -> None:
        """__init__ method"""
        super().__init__(exchange, asset_type, **kwargs)
        self.broker_id = _require_non_empty_str(broker_id, "broker_id")
        self.user_id = _require_non_empty_str(user_id, "user_id")
        self.password = _require_non_empty_str(password, "password")
        self.auth_code = auth_code
        self.app_id = app_id
        self.md_front = _validate_tcp_front(md_front, "md_front")
        self.td_front = _validate_tcp_front(td_front, "td_front")
        self.product_info = product_info


class IbAuthConfig(AuthConfig):
    """Interactive Brokers ."""

    def __init__(
        self,
        exchange: str = "IB",
        asset_type: str = "STK",
        host: str = "127.0.0.1",
        port: int = 7497,
        client_id: int = 1,
        **kwargs: Any,
    ) -> None:
        """__init__ method"""
        super().__init__(exchange, asset_type, **kwargs)
        self.host = _require_non_empty_str(host, "host")
        self.port = _validate_port(port, "port")
        if isinstance(client_id, bool) or not isinstance(client_id, int) or client_id < 0:
            raise ValueError("client_id must be a non-negative integer")
        self.client_id = client_id


class IbWebAuthConfig(AuthConfig):
    """Interactive Brokers Web API ."""

    def __init__(
        self,
        exchange: str = "IB_WEB",
        asset_type: str = "STK",
        base_url: str = "https://localhost:5000",
        account_id: str | None = None,
        access_token: str | None = None,
        client_id: str | None = None,
        private_key_path: str | None = None,
        verify_ssl: bool = True,
        proxies: dict[str, str] | None = None,
        timeout: int = 10,
        cookies: dict[str, str] | None = None,
        cookie_source: str | None = None,
        cookie_browser: str = "chrome",
        cookie_path: str = "/sso",
        **kwargs: Any,
    ) -> None:
        """__init__ method"""
        super().__init__(exchange, asset_type, **kwargs)
        self.base_url = _validate_url(base_url, "base_url")
        self.account_id = account_id
        self.access_token = access_token
        self.client_id = client_id
        self.private_key_path = private_key_path
        if type(verify_ssl) is not bool:
            raise ValueError("verify_ssl must be a bool")
        self.verify_ssl = verify_ssl
        self.proxies = proxies
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        self.timeout = timeout
        self.cookies = cookies
        self.cookie_source = cookie_source
        self.cookie_browser = cookie_browser
        self.cookie_path = cookie_path
