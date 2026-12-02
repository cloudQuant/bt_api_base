#!/usr/bin/env python
"""Capture or verify wire v1 golden samples across package versions (AC-01, AC-10).

Usage (run from *outside* the repository so the installed package is used):

    python compat_probe.py --mode capture --manifest OUT/manifest.json --output OUT/
    python compat_probe.py --mode verify  --manifest IN/manifest.json --output OUT/

``capture`` runs inside the baseline environment. For every ``_KINDS`` entry it
builds one valid sample object with the baseline package, encodes it with the
baseline ``encode_message`` (the encoder always emits ``SUPPORTED_MINOR``; it
has no minor argument) and records the raw bytes, sha256, schema digest and a
plain-data rendering of the decoded payload. Typed-part kinds also get a typed
part, and the account RPC map (which bypasses ``_KINDS``) is captured too.

A fixed list of *rejection* mutations is replayed against the baseline decoder
so the refusal code the baseline actually produces is what gets recorded. The
candidate must reproduce every recorded code; strictness must not regress.

``verify`` runs inside the candidate environment. It re-hashes every file,
replays every sample through the candidate decoder, re-encodes stream frames
and compares bytes, and writes ``verify_report.json``. It never modifies the
manifest.

Exit codes: 0 pass, 1 verification failure, 2 argument error.

The sample builders are deliberately self-contained: this script must run in
an isolated environment where only the built wheel is installed (no ``tests/``).
Set ``PROBE_SOURCE_COMMIT`` to the producing commit for provenance.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as _dt
import hashlib
import importlib.metadata
import json
import os
import platform
import sys
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

PROBE_VERSION = 1

# Kinds the decoder fences by envelope minor (wire_codec_v1.decode_message).
_FENCED_BY_MINOR: dict[str, int] = {
    "account": 2,
    "account_position": 2,
    "account_open_order": 2,
    "execution_order": 3,
    "execution_trade": 3,
    "strategy_account_book": 4,
    "strategy_submit": 5,
    "strategy_cancel": 5,
    "strategy_result": 5,
}

# ---------------------------------------------------------------------------
# Sample builders (self-contained; the values mirror the repository's wire
# tests so golden bytes match what the suite exercises).
# ---------------------------------------------------------------------------

_TIME = "2026-11-02T02:00:00Z"


def _account_observation(*, canonical_decimals: bool = False):
    """Build the account sample.

    ``canonical_decimals=True`` spells every decimal the way ``canonical_decimal``
    would (``"100"`` not ``"100.00"``, ``"-2.5"`` not ``"-2.500"``). The
    account RPC map (``account_observation_to_typed_map``) refuses any other
    spelling with ``WIRE_DECIMAL_NONCANONICAL``; the stream/typed-part path
    canonicalises instead. Both behaviours are part of the contract.
    """

    from bt_api_base.account_protocol import (
        AccountBalance,
        AccountKey,
        AccountObservation,
        AccountOpenOrder,
        AccountPosition,
        AccountResourceKey,
        AccountValuation,
    )
    from bt_api_base.market_protocol import MarketInstrumentKey

    total, locked = ("100", "0") if canonical_decimals else ("100.00", "0.00")
    quantity = "-2.5" if canonical_decimals else "-2.500"
    order_qty, order_filled = ("2", "0.5") if canonical_decimals else ("2.00", "0.50")
    limit_price = "10.25" if canonical_decimals else "10.250"
    equity = "100" if canonical_decimals else "100.00"
    account = AccountKey("alpha", "venue-a", "paper", "account-a", None)
    resource = AccountResourceKey("future", "pool")
    instrument = MarketInstrumentKey("alpha", "venue-a", "paper", "future", "x", "X")
    position = AccountPosition(
        resource, instrument, "net", quantity, "contracts", None, None, _TIME
    )
    balance = AccountBalance(resource, "USD", total, None, locked, _TIME)
    order = AccountOpenOrder(
        resource,
        instrument,
        "id-1",
        "buy",
        "net",
        "limit",
        "partially_filled",
        order_qty,
        order_filled,
        "contracts",
        _TIME,
        _TIME,
        client_order_id=None,
        limit_price=limit_price,
        stop_price=None,
        price_currency="USD",
        reduce_only=None,
    )
    return AccountObservation(
        account,
        "snapshot-1",
        (resource,),
        (balance,),
        (position,),
        AccountValuation("USD", None, equity, _TIME),
        _TIME,
        _TIME,
        "multi_query",
        True,
        False,
        open_orders=(order,),
        open_orders_complete=True,
    )


def _tick():
    from bt_api_base.market_protocol import MarketInstrumentKey
    from bt_api_base.market_tick_protocol import (
        MarketClockQuality,
        MarketFreshnessStatus,
        MarketTickPayload,
    )

    return MarketTickPayload(
        instrument=MarketInstrumentKey("alpha", "venue-a", "paper", "future", "x", "X"),
        last_price=1500.5,
        bid_price=1500.0,
        ask_price=1501.0,
        bid_size=10.0,
        ask_size=12.0,
        lower_limit=1400.0,
        upper_limit=1600.0,
        turnover=123456789.25,
        open_interest=5000.0,
        delta_volume=3.0,
        cumulative_volume=12345.0,
        volume_complete=True,
        volume_quality="CONTINUOUS",
        continuity_status="continuous",
        trading_date="2026-11-02",
        event_session_date="2026-11-02",
        provider_event_time_utc="2026-11-02T02:00:00.500000Z",
        event_time_provenance="provider_reported",
        received_at_utc="2026-11-02T02:00:00.600000Z",
        received_monotonic_ns=123456789,
        provider_source="ctp.native.md",
        quality_contract_ref="ctp.quote.v2",
        provider_connection_generation=1,
        provider_sequence=7,
        provider_subscription_epoch=1,
        clock_domain_id="clock-domain-1",
        clock_source_session_id="clock-session-1",
        clock_source="ctp.exchange",
        source_clock_quality=MarketClockQuality.VERIFIED,
        receive_clock_quality=MarketClockQuality.VERIFIED,
        source_clock_error_ms=1.0,
        receive_clock_error_ms=1.0,
        freshness_status=MarketFreshnessStatus.FRESH,
        freshness_reason_codes=(),
        execution_eligible=True,
        quality_flags=("A",),
    )


def _bar():
    from bt_api_base.market_history_protocol import MarketBar

    return MarketBar(
        open_time_utc="2026-11-02T02:00:00Z",
        close_time_utc="2026-11-02T02:01:00Z",
        open="1500",
        high="1502.5",
        low="1499",
        close="1501",
        volume="30",
        open_interest=None,
    )


def _fill():
    from bt_api_base.paper_fill_protocol import MANAGED_PAPER_FILL_V2_FIELDS

    fill = {name: f"v-{name}" for name in MANAGED_PAPER_FILL_V2_FIELDS}
    fill.update(
        schema="managed_paper_fill.v2",
        match_time_ns=1_700_000_000_000_000_000,
        event_sequence=7,
        quote_cursor=3,
        quantity="1.250",
        price="10.02",
        commission="0.0125",
    )
    return fill


def _execution_order():
    from bt_api_base.execution_query_protocol import ExecutionOrderRecord

    sample = _account_observation().positions[0]
    return ExecutionOrderRecord(
        resource=sample.resource,
        instrument=sample.instrument,
        order_id="opaque-order",
        client_order_id=None,
        intent_binding="unresolved",
        side="buy",
        position_effect="unavailable",
        position_side=None,
        position_side_status="unavailable",
        order_type="limit",
        status="unknown",
        quantity="123456789012345.1234500",
        filled_quantity="0",
        qty_unit="contracts",
        limit_price="10.2500",
        price_currency=None,
        price_currency_status="unavailable",
        created_at_utc=None,
        created_at_status="unavailable",
        observed_at_utc="2026-11-03T01:00:00Z",
    )


def _execution_trade():
    from bt_api_base.execution_query_protocol import ExecutionTradeRecord

    sample = _account_observation().positions[0]
    return ExecutionTradeRecord(
        resource=sample.resource,
        instrument=sample.instrument,
        trade_id="opaque-trade",
        order_id=None,
        order_binding="unresolved",
        side="sell",
        position_effect="unavailable",
        position_side=None,
        position_side_status="unavailable",
        quantity="0.00000000000000000001",
        qty_unit="contracts",
        price="12345.6700",
        price_currency=None,
        price_currency_status="unavailable",
        traded_at_utc=None,
        traded_at_status="unavailable",
        observed_at_utc="2026-11-03T01:00:00Z",
    )


def _submit():
    from bt_api_base.execution_command_wire_protocol import StrategySubmitCommand

    snapshot = _account_observation()
    return StrategySubmitCommand(
        account_key=snapshot.account_key,
        instrument=snapshot.positions[0].instrument,
        route="venue-route",
        strategy_ref="strategy-a",
        run_id="run-a",
        request_id="request-a",
        idempotency_key="idempotency-a",
        client_order_id="client-a",
        side="buy",
        order_type="limit",
        quantity="123456789012345.1234500",
        quantity_unit="contracts",
        limit_price="10.2500",
        price_currency=None,
        time_in_force="GTC",
        valid_until_utc_ns=None,
        reduce_only=False,
        position_side=None,
        position_effect=None,
        position_mode=None,
        hedge_class=None,
    )


def _cancel():
    from bt_api_base.execution_command_wire_protocol import StrategyCancelCommand

    submit = _submit()
    return StrategyCancelCommand(
        submit.account_key,
        submit.instrument,
        submit.route,
        submit.strategy_ref,
        submit.run_id,
        "cancel-a",
        "cancel-key",
        submit.client_order_id,
        None,
        None,
    )


def _result():
    from bt_api_base.execution_command_wire_protocol import StrategyCommandResult

    submit = _submit()
    return StrategyCommandResult(
        submit.account_key,
        submit.route,
        submit.strategy_ref,
        submit.run_id,
        submit.request_id,
        submit.idempotency_key,
        "submit",
        "unknown",
        None,
        None,
        None,
        None,
        submit.semantic_fingerprint,
    )


def _book():
    from bt_api_base.account_book_protocol import (
        StrategyAccountBookSnapshot,
        StrategyFinancialLedgerCut,
        StrategyFinancialWatermark,
        StrategyPositionCost,
    )

    marks = tuple(
        StrategyFinancialWatermark(kind, "acct-1", "gen-1", 5, 1_800_000_000_000_000_000)
        for kind in ("execution_outbox", "account_facts", "account_activity")
    )
    cut = StrategyFinancialLedgerCut(
        "acct-1", "strategy-ledger.v2", 1_800_000_000_000_000_001, marks
    )
    return StrategyAccountBookSnapshot(
        strategy_ref="A",
        account_ref="acct-1",
        scope_directory_revision="strategy-ledger.v2",
        journal_generation="gen-1",
        baseline_execution_cursor=0,
        current_execution_cursor=5,
        positions={"SIM:X": Decimal("2.000"), "SIM:Y": Decimal("-1.5")},
        fees_since_baseline={"CNY": Decimal("0.75")},
        cash_by_currency={"CNY": Decimal("19799.25"), "BNB": Decimal("-0.01")},
        position_costs={
            "SIM:X": StrategyPositionCost(
                Decimal("2"),
                Decimal("200"),
                "CNY",
                "spot",
                "instrument-terms.v1:spot:CNY:1",
                Decimal("100"),
            )
        },
        cumulative_fees_by_currency={"CNY": Decimal("0.75")},
        financial_available=True,
        cost_basis_complete=True,
        financial_error_code="",
        financial_source="strategy-ledger.v2:strategy_cash_spot.v1",
        financial_freshness="RECONCILED_IN_SNAPSHOT",
        financial_cut_relationship="SAME_TRANSACTION",
        financial_ledger_cut=cut,
        account_key="acct-1",
        position_cut_id="gen-1:5:cut",
        financial_cut_id="gen-1:5:cut",
        reconciliation_state="BALANCED",
    )


_BUILDERS: dict[str, Any] = {
    "tick": _tick,
    "bar": _bar,
    "fill": _fill,
    "account": _account_observation,
    "strategy_submit": _submit,
    "strategy_cancel": _cancel,
    "strategy_result": _result,
    "strategy_account_book": _book,
}


def build_sample(kind: str) -> Any:
    """Build one sample; raises ImportError/AttributeError on artifacts that
    predate the kind's DTOs (the caller treats that as "kind unknown there")."""

    if kind in _BUILDERS:
        return _BUILDERS[kind]()
    observation = _account_observation()
    if kind == "account_position":
        from bt_api_base.account_row_observation_protocol import AccountPositionObservation

        return AccountPositionObservation(observation.account_key, observation.positions[0])
    if kind == "account_open_order":
        from bt_api_base.account_row_observation_protocol import AccountOpenOrderObservation

        return AccountOpenOrderObservation(observation.account_key, observation.open_orders[0])
    if kind == "execution_order":
        from bt_api_base.execution_row_observation_protocol import AccountExecutionOrderObservation

        return AccountExecutionOrderObservation(observation.account_key, _execution_order())
    if kind == "execution_trade":
        from bt_api_base.execution_row_observation_protocol import AccountExecutionTradeObservation

        return AccountExecutionTradeObservation(observation.account_key, _execution_trade())
    raise KeyError(kind)


def build_samples() -> dict[str, Any]:
    """Return ``{kind: payload}`` for every kind the installed codec registers."""

    import bt_api_base.wire_codec_v1 as codec

    return {kind: build_sample(kind) for kind in sorted(codec._KINDS)}


def _buildable_kinds() -> list[str]:
    """Kinds whose sample the *installed* artifact can construct."""

    import bt_api_base.wire_codec_v1 as codec

    kinds = []
    for kind in sorted(codec._KINDS):
        try:
            build_sample(kind)
        except Exception:
            continue
        kinds.append(kind)
    return kinds


# ---------------------------------------------------------------------------
# Rejection samples. Each entry is a mutation of the valid frame of ``kind``.
# ``expect`` is the code the *baseline* decoder is expected to produce; capture
# records the actual code (and warns on mismatch) and verify requires the
# candidate to reproduce the recorded code exactly.
# ---------------------------------------------------------------------------

REJECTIONS: tuple[dict[str, Any], ...] = (
    {"id": "tick-truncated", "kind": "tick", "op": "truncate", "expect": "WIRE_FRAME_INVALID"},
    {"id": "tick-trailing", "kind": "tick", "op": "trailing", "expect": "WIRE_TRAILING_BYTES"},
    {
        "id": "tick-minor-plus-one",
        "kind": "tick",
        "op": "set",
        "where": "minor",
        "value": "+1",
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
    {
        "id": "tick-minor-negative",
        "kind": "tick",
        "op": "set",
        "where": "minor",
        "value": -1,
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
    {
        "id": "tick-major-two",
        "kind": "tick",
        "op": "set",
        "where": "major",
        "value": 2,
        "expect": "WIRE_MAJOR_UNSUPPORTED",
    },
    {
        "id": "tick-data-unknown-field",
        "kind": "tick",
        "op": "set",
        "where": ["data", "provider_private_binding"],
        "value": "x",
        "expect": "WIRE_FIELD_SET_INVALID",
    },
    {
        "id": "tick-data-float",
        "kind": "tick",
        "op": "set",
        "where": ["data", "last_price"],
        "value": 1500.5,
        "expect": "WIRE_FLOAT_FORBIDDEN",
    },
    {
        "id": "tick-data-noncanonical-decimal",
        "kind": "tick",
        "op": "set",
        "where": ["data", "last_price"],
        "value": "1.0",
        "expect": "WIRE_DECIMAL_INVALID",
    },
    {
        "id": "tick-data-bad-enum",
        "kind": "tick",
        "op": "set",
        "where": ["data", "freshness_status"],
        "value": "NOPE",
        "expect": "WIRE_ENUM_INVALID",
    },
    {
        "id": "tick-minor0-null-quality-ref",
        "kind": "tick",
        "op": "set_many",
        "sets": [("minor", 0), (["data", "quality_contract_ref"], None)],
        "expect": "WIRE_PAYLOAD_INVALID",
    },
    {
        "id": "account-data-extra-field",
        "kind": "account",
        "op": "set",
        "where": ["data", "provider_private_binding"],
        "value": "ctp-front-1",
        "expect": "WIRE_FIELD_SET_INVALID",
    },
    {
        "id": "account-minor-one",
        "kind": "account",
        "op": "set",
        "where": "minor",
        "value": 1,
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
    {
        "id": "account-balance-noncanonical",
        "kind": "account",
        "op": "set",
        "where": ["data", "balances", 0, "total"],
        "value": "100.0",
        "expect": "WIRE_DECIMAL_INVALID",
    },
    {
        "id": "account-balances-complete-int",
        "kind": "account",
        "op": "set",
        "where": ["data", "balances_complete"],
        "value": 1,
        "expect": "WIRE_PAYLOAD_INVALID",
    },
    {
        "id": "execution_order-minor-two",
        "kind": "execution_order",
        "op": "set",
        "where": "minor",
        "value": 2,
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
    {
        "id": "execution_trade-minor-two",
        "kind": "execution_trade",
        "op": "set",
        "where": "minor",
        "value": 2,
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
    {
        "id": "strategy_submit-minor-four",
        "kind": "strategy_submit",
        "op": "set",
        "where": "minor",
        "value": 4,
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
    {
        "id": "strategy_submit-fingerprint-tampered",
        "kind": "strategy_submit",
        "op": "set",
        "where": ["data", "semantic_fingerprint"],
        "value": "0" * 64,
        "expect": "WIRE_COMMAND_FINGERPRINT_MISMATCH",
    },
    {
        "id": "strategy_submit-int64-overflow",
        "kind": "strategy_submit",
        "op": "set",
        "where": ["data", "valid_until_utc_ns"],
        "value": 2**63,
        "expect": "WIRE_INTEGER_RANGE",
    },
    {
        "id": "strategy_account_book-minor-three",
        "kind": "strategy_account_book",
        "op": "set",
        "where": "minor",
        "value": 3,
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
    {
        "id": "strategy_account_book-noncanonical",
        "kind": "strategy_account_book",
        "op": "set",
        "where": ["data", "positions", "SIM:X"],
        "value": "2.000",
        "expect": "WIRE_DECIMAL_INVALID",
    },
    {
        "id": "strategy_result-minor-four",
        "kind": "strategy_result",
        "op": "set",
        "where": "minor",
        "value": 4,
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
    {
        "id": "fill-schema-v1",
        "kind": "fill",
        "op": "set",
        "where": ["data", "schema"],
        "value": "managed_paper_fill.v1",
        "expect": "WIRE_SCHEMA_UNSUPPORTED",
    },
    {
        "id": "fill-int64-overflow",
        "kind": "fill",
        "op": "set",
        "where": ["data", "event_sequence"],
        "value": 2**63,
        "expect": "WIRE_INTEGER_RANGE",
    },
    {
        "id": "bar-data-extra-field",
        "kind": "bar",
        "op": "set",
        "where": ["data", "extra"],
        "value": 1,
        "expect": "WIRE_FIELD_SET_INVALID",
    },
    {
        "id": "envelope-unknown-kind",
        "kind": "tick",
        "op": "set",
        "where": "kind",
        "value": "not_a_kind",
        "expect": "WIRE_KIND_INVALID",
    },
    {
        "id": "envelope-schema-v2",
        "kind": "tick",
        "op": "set",
        "where": "schema_id",
        "value": "bt_api.wire.v2",
        "expect": "WIRE_SCHEMA_UNSUPPORTED",
    },
    {
        "id": "envelope-unknown-key",
        "kind": "tick",
        "op": "set",
        "where": "trace",
        "value": 1,
        "expect": "WIRE_FIELD_SET_INVALID",
    },
    {
        "id": "decoder-supported-minor-plus-one",
        "kind": "tick",
        "op": "decoder_minor",
        "value": "+1",
        "expect": "WIRE_MINOR_UNSUPPORTED",
    },
)


def _set_path(obj: Any, path: Any, value: Any) -> None:
    if not isinstance(path, (list, tuple)):
        path = (path,)
    target = obj
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value


def _apply_rejection(
    frame: bytes, spec: dict[str, Any], msgpack: Any, supported_minor: int
) -> tuple[bytes, dict[str, Any]]:
    """Return ``(data, decode_kwargs)`` for one rejection sample."""

    op = spec["op"]
    if op == "truncate":
        return frame[:-1], {}
    if op == "trailing":
        return frame + b"\x00", {}
    if op == "decoder_minor":
        value = spec["value"]
        return frame, {"supported_minor": supported_minor + 1 if value == "+1" else int(value)}
    obj = msgpack.unpackb(frame, raw=False)
    if op == "set":
        value = spec["value"]
        if value == "+1":
            value = obj["minor"] + 1
        _set_path(obj, spec["where"], value)
    elif op == "set_many":
        for where, value in spec["sets"]:
            _set_path(obj, where, value)
    else:
        raise ValueError(f"unknown op {op!r}")
    return msgpack.packb(obj, use_bin_type=True), {}


def _decode_code(codec: Any, data: bytes, **kwargs: Any) -> str:
    try:
        codec.decode_message(data, **kwargs)
    except codec.WireCodecError as error:
        return error.code
    return "decode-ok"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _env() -> dict[str, Any]:
    import bt_api_base
    import bt_api_base.wire_codec_v1 as codec

    try:
        msgpack_version = importlib.metadata.version("msgpack")
    except importlib.metadata.PackageNotFoundError:
        msgpack_version = None
    return {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "bt_api_base_version": getattr(bt_api_base, "__version__", None),
        "bt_api_base_file": os.path.dirname(os.path.abspath(bt_api_base.__file__)),
        "msgpack_version": msgpack_version,
        "codec_backend": codec.codec_backend(),
        "schema_digest": codec.schema_digest(),
        "supported_minor": codec.SUPPORTED_MINOR,
    }


def _strip_none_fields(value: Any) -> Any:
    """Drop dict keys whose value is ``None`` (recursively).

    Used when a *newer* decoder reads a *historical* frame: the newer DTO may
    carry optional fields the historical producer did not know. Those arrive as
    ``None`` and are not a semantic difference.
    """

    if isinstance(value, dict):
        return {k: _strip_none_fields(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_strip_none_fields(v) for v in value]
    return value


def _render(value: Any) -> Any:
    """Plain-data rendering of a decoded payload for baseline/candidate comparison."""

    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            "__type__": type(value).__module__ + "." + type(value).__qualname__,
            **{f.name: _render(getattr(value, f.name)) for f in dataclasses.fields(value)},
        }
    if isinstance(value, Decimal):
        return {"__decimal__": str(value)}
    # MappingProxyType (the frozen ``fill`` view) is a Mapping, not a dict.
    if isinstance(value, Mapping):
        return {str(k): _render(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_render(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_render(v) for v in value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return repr(value)


def _type_name(value: Any) -> str:
    return type(value).__module__ + "." + type(value).__qualname__


# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------


def capture(manifest_path: Path, output_dir: Path) -> int:
    import msgpack

    import bt_api_base.wire_codec_v1 as codec

    output_dir.mkdir(parents=True, exist_ok=True)
    minor = codec.SUPPORTED_MINOR
    # A historical artifact (minor < the current candidate) only encodes the
    # kinds it knows; the sample builders for newer kinds would fail there.
    historical = os.environ.get("PROBE_PRODUCER", "baseline-encoder") == "historical-artifact"
    kinds = _buildable_kinds()
    samples = {k: build_sample(k) for k in kinds}
    stream = codec.StreamPosition("golden-stream", "epoch-1", 1)
    commit = os.environ.get("PROBE_SOURCE_COMMIT", "unknown")
    producer = os.environ.get("PROBE_PRODUCER", "baseline-encoder")
    entries: list[dict[str, Any]] = []

    for kind in kinds:
        payload = samples[kind]
        frame = codec.encode_message(kind, payload, stream=stream)
        minor = msgpack.unpackb(frame, raw=False)["minor"]
        decoded_payload = codec.decode_message(frame).payload
        file_name = f"{kind}.msgpack"
        (output_dir / file_name).write_bytes(frame)
        entries.append(
            {
                "id": f"stream:{kind}",
                "kind": kind,
                "minor": minor,
                "direction": "historical->candidate" if historical else "baseline->candidate",
                "source_commit": commit,
                "producer": producer,
                "file": file_name,
                "sha256": _sha256(frame),
                "expected_result": "decode-ok",
                "input_type": _type_name(payload),
                "decoded_type": _type_name(decoded_payload),
                "decoded": _render(decoded_payload),
            }
        )
        if kind not in ("tick", "bar", "fill") and hasattr(codec, "encode_typed_part"):
            try:
                part = codec.encode_typed_part(kind, payload)
            except codec.WireCodecError as error:
                # The typed-part contract fences by registry digest; a
                # historical artifact may refuse its own sample if the kind
                # is not a typed-part kind there. Record and skip.
                entries.append(
                    {
                        "id": f"reject:typed_part-unsupported:{kind}",
                        "kind": kind,
                        "minor": minor,
                        "direction": "historical->candidate",
                        "source_commit": commit,
                        "producer": producer,
                        "file": None,
                        "expected_result": error.code,
                    }
                )
                continue
            part_bytes = _json_bytes(part)
            part_name = f"{kind}.typed_part.json"
            (output_dir / part_name).write_bytes(part_bytes)
            entries.append(
                {
                    "id": f"typed_part:{kind}",
                    "kind": kind,
                    "minor": minor,
                    "direction": "historical->candidate" if historical else "baseline->candidate",
                    "source_commit": commit,
                    "producer": producer,
                    "file": part_name,
                    "sha256": _sha256(part_bytes),
                    "expected_result": "typed-part-ok",
                    "decoded_type": _type_name(decoded_payload),
                }
            )

    if historical:
        # Rejection semantics and the RPC map are captured only from the
        # current baseline; a historical artifact is a *producer* reference.
        manifest = {
            "probe_version": PROBE_VERSION,
            "generated_at": _dt.datetime.now(_dt.UTC).isoformat(),
            "baseline_commit": commit,
            "environment": _env(),
            "samples": entries,
        }
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"captured {len(entries)} historical samples (minor {minor}) -> {manifest_path}")
        return 0

    for spec in REJECTIONS:
        frame = codec.encode_message(spec["kind"], samples[spec["kind"]], stream=stream)
        data, kwargs = _apply_rejection(frame, spec, msgpack, codec.SUPPORTED_MINOR)
        actual = _decode_code(codec, data, **kwargs)
        if actual != spec["expect"]:
            print(
                f"WARNING: rejection {spec['id']} expected {spec['expect']} but baseline "
                f"produced {actual}; recording the baseline behaviour",
                file=sys.stderr,
            )
        entries.append(
            {
                "id": f"reject:{spec['id']}",
                "kind": spec["kind"],
                "minor": codec.SUPPORTED_MINOR,
                "direction": "baseline->candidate",
                "source_commit": commit,
                "producer": "baseline-decoder-refusal",
                "file": None,
                "mutation": spec,
                "expected_result": actual,
            }
        )

    # Account RPC map (bypasses _KINDS on the encode side). It preserves the
    # source decimal spelling exactly or refuses: the canonical-spelled sample
    # round-trips, the stream sample (spelled "100.00") is refused with
    # WIRE_DECIMAL_NONCANONICAL. Both are recorded.
    rpc_map = codec.account_observation_to_typed_map(_account_observation(canonical_decimals=True))
    rpc_bytes = _json_bytes(rpc_map)
    (output_dir / "account.rpc_map.json").write_bytes(rpc_bytes)
    entries.append(
        {
            "id": "rpc_map:account",
            "kind": "account",
            "minor": codec.SUPPORTED_MINOR,
            "direction": "baseline->candidate",
            "source_commit": commit,
            "producer": "baseline-account-rpc-map",
            "file": "account.rpc_map.json",
            "sha256": _sha256(rpc_bytes),
            "expected_result": "rpc-map-ok",
            "decoded_type": "bt_api_base.account_protocol.AccountObservation",
        }
    )
    try:
        codec.account_observation_to_typed_map(samples["account"])
        rpc_refusal = "rpc-map-ok"
    except codec.WireCodecError as error:
        rpc_refusal = error.code
    entries.append(
        {
            "id": "reject:rpc_map-noncanonical-spelling",
            "kind": "account",
            "minor": codec.SUPPORTED_MINOR,
            "direction": "baseline->candidate",
            "source_commit": commit,
            "producer": "baseline-account-rpc-map",
            "file": None,
            "expected_result": rpc_refusal,
        }
    )

    manifest = {
        "probe_version": PROBE_VERSION,
        "generated_at": _dt.datetime.now(_dt.UTC).isoformat(),
        "baseline_commit": commit,
        "environment": _env(),
        "samples": entries,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"captured {len(entries)} samples -> {manifest_path}")
    return 0


def verify(manifest_path: Path, output_dir: Path) -> int:
    import msgpack

    import bt_api_base.wire_codec_v1 as codec

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sample_dir = manifest_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)
    env = _env()
    results: list[dict[str, Any]] = []
    failures = 0
    samples = build_samples()  # needed only to rebuild rejection frames
    stream = codec.StreamPosition("golden-stream", "epoch-1", 1)

    for entry in manifest["samples"]:
        result: dict[str, Any] = {
            "id": entry["id"],
            "kind": entry["kind"],
            "expected": entry["expected_result"],
        }
        status = "pass"
        try:
            sample_id = entry["id"]
            if sample_id == "reject:rpc_map-noncanonical-spelling":
                actual = "rpc-map-ok"
                try:
                    codec.account_observation_to_typed_map(samples["account"])
                except codec.WireCodecError as error:
                    actual = error.code
                result["actual"] = actual
                if actual != entry["expected_result"]:
                    status = "fail"
            elif sample_id.startswith("reject:typed_part-unsupported:"):
                # A historical producer refused to build this typed part. The
                # candidate must also refuse to *decode* a typed part that
                # carries the historical registry digest.
                part = {
                    "schema_id": "bt_api.wire.v1.part",
                    "schema_version": 1,
                    "major": 1,
                    "minor": manifest["environment"]["supported_minor"],
                    "registry_digest": manifest["environment"]["schema_digest"],
                    "kind": entry["kind"],
                    "data": {},
                }
                try:
                    codec.decode_typed_part(part, kind=entry["kind"])
                    actual = "typed-part-ok"
                except codec.WireCodecError as error:
                    actual = error.code
                result["actual"] = actual
                if actual not in ("WIRE_TYPED_CONTRACT_MISMATCH", entry["expected_result"]):
                    status = "fail"
            elif sample_id.startswith("reject:"):
                spec = entry["mutation"]
                frame = codec.encode_message(spec["kind"], samples[spec["kind"]], stream=stream)
                data, kwargs = _apply_rejection(frame, spec, msgpack, codec.SUPPORTED_MINOR)
                actual = _decode_code(codec, data, **kwargs)
                result["actual"] = actual
                if actual != entry["expected_result"]:
                    status = "fail"
            else:
                data = (sample_dir / entry["file"]).read_bytes()
                result["sha256"] = _sha256(data)
                if result["sha256"] != entry["sha256"]:
                    status = "fail"
                    result["actual"] = "hash-mismatch"
                elif sample_id.startswith("stream:"):
                    historical = entry.get("direction") == "historical->candidate"
                    try:
                        decoded = codec.decode_message(data)
                    except codec.WireCodecError as error:
                        # A historical frame of a kind the protocol fences by
                        # minor (commands < 5, rows < 2/3, book < 4) must be
                        # refused with WIRE_MINOR_UNSUPPORTED — not reinterpreted.
                        result["actual"] = error.code
                        fenced = _FENCED_BY_MINOR.get(entry["kind"])
                        if (
                            historical
                            and error.code == "WIRE_MINOR_UNSUPPORTED"
                            and fenced is not None
                            and entry["minor"] < fenced
                        ):
                            result["verdict"] = "refused-as-declared"
                        else:
                            status = "fail"
                    else:
                        result["actual"] = "decode-ok"
                        result["minor"] = decoded.minor
                        result["decoded_type"] = _type_name(decoded.payload)
                        result["decoded"] = _render(decoded.payload)
                        if result["decoded_type"] != entry.get("decoded_type"):
                            status = "fail"
                            result["detail"] = "decoded type differs"
                        else:
                            base_render = entry.get("decoded")
                            cand_render = result["decoded"]
                            if historical:
                                base_cmp = _strip_none_fields(base_render)
                                cand_cmp = _strip_none_fields(cand_render)
                            else:
                                base_cmp, cand_cmp = base_render, cand_render
                            if cand_cmp != base_cmp:
                                status = "fail"
                                result["detail"] = "decoded payload differs from baseline rendering"
                            elif not historical:
                                # Same-minor frames must re-encode to identical
                                # bytes. Historical frames legitimately carry
                                # another minor in the envelope, so bytes differ.
                                reencoded = codec.encode_message(
                                    entry["kind"], decoded.payload, stream=stream
                                )
                                result["reencoded_sha256"] = _sha256(reencoded)
                                if reencoded != data:
                                    status = "fail"
                                    result["detail"] = "re-encoded bytes differ from baseline frame"
                elif sample_id.startswith("typed_part:"):
                    part = json.loads(data.decode("utf-8"))
                    decoded = codec.decode_typed_part(part, kind=entry["kind"])
                    result["actual"] = "typed-part-ok"
                    result["decoded_type"] = _type_name(decoded)
                    if result["decoded_type"] != entry.get("decoded_type"):
                        status = "fail"
                    elif entry.get("decoded") is not None and _render(decoded) != entry["decoded"]:
                        status = "fail"
                        result["detail"] = "typed part payload differs from baseline rendering"
                    else:
                        # The typed part is plain canonical data: the candidate
                        # must produce byte-identical JSON for the same object.
                        reencoded = _json_bytes(codec.encode_typed_part(entry["kind"], decoded))
                        result["reencoded_sha256"] = _sha256(reencoded)
                        if reencoded != data:
                            status = "fail"
                            result["detail"] = "re-encoded typed part differs from baseline"
                elif sample_id.startswith("rpc_map:"):
                    raw = json.loads(data.decode("utf-8"))
                    decoded = codec.account_observation_from_typed_map(raw)
                    result["actual"] = "rpc-map-ok"
                    result["decoded_type"] = _type_name(decoded)
                    if result["decoded_type"] != entry.get("decoded_type"):
                        status = "fail"
                    else:
                        reencoded = _json_bytes(codec.account_observation_to_typed_map(decoded))
                        result["reencoded_sha256"] = _sha256(reencoded)
                        if reencoded != data:
                            status = "fail"
                            result["detail"] = "re-encoded RPC map differs from baseline"
                else:
                    status = "fail"
                    result["actual"] = "unknown-sample-id"
        except codec.WireCodecError as error:
            status = "fail"
            result["actual"] = f"WireCodecError:{error.code}"
        except Exception as error:
            status = "fail"
            result["actual"] = f"{type(error).__name__}:{error}"
        result["status"] = status
        if status != "pass":
            failures += 1
        results.append(result)

    historical = manifest["samples"] and all(
        s.get("direction") == "historical->candidate" for s in manifest["samples"]
    )
    digest_same = env["schema_digest"] == manifest["environment"]["schema_digest"]
    if not digest_same and not historical:
        # A same-minor baseline and candidate must advertise the same registry
        # digest; a historical producer naturally has another one.
        failures += 1
    report = {
        "probe_version": PROBE_VERSION,
        "generated_at": _dt.datetime.now(_dt.UTC).isoformat(),
        "manifest": str(manifest_path),
        "environment": env,
        "baseline_environment": manifest["environment"],
        "historical_producer": historical,
        "schema_digest_matches_baseline": digest_same,
        "total": len(results),
        "failed": failures,
        "results": results,
    }
    report_path = output_dir / "verify_report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"verify: {len(results) - failures}/{len(results)} passed; "
        f"schema digest match={digest_same}; report -> {report_path}"
    )
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Wire v1 golden-sample capture/verify probe")
    parser.add_argument("--mode", choices=("capture", "verify"), required=True)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.mode == "capture":
        return capture(args.manifest, args.output)
    return verify(args.manifest, args.output)


if __name__ == "__main__":
    sys.exit(main())
