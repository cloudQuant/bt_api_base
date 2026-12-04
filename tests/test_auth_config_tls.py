"""Regression tests for SEC-02: TLS verification enabled by default in IbWebAuthConfig."""

from __future__ import annotations

import pytest

import bt_api_base.functions.utils as utils_mod
from bt_api_base.auth_config import IbWebAuthConfig


def test_ib_web_auth_config_enables_tls_verification_by_default() -> None:
    cfg = IbWebAuthConfig(base_url="https://api.example.invalid/v1")
    assert cfg.verify_ssl is True

    explicit_local = IbWebAuthConfig(base_url="https://localhost:5000", verify_ssl=False)
    assert explicit_local.verify_ssl is False

    with pytest.raises(ValueError, match="verify_ssl must be a bool"):
        IbWebAuthConfig(verify_ssl="false")  # type: ignore[arg-type]


def test_read_account_config_defaults_ib_web_verify_ssl_true(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("IB_WEB_VERIFY_SSL", raising=False)
    monkeypatch.setattr(utils_mod, "load_dotenv", lambda *_a, **_kw: False)
    monkeypatch.setattr(utils_mod, "find_dotenv", lambda **_kw: "")

    config = utils_mod.read_account_config()
    assert config["ib_web"]["verify_ssl"] is True

    monkeypatch.setenv("IB_WEB_VERIFY_SSL", "false")
    config_disabled = utils_mod.read_account_config()
    assert config_disabled["ib_web"]["verify_ssl"] is False
