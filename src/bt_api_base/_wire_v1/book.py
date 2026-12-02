"""Strategy account book conversions for wire v1 (private implementation).

``cost_decimals`` is passed in by the facade instead of imported: the facade
owns ``_COST_DECIMALS`` because tests replace it and ``schema_digest`` reads
it, and this module must not import the facade.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any

from bt_api_base._wire_v1.common import canonical_decimal, parse_decimal
from bt_api_base._wire_v1.errors import WireCodecError
from bt_api_base.account_book_protocol import (
    StrategyAccountBookSnapshot,
    StrategyFinancialLedgerCut,
    StrategyFinancialWatermark,
    StrategyPositionCost,
)

BOOK_FIELDS = tuple(f.name for f in dataclasses.fields(StrategyAccountBookSnapshot))
BOOK_DECIMAL_MAPS = (
    "positions",
    "fees_since_baseline",
    "cash_by_currency",
    "cumulative_fees_by_currency",
)
COST_FIELDS = tuple(f.name for f in dataclasses.fields(StrategyPositionCost))
CUT_FIELDS = tuple(f.name for f in dataclasses.fields(StrategyFinancialLedgerCut))
WATERMARK_FIELDS = tuple(f.name for f in dataclasses.fields(StrategyFinancialWatermark))


def decimal_or_none(value: Any) -> str | None:

    return None if value is None else canonical_decimal(value)


def encode_strategy_book(
    snapshot: StrategyAccountBookSnapshot, *, cost_decimals: tuple[str, ...]
) -> dict[str, Any]:
    """Every snapshot field, Decimals as canonical lexemes; nothing dropped."""

    data: dict[str, Any] = {}
    for name in BOOK_FIELDS:
        value = getattr(snapshot, name)
        if name in BOOK_DECIMAL_MAPS:
            value = {key: canonical_decimal(amount) for key, amount in value.items()}
        elif name == "position_costs":
            value = {
                key: {
                    field: (
                        decimal_or_none(getattr(cost, field))
                        if field in cost_decimals
                        else getattr(cost, field)
                    )
                    for field in COST_FIELDS
                }
                for key, cost in value.items()
            }
        elif name == "financial_ledger_cut" and value is not None:
            value = {
                "account_key": value.account_key,
                "owner_directory_revision": value.owner_directory_revision,
                "captured_at_ns": value.captured_at_ns,
                "watermarks": [
                    {field: getattr(mark, field) for field in WATERMARK_FIELDS}
                    for mark in value.watermarks
                ],
            }
        data[name] = value
    # The wire form must reproduce the snapshot exactly (numerically equal
    # Decimals, same rows); otherwise the snapshot is not representable.
    try:
        faithful = decode_strategy_book(data, cost_decimals=cost_decimals) == snapshot
    except WireCodecError:
        raise
    except Exception:
        faithful = False
    if not faithful:
        raise WireCodecError("WIRE_PAYLOAD_INVALID")
    return data


def _exact_keys(value: Any, fields: tuple[str, ...]) -> Mapping[str, Any]:
    if not isinstance(value, dict) or set(value) != set(fields):
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    return value


def _decimal_rows(value: Any) -> dict[str, Any]:

    if not isinstance(value, dict):
        raise WireCodecError("WIRE_PAYLOAD_INVALID")
    return {key: parse_decimal(amount) for key, amount in value.items()}


def decode_strategy_book(
    data: Mapping[str, Any], *, cost_decimals: tuple[str, ...]
) -> StrategyAccountBookSnapshot:

    body = dict(_exact_keys(data, BOOK_FIELDS))
    for name in BOOK_DECIMAL_MAPS:
        body[name] = _decimal_rows(body[name])
    costs = body["position_costs"]
    if not isinstance(costs, dict):
        raise WireCodecError("WIRE_PAYLOAD_INVALID")
    parsed_costs = {}
    for key, raw in costs.items():
        row = dict(_exact_keys(raw, COST_FIELDS))
        for field in cost_decimals:
            if row[field] is not None:
                row[field] = parse_decimal(row[field])
        parsed_costs[key] = StrategyPositionCost(**row)
    body["position_costs"] = parsed_costs
    cut = body["financial_ledger_cut"]
    if cut is not None:
        cut = dict(_exact_keys(cut, CUT_FIELDS))
        marks = cut["watermarks"]
        if type(marks) is not list:
            raise WireCodecError("WIRE_PAYLOAD_INVALID")
        cut["watermarks"] = tuple(
            StrategyFinancialWatermark(**_exact_keys(mark, WATERMARK_FIELDS)) for mark in marks
        )
        body["financial_ledger_cut"] = StrategyFinancialLedgerCut(**cut)
    return StrategyAccountBookSnapshot(**body)
