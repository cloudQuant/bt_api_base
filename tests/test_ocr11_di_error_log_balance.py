"""Regression tests for OCR-11: DI circular detection, ErrorTranslator 8xxx, SpdLogManager, and balance_projection."""

from __future__ import annotations

import threading
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from bt_api_base.balance_projection import project_balance_rows
from bt_api_base.core import dependency_injection as di_mod
from bt_api_base.error import (
    ErrorCategory,
    ErrorTranslator,
    UnifiedAuthError,
    UnifiedErrorCode,
    UnifiedRateLimitError,
)
from bt_api_base.functions.log_message import SpdLogManager


class _CycleA:
    def __init__(self, b: _CycleB) -> None:
        self.b = b


class _CycleB:
    def __init__(self, a: _CycleA) -> None:
        self.a = a


def test_ocr11_inject_method_propagates_circular_dependency_on_optional_parameter() -> None:
    di_mod._global_container.clear()
    try:
        di_mod._global_container.register_transient(_CycleA, _CycleA)
        di_mod._global_container.register_transient(_CycleB, _CycleB)

        @di_mod.inject_method
        def _handler(svc: _CycleA | None = None) -> object:
            return svc

        # Note: use direct annotation _CycleA with a default value so DI resolves _CycleA.
        @di_mod.inject_method
        def _handler_concrete(svc: _CycleA = None) -> object:  # type: ignore[assignment]
            return svc

        with pytest.raises(ValueError, match="Circular dependency detected"):
            _handler_concrete()
    finally:
        di_mod._global_container.clear()


def test_ocr11_error_translator_8xxx_categories_and_empty_response_preservation() -> None:
    assert ErrorTranslator._get_category(UnifiedErrorCode.API_ERROR) is ErrorCategory.API
    assert ErrorTranslator._get_category(UnifiedErrorCode.ORDER_ERROR) is ErrorCategory.ORDER
    assert ErrorTranslator._get_category(UnifiedErrorCode.TRADE_ERROR) is ErrorCategory.TRADE
    assert ErrorTranslator._get_category(UnifiedErrorCode.ACCOUNT_ERROR) is ErrorCategory.ACCOUNT

    rl = UnifiedRateLimitError(venue="BINANCE", response={})
    assert rl.raw_response == {}

    auth = UnifiedAuthError(venue="OKX", response=[])
    assert auth.raw_response == []


def test_ocr11_spdlog_manager_dynamic_env_traversal_guard_and_thread_safety(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BT_API_LOG_DIR", str(tmp_path))
    mgr = SpdLogManager(file_name="dynamic_dir.log", logger_name="ocr11-dyn")
    assert mgr.file_name == str(tmp_path / "dynamic_dir.log")
    assert not tmp_path.exists() or not (tmp_path / "dynamic_dir.log").exists()

    for bad_name in ("", "../outside.log", "sub/../../escape.log", "a\\b.log", "bad\x00.log"):
        with pytest.raises(ValueError, match="Invalid log file_name"):
            SpdLogManager(file_name=bad_name)

    results: list[object] = []
    barrier = threading.Barrier(8)

    def _worker() -> None:
        barrier.wait()
        inst = SpdLogManager(
            file_name=str(tmp_path / "concurrent.log"),
            logger_name="ocr11-concurrent",
        ).create_logger()
        results.append(inst)

    threads = [threading.Thread(target=_worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=2.0)

    assert len(results) == 8
    assert len({id(r) for r in results}) == 1
    for handler in list(results[0].handlers):  # type: ignore[attr-defined]
        results[0].removeHandler(handler)  # type: ignore[attr-defined]
        handler.close()


def test_ocr11_project_balance_rows_handles_explicit_empty_nested_list_and_objects() -> None:
    policy = SimpleNamespace(
        balance_nested_fields=("details", "balances"),
        balance_fields={
            "currency": ("ccy", "asset"),
            "cash": ("availBal",),
            "value": ("eq",),
            "wallet": ("cashBal",),
            "unrealized": ("upl",),
            "margin_used": ("frozenBal",),
            "account_id": ("acctId",),
        },
    )

    def _pick(mapping: dict, *keys: str, default=None):
        for k in keys:
            if k in mapping and mapping[k] is not None:
                return mapping[k]
        return default

    def _dec(val, default=None):
        if val is None or val == "":
            return Decimal(str(default)) if default is not None else None
        return Decimal(str(val))

    # Explicit empty nested list on the first field must NOT fall back to the outer envelope!
    rows_empty = project_balance_rows(
        [{"totalEq": "0", "details": []}],
        "OKX",
        policy,
        to_dict=dict,
        pick=_pick,
        decimal_number=_dec,
    )
    assert rows_empty == []

    # Non-dict object items are converted via to_dict before nested field lookup.
    class _ObjRow:
        def __init__(self, payload: dict) -> None:
            self._payload = payload

    rows_obj = project_balance_rows(
        [_ObjRow({"details": [{"ccy": "USDT", "availBal": "100", "eq": "105"}]})],
        "OKX",
        policy,
        to_dict=lambda item: item._payload if isinstance(item, _ObjRow) else dict(item),
        pick=_pick,
        decimal_number=_dec,
    )
    assert len(rows_obj) == 1
    assert rows_obj[0]["currency"] == "USDT"
    assert rows_obj[0]["cash"] == Decimal("100")
    assert rows_obj[0]["equity"] == Decimal("105")
