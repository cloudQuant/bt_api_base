"""Regression tests for OCR-05: thread-safe _frozen_variant and defensive get_all_data copies."""

from __future__ import annotations

import threading

from bt_api_base.containers.accounts.account import AccountData
from bt_api_base.containers.auto_init_mixin import (
    _FROZEN_VARIANTS,
    AutoInitMixin,
    _frozen_variant,
    container_class,
)
from bt_api_base.containers.fundingrates.funding_rate import FundingRateData
from bt_api_base.containers.greeks.greeks import GreeksData
from bt_api_base.containers.incomes.income import IncomeData
from bt_api_base.containers.liquidations.liquidation import LiquidationData
from bt_api_base.containers.markprices.mark_price import MarkPriceData


class _AccountImpl(AccountData):
    def init_data(self) -> _AccountImpl:
        self.exchange_name = "OKX"
        self.balances = ["USDT"]
        self.positions = ["BTC-USDT-SWAP"]
        return self


class _FundingImpl(FundingRateData):
    def init_data(self) -> _FundingImpl:
        self.exchange_name = "BINANCE"
        self.current_funding_rate = 0.0001
        return self


class _IncomeImpl(IncomeData):
    def init_data(self) -> _IncomeImpl:
        self.exchange_name = "BINANCE"
        self.income_value = 12.5
        return self


class _MarkPriceImpl(MarkPriceData):
    def init_data(self) -> _MarkPriceImpl:
        self.exchange_name = "BINANCE"
        self.mark_price = 50000.0
        return self


def test_ocr05_concurrent_frozen_variant_creation_produces_single_class() -> None:
    class _DynamicContainer(AutoInitMixin):
        def init_data(self) -> _DynamicContainer:
            return self

    _FROZEN_VARIANTS.pop(_DynamicContainer, None)
    barrier = threading.Barrier(8)
    variants: list[type] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        v = _frozen_variant(_DynamicContainer)
        with lock:
            variants.append(v)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    assert len({id(v) for v in variants}) == 1
    inst = _DynamicContainer().freeze()
    assert container_class(inst) is _DynamicContainer


def test_ocr05_all_six_containers_return_defensive_copies_from_get_all_data() -> None:
    acct = _AccountImpl({}, True)
    snap_acct = acct.get_all_data()
    snap_acct["exchange_name"] = "TAMPERED"
    snap_acct["balances"].append("FAKE")
    snap_acct["positions"].append("FAKE")
    assert acct.get_all_data()["exchange_name"] == "OKX"
    assert acct.get_all_data()["balances"] == ["USDT"]
    assert acct.get_all_data()["positions"] == ["BTC-USDT-SWAP"]
    assert acct.balances == ["USDT"]

    # Also verify frozen AccountData still works cleanly
    acct.freeze()
    frozen_snap = acct.get_all_data()
    frozen_snap["balances"].append("MUTATED")
    assert acct.get_all_data()["balances"] == ["USDT"]

    fr = _FundingImpl({}, True)
    fr.get_all_data()["exchange_name"] = "TAMPERED"
    assert fr.get_all_data()["exchange_name"] == "BINANCE"

    inc = _IncomeImpl({}, True)
    inc.get_all_data()["income_value"] = -999.0
    assert inc.get_all_data()["income_value"] == 12.5

    mp = _MarkPriceImpl({}, True)
    mp.get_all_data()["mark_price"] = -1.0
    assert mp.get_all_data()["mark_price"] == 50000.0

    greeks = GreeksData({"x": 1}, True)
    greeks.exchange_name = "DERIBIT"
    greeks.get_all_data()["exchange_name"] = "TAMPERED"
    assert greeks.get_all_data()["exchange_name"] == "DERIBIT"

    liq = LiquidationData({"x": 1}, True)
    liq.exchange_name = "OKX"
    liq.get_all_data()["exchange_name"] = "TAMPERED"
    assert liq.get_all_data()["exchange_name"] == "OKX"
