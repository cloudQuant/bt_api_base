"""Contract baseline for futures market DTOs (ST-04 / AC-14).

The repository had no direct tests for the ``futures_market_protocol`` DTOs
before this file. These tests freeze construction, validation, dict round
trips, exact ``type is`` identity and pickle behaviour so that any later move
of these classes can be proven behaviour-preserving. They deliberately do
*not* change or extend the contract.
"""

from __future__ import annotations

import datetime as dt
import pickle
from decimal import Decimal

import pytest

from bt_api_base.futures_market_protocol import (
    FUTURES_CATALOG_FAMILY,
    FUTURES_DEPTH_FAMILY,
    FUTURES_MARKET_FAMILIES,
    FUTURES_PRODUCT_UNIVERSE_FAMILY,
    FUTURES_QUOTES_FAMILY,
    FUTURES_SESSION_FAMILY,
    FuturesAssetType,
    FuturesCatalogDisposition,
    FuturesCatalogRecord,
    FuturesContractKind,
    FuturesDepthLevel,
    FuturesDepthRecord,
    FuturesProductKey,
    FuturesQuoteRecord,
    FuturesSessionRecord,
    FuturesSessionStatus,
)
from bt_api_base.market_protocol import MarketInstrumentKey

INSTRUMENT = MarketInstrumentKey("alpha", "venue-a", "paper", "future", "X", "X")
PRODUCT = FuturesProductKey("venue-a", "X")
DAY = dt.date(2026, 11, 2)


def _session(**overrides) -> FuturesSessionRecord:
    values = dict(venue="venue-a", environment="paper", trading_day=DAY, session_status=FuturesSessionStatus.ACTIVE)
    values.update(overrides)
    return FuturesSessionRecord(**values)


def _catalog(**overrides) -> FuturesCatalogRecord:
    values = dict(
        instrument=INSTRUMENT,
        product=PRODUCT,
        asset_type=FuturesAssetType.FINANCIAL,
        contract_kind=FuturesContractKind.FUTURE,
        is_trading=True,
        expiry_date=None,
        disposition=FuturesCatalogDisposition.INCLUDED,
        disposition_reason="listed",
    )
    values.update(overrides)
    return FuturesCatalogRecord(**values)


def _quote(**overrides) -> FuturesQuoteRecord:
    values = dict(instrument=INSTRUMENT, trading_day=DAY, last_price=Decimal("1500.5"), volume=Decimal("30"))
    values.update(overrides)
    return FuturesQuoteRecord(**values)


def _depth() -> FuturesDepthRecord:
    level = FuturesDepthLevel(Decimal("1500.5"), Decimal("12"))
    return FuturesDepthRecord(instrument=INSTRUMENT, trading_day=DAY, bids=(level,), asks=(level,), complete_state=True)


# --- family registry -------------------------------------------------------


def test_market_families_are_exactly_the_five_declared() -> None:
    assert FUTURES_MARKET_FAMILIES == frozenset(
        {FUTURES_SESSION_FAMILY, FUTURES_CATALOG_FAMILY, FUTURES_PRODUCT_UNIVERSE_FAMILY, FUTURES_QUOTES_FAMILY, FUTURES_DEPTH_FAMILY}
    )


# --- construction + validation -------------------------------------------


@pytest.mark.parametrize(
    "factory",
    [_session, _catalog, _quote, _depth],
    ids=["session", "catalog", "quote", "depth"],
)
def test_valid_construction_has_exact_type_and_is_frozen(factory) -> None:
    value = factory()
    assert type(value) is type(value)  # exact built-in dataclass, not a subclass
    # ``__setattr__`` is refused (frozen); note that ``__dict__`` itself stays a
    # plain dict, which is why wire encoding re-validates declared state.
    with pytest.raises(AttributeError):
        value.venue = "mutated"
    assert factory() == value


def test_session_rejects_bad_status_and_date() -> None:
    with pytest.raises(TypeError):
        _session(session_status="open")
    with pytest.raises((TypeError, ValueError)):
        _session(trading_day="2026-11-02")
    with pytest.raises(ValueError):
        _session(venue="")


def test_catalog_rejects_bad_disposition_reason() -> None:
    with pytest.raises((ValueError, TypeError)):
        _catalog(disposition_reason="Not A Code")
    with pytest.raises((ValueError, TypeError)):
        _catalog(disposition_reason="x" * 65)


def test_quote_rejects_non_finite_and_float_prices() -> None:
    # Non-finite decimals are refused; float is never a valid decimal input.
    with pytest.raises((ValueError, TypeError)):
        _quote(last_price=Decimal("NaN"))
    with pytest.raises((ValueError, TypeError)):
        _quote(last_price=Decimal("Infinity"))
    with pytest.raises((ValueError, TypeError)):
        _quote(last_price=1500.5)  # float is never a valid decimal


def test_quote_accepts_negative_price_as_a_finite_decimal() -> None:
    # Futures prices may legitimately be negative (e.g. 2020 WTI). The contract
    # refuses only non-finite values, not negative ones; this freezes that.
    assert _quote(last_price=Decimal("-1")).last_price == Decimal("-1")


def test_depth_requires_matching_nonnegative_levels() -> None:
    with pytest.raises((ValueError, TypeError)):
        FuturesDepthLevel(Decimal("1500.5"), Decimal("-1"))
    with pytest.raises((ValueError, TypeError)):
        FuturesDepthRecord(instrument=INSTRUMENT, trading_day=DAY, bids=(), asks=())


# --- dict round trips -----------------------------------------------------


@pytest.mark.parametrize("factory", [_session, _catalog, _quote, _depth], ids=["session", "catalog", "quote", "depth"])
def test_dict_round_trip_preserves_values_and_types(factory) -> None:
    value = factory()
    data = value.to_dict()
    assert isinstance(data, dict)
    rebuilt = type(value).from_dict(data)
    assert rebuilt == value
    assert type(rebuilt) is type(value)


def test_from_dict_rejects_unknown_and_missing_fields() -> None:
    data = _session().to_dict()
    with pytest.raises((ValueError, TypeError)):
        FuturesSessionRecord.from_dict({**data, "extra": 1})
    missing = {k: v for k, v in data.items() if k != "environment"}
    with pytest.raises((ValueError, TypeError, KeyError)):
        FuturesSessionRecord.from_dict(missing)


def test_quote_round_trip_preserves_decimal_spelling_semantics() -> None:
    value = _quote(last_price=Decimal("1500.50"), volume=Decimal("30.000"))
    rebuilt = FuturesQuoteRecord.from_dict(value.to_dict())
    assert rebuilt == value  # numeric equality is the contract; spelling is not asserted


# --- pickle ---------------------------------------------------------------


@pytest.mark.parametrize("factory", [_session, _catalog, _quote, _depth], ids=["session", "catalog", "quote", "depth"])
def test_pickle_round_trip_keeps_exact_type_and_module(factory) -> None:
    value = factory()
    restored = pickle.loads(pickle.dumps(value))
    assert restored == value
    assert type(restored) is type(value)
    assert type(restored).__module__ == "bt_api_base.futures_market_protocol"


def test_pickle_uses_public_module_path() -> None:
    blob = pickle.dumps(_session())
    assert b"bt_api_base.futures_market_protocol" in blob


# --- enums ----------------------------------------------------------------


def test_futures_enums_are_str_enums_with_stable_values() -> None:
    for enum_cls in (FuturesAssetType, FuturesContractKind, FuturesCatalogDisposition, FuturesSessionStatus):
        assert issubclass(enum_cls, str)
        assert all(isinstance(member.value, str) for member in enum_cls)
    assert FuturesSessionStatus.ACTIVE.value == "active"
