"""Regression tests for OCR-12: state-aware memoization of wire_codec_v1.schema_digest."""

from __future__ import annotations

import json
from copy import deepcopy
from unittest.mock import patch

import pytest

import bt_api_base.wire_codec_v1 as codec
from bt_api_base.account_protocol import AccountKey
from bt_api_base.execution_command_wire_protocol import StrategyCommandResult
from bt_api_base.wire_codec_v1 import (
    decode_typed_part,
    encode_typed_part,
    schema_digest,
)

EXPECTED_DIGEST = "1c32637948404e3c529d5f1f799d9a83ac4b84409950e9b7651ac4c363b08af5"


def test_ocr12_schema_digest_matches_golden_and_hits_cache_on_steady_state() -> None:
    codec._SCHEMA_DIGEST_CACHE = None
    with patch.object(json, "dumps", wraps=json.dumps) as spy_dumps:
        first = schema_digest()
        assert first == EXPECTED_DIGEST
        assert spy_dumps.call_count == 1

        # Subsequent calls in steady state must NOT rebuild or JSON-serialize the registry.
        for _ in range(50):
            assert schema_digest() == EXPECTED_DIGEST
        assert spy_dumps.call_count == 1


def test_ocr12_schema_digest_invalidates_on_attribute_swap_and_deep_inplace_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline = schema_digest()
    assert baseline == EXPECTED_DIGEST

    # 1. Attribute replacement (e.g. _COST_DECIMALS / SUPPORTED_MINOR)
    monkeypatch.setattr(codec, "_COST_DECIMALS", ("quantity", "cost_basis"))
    changed_attr = schema_digest()
    assert changed_attr != baseline
    monkeypatch.undo()
    assert schema_digest() == baseline

    # 2. Deep in-place nested dict/list mutation inside _ACCOUNT_WIRE_SEMANTICS
    saved_semantics = deepcopy(codec._ACCOUNT_WIRE_SEMANTICS)
    try:
        codec._ACCOUNT_WIRE_SEMANTICS["position"]["sides"].append("synthetic")
        changed_inplace = schema_digest()
        assert changed_inplace != baseline
    finally:
        codec._ACCOUNT_WIRE_SEMANTICS.clear()
        codec._ACCOUNT_WIRE_SEMANTICS.update(saved_semantics)
    assert schema_digest() == baseline


def test_ocr12_typed_part_hot_path_avoids_repeated_registry_serialization() -> None:
    account = AccountKey("alpha", "venue-a", "paper", "acct-1", None)
    result_obj = StrategyCommandResult(
        account_key=account,
        route="route-1",
        strategy_ref="strat-1",
        run_id="run-1",
        request_id="req-1",
        idempotency_key="idem-1",
        operation="submit",
        outcome="accepted",
        provider_order_ref="ord-1",
        reason_code=None,
        observed_at_utc_ns=1_800_000_000_000_000_000,
        source_precision_ns=1_000_000,
        command_fingerprint="a" * 64,
    )
    # Warm up digest cache once
    assert schema_digest() == EXPECTED_DIGEST

    real_sha256 = codec.hashlib.sha256
    digest_recomputes = 0

    def _counting_sha256(data: bytes = b""):
        nonlocal digest_recomputes
        if b'"account_wire_semantics"' in data:
            digest_recomputes += 1
        return real_sha256(data)

    with patch.object(codec.hashlib, "sha256", side_effect=_counting_sha256):
        for _ in range(25):
            part = encode_typed_part("strategy_result", result_obj)
            rebuilt = decode_typed_part(part, kind="strategy_result")
            assert rebuilt == result_obj

    assert digest_recomputes == 0
