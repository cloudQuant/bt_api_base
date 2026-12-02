"""Market data (tick/bar) and fill conversions for wire v1 (private implementation).

Field tables are module-level constants here; the facade re-exports the names
tests read (``_TICK_FLOATS`` etc.) from this module so there is a single
owner. Pure functions only: no msgpack, no facade import at module level.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from bt_api_base._wire_v1.common import canonical_decimal, parse_decimal
from bt_api_base._wire_v1.errors import WireCodecError
from bt_api_base.market_history_protocol import MarketBar
from bt_api_base.market_protocol import MarketInstrumentKey
from bt_api_base.market_tick_protocol import (
    MarketClockQuality,
    MarketFreshnessStatus,
    MarketTickPayload,
)
from bt_api_base.paper_fill_protocol import (
    MANAGED_PAPER_FILL_V2_FIELDS,
    MANAGED_PAPER_FILL_V2_SCHEMA,
)

TICK_FLOATS = frozenset(
    {
        "last_price",
        "bid_price",
        "ask_price",
        "bid_size",
        "ask_size",
        "lower_limit",
        "upper_limit",
        "turnover",
        "open_interest",
        "delta_volume",
        "cumulative_volume",
        "source_clock_error_ms",
        "receive_clock_error_ms",
    }
)
TICK_ENUMS = {
    "source_clock_quality": MarketClockQuality,
    "receive_clock_quality": MarketClockQuality,
    "freshness_status": MarketFreshnessStatus,
}
TICK_TUPLES = frozenset({"freshness_reason_codes", "quality_flags"})
TICK_FIELDS = tuple(f.name for f in dataclasses.fields(MarketTickPayload))
INSTRUMENT_FIELDS = tuple(f.name for f in dataclasses.fields(MarketInstrumentKey))
BAR_FIELDS = tuple(f.name for f in dataclasses.fields(MarketBar))

FILL_DECIMALS = ("quantity", "price", "commission")
FILL_INTEGERS = ("match_time_ns", "event_sequence", "quote_cursor")


class FillFact:
    """Kind marker: encode a ``managed_paper_fill.v2`` mapping."""


def encode_tick(payload: MarketTickPayload) -> dict[str, Any]:

    data: dict[str, Any] = {}
    for name in TICK_FIELDS:
        value = getattr(payload, name)
        if name == "instrument":
            data[name] = {key: getattr(value, key) for key in INSTRUMENT_FIELDS}
        elif name in TICK_FLOATS:
            data[name] = None if value is None else canonical_decimal(value)
        elif name in TICK_ENUMS:
            data[name] = value.value
        elif name in TICK_TUPLES:
            data[name] = list(value)
        else:
            data[name] = value
    return data


def decode_tick(data: Mapping[str, Any]) -> MarketTickPayload:

    if set(data) != set(TICK_FIELDS):
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    values: dict[str, Any] = {}
    for name in TICK_FIELDS:
        raw = data[name]
        if name == "instrument":
            if not isinstance(raw, Mapping) or set(raw) != set(INSTRUMENT_FIELDS):
                raise WireCodecError("WIRE_FIELD_SET_INVALID")
            values[name] = MarketInstrumentKey(**raw)
        elif name in TICK_FLOATS:
            values[name] = None if raw is None else float(parse_decimal(raw))
        elif name in TICK_ENUMS:
            try:
                values[name] = TICK_ENUMS[name](raw)
            except ValueError:
                raise WireCodecError("WIRE_ENUM_INVALID") from None
        elif name in TICK_TUPLES:
            if not isinstance(raw, list):
                raise WireCodecError("WIRE_VALUE_INVALID")
            values[name] = tuple(raw)
        else:
            values[name] = raw
    return MarketTickPayload(**values)


def encode_bar(payload: MarketBar) -> dict[str, Any]:
    return {name: getattr(payload, name) for name in BAR_FIELDS}


def decode_bar(data: Mapping[str, Any]) -> MarketBar:

    if set(data) != set(BAR_FIELDS):
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    for name in ("open", "high", "low", "close", "volume", "open_interest"):
        if data[name] is not None:
            parse_decimal(data[name])
    return MarketBar(**data)


def encode_fill(payload: Mapping[str, Any]) -> dict[str, Any]:
    from decimal import Decimal

    if set(payload) != MANAGED_PAPER_FILL_V2_FIELDS:
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    if payload["schema"] != MANAGED_PAPER_FILL_V2_SCHEMA:
        raise WireCodecError("WIRE_SCHEMA_UNSUPPORTED")
    data = dict(payload)
    for name in FILL_DECIMALS:
        data[name] = canonical_decimal(
            Decimal(data[name]) if type(data[name]) is str else data[name]
        )
    return data


def decode_fill(data: Mapping[str, Any]) -> Mapping[str, Any]:

    if set(data) != MANAGED_PAPER_FILL_V2_FIELDS:
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    if data["schema"] != MANAGED_PAPER_FILL_V2_SCHEMA:
        raise WireCodecError("WIRE_SCHEMA_UNSUPPORTED")
    for name in FILL_DECIMALS:
        if parse_decimal(data[name]) < 0:
            raise WireCodecError("WIRE_DECIMAL_INVALID")
    for name in MANAGED_PAPER_FILL_V2_FIELDS:
        value = data[name]
        if name in FILL_INTEGERS:
            if type(value) is not int or value < 0:
                raise WireCodecError("WIRE_VALUE_INVALID")
        elif type(value) is not str or not value:
            raise WireCodecError("WIRE_VALUE_INVALID")
    # Frozen view: received fill facts are shared read-only (INV-11).
    return MappingProxyType(dict(data))
