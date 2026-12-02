"""Regression tests for QA-09: CEX URL requirement is the same for omitted and empty values."""

from __future__ import annotations

import pytest

from bt_api_base.config_loader import ConnectionConfig, ExchangeConfig

pydantic = pytest.importorskip("pydantic")


def _config(**overrides) -> dict:
    base = {
        "id": "demoex",
        "display_name": "Demo",
        "venue_type": "cex",
        "connection": {"type": "http"},
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize("style", ["omitted", "null", "empty-maps", "blank-values"])
def test_cex_http_without_usable_url_is_rejected(style: str) -> None:
    data = _config()
    if style == "null":
        data["base_urls"] = None
    elif style == "empty-maps":
        data["base_urls"] = {"rest": {}, "wss": {}}
    elif style == "blank-values":
        data["base_urls"] = {"rest": {"public": "   "}}
    with pytest.raises(pydantic.ValidationError, match="base_urls"):
        ExchangeConfig(**data)


def test_cex_http_with_rest_url_is_accepted() -> None:
    config = ExchangeConfig(**_config(base_urls={"rest": {"public": "https://api.example"}}))
    assert config.base_urls is not None
    assert config.base_urls.rest["public"] == "https://api.example"


def test_cex_websocket_with_wss_url_only_is_accepted() -> None:
    config = ExchangeConfig(
        **_config(
            connection={"type": "websocket"},
            base_urls={"wss": {"market": "wss://stream.example"}},
        )
    )
    assert config.base_urls is not None


def test_cex_spi_venue_may_omit_base_urls() -> None:
    # CTP-style venues are locally deployed; they never had a base URL.
    config = ExchangeConfig(**_config(connection={"type": "spi"}))
    assert config.base_urls is None


def test_dex_and_broker_may_omit_base_urls() -> None:
    for venue in ("dex", "broker"):
        config = ExchangeConfig(**_config(venue_type=venue))
        assert config.base_urls is None


def test_explicit_empty_base_urls_for_non_cex_is_tolerated() -> None:
    # The requirement is CEX-specific; other venue types keep permissive defaults.
    config = ExchangeConfig(**_config(venue_type="dex", base_urls={"rest": {}}))
    assert config.base_urls is not None and config.base_urls.rest == {}


def test_connection_type_is_validated_as_before() -> None:
    with pytest.raises(pydantic.ValidationError):
        ExchangeConfig(**_config(connection={"type": "tws"}))
    assert ConnectionConfig(type="http").type == "http"
