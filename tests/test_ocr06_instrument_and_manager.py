"""Regression tests for OCR-06: timezone-aware Instrument datetimes and InstrumentManager index consistency."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from bt_api_base.containers.instrument import AssetType, Instrument
from bt_api_base.instrument_manager import InstrumentManager


def test_ocr06_instrument_handles_timezone_aware_expiry_and_delist_time() -> None:
    past_utc = datetime.now(UTC) - timedelta(hours=2)
    future_utc = datetime.now(UTC) + timedelta(hours=2)

    expired = Instrument(
        internal="BTC-2506",
        venue="BINANCE___FUTURE",
        venue_symbol="BTCUSDT_250627",
        asset_type=AssetType.FUTURE,
        expiry=past_utc,
        delist_time=past_utc,
    )
    assert expired.is_expired is True
    assert expired.is_listed is False

    active = Instrument(
        internal="BTC-2612",
        venue="BINANCE___FUTURE",
        venue_symbol="BTCUSDT_261225",
        asset_type=AssetType.FUTURE,
        expiry=future_utc,
        delist_time=future_utc,
    )
    assert active.is_expired is False
    assert active.is_listed is True


def test_ocr06_instrument_manager_evicts_venue_symbol_collisions_and_uses_exact_filters() -> None:
    mgr = InstrumentManager()
    old_inst = Instrument(
        internal="BTC-SWAP-OLD",
        venue="BINANCE___SWAP",
        venue_symbol="BTCUSDT",
        asset_type=AssetType.SWAP,
        underlying="BTC",
    )
    new_inst = Instrument(
        internal="BTC-SWAP-NEW",
        venue="BINANCE___SWAP",
        venue_symbol="BTCUSDT",
        asset_type=AssetType.SWAP,
        underlying="BTC",
    )
    mgr.register(old_inst)
    mgr.register(new_inst)

    assert mgr.count() == 1
    assert mgr.get("BTC-SWAP-OLD") is None
    assert mgr.get("BTC-SWAP-NEW") is new_inst
    assert mgr.get_by_venue("BINANCE___SWAP", "BTCUSDT") is new_inst
    assert mgr.find(underlying="BTC") == [new_inst]

    # Empty string filters must return [] rather than bypassing the filter.
    assert mgr.find(venue="") == []
    assert mgr.find(underlying="") == []
    assert mgr.find(venue="BINANCE___SWAP", underlying="BTC") == [new_inst]
