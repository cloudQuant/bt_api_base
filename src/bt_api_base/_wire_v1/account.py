"""Account snapshot and row conversions for wire v1 (private implementation).

``_ACCOUNT_WIRE_SEMANTICS`` stays in the facade: it is part of the schema
digest and tests replace it dynamically. Everything here is stateless.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Any, Protocol, TypeVar, cast

from bt_api_base._wire_v1.common import canonical_decimal, parse_decimal
from bt_api_base._wire_v1.errors import WireCodecError
from bt_api_base.account_protocol import (
    AccountBalance,
    AccountKey,
    AccountObservation,
    AccountOpenOrder,
    AccountPosition,
    AccountResourceKey,
    AccountValuation,
)
from bt_api_base.account_row_observation_protocol import (
    AccountOpenOrderObservation,
    AccountPositionObservation,
)
from bt_api_base.market_protocol import MarketInstrumentKey

ACCOUNT_DECIMALS = {
    "balances": ("total", "available", "locked"),
    "positions": ("quantity", "average_price"),
    "open_orders": ("quantity", "filled_quantity", "limit_price", "stop_price"),
    "valuation": ("available_cash", "equity"),
}

ACCOUNT_DTO_TYPES = frozenset(
    {
        AccountKey,
        AccountResourceKey,
        AccountBalance,
        AccountPosition,
        AccountOpenOrder,
        AccountValuation,
        AccountObservation,
        AccountPositionObservation,
        AccountOpenOrderObservation,
        MarketInstrumentKey,
    }
)


def account_decimal_fields(data: Mapping[str, Any]):
    """Visit known numeric fields only; the account DTO validates all fields."""
    for group, names in ACCOUNT_DECIMALS.items():
        rows = data.get(group)
        if rows is None:
            continue
        if group == "valuation":
            rows = (rows,)
        for row in rows:
            for name in names:
                yield row, name


def check_account_declared_state(root: Any) -> None:
    """Do not silently omit attached attributes from a known account DTO.

    This checks representability, not trust: frozen dataclasses can still be
    modified by Python reflection and a decoded value is not source evidence.
    """
    stack = [root]
    seen: set[int] = set()
    while stack:
        item = stack.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if type(item) in ACCOUNT_DTO_TYPES:
            declared = dataclasses.fields(item)
            if set(vars(item)) != {field.name for field in declared}:
                raise ValueError("account data contains unsupported fields")
            # Equality with a deserialized value is not enough: Python can
            # compare a tuple subclass equal to a tuple despite violating an
            # exact-type contract. Re-run this known DTO's own validation on
            # its actual current fields before serializing anything.
            type(item)(**{field.name: getattr(item, field.name) for field in declared})
            stack.extend(getattr(item, field.name) for field in declared)
        elif type(item) in (tuple, list):
            stack.extend(item)


def encode_account(payload: AccountObservation) -> dict[str, Any]:

    try:
        check_account_declared_state(payload)
        data = payload.to_dict()
        # Frozen dataclasses can still be modified through low-level Python
        # APIs. Do not publish a structurally invalid or out-of-scope DTO.
        if AccountObservation.from_dict(data) != payload:
            raise ValueError("account snapshot cannot be represented faithfully")
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None
    for row, name in account_decimal_fields(data):
        if row[name] is not None:
            row[name] = canonical_decimal(row[name])
    return cast("dict[str, Any]", data)


def decode_account(data: Mapping[str, Any]) -> AccountObservation:

    # Check the exact decimal wire spelling before constructing any DTO.
    # Malformed containers or absent fields still fail through the DTO's
    # exact field-set validation; no partially constructed DTO is returned.
    try:
        for row, name in account_decimal_fields(data):
            if row[name] is not None:
                parse_decimal(row[name])
        return AccountObservation.from_dict(data)
    except WireCodecError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None


def encode_account_row(payload: Any, field: str, decimal_group: str) -> dict[str, Any]:

    try:
        check_account_declared_state(payload)
        data = payload.to_dict()
        if type(payload).from_dict(data) != payload:
            raise ValueError("account row cannot be represented faithfully")
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None
    row = data[field]
    for name in ACCOUNT_DECIMALS[decimal_group]:
        if row[name] is not None:
            row[name] = canonical_decimal(row[name])
    return cast("dict[str, Any]", data)


class _FromDict(Protocol):
    """Minimal contract of the DTOs rebuilt by the row decoders."""

    @classmethod
    def from_dict(cls, mapping: Mapping[str, Any]) -> Any: ...


_RowT = TypeVar("_RowT", bound=_FromDict)


def decode_account_row(
    data: Mapping[str, Any], field: str, decimal_group: str, cls: type[_RowT]
) -> _RowT:

    try:
        row = data[field]
        for name in ACCOUNT_DECIMALS[decimal_group]:
            if row[name] is not None:
                parse_decimal(row[name])
        return cast("_RowT", cls.from_dict(data))
    except WireCodecError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None


def encode_position(payload: AccountPositionObservation) -> dict[str, Any]:
    return encode_account_row(payload, "position", "positions")


def decode_position(data: Mapping[str, Any]) -> AccountPositionObservation:
    return decode_account_row(data, "position", "positions", AccountPositionObservation)


def encode_open_order(payload: AccountOpenOrderObservation) -> dict[str, Any]:
    return encode_account_row(payload, "open_order", "open_orders")


def decode_open_order(data: Mapping[str, Any]) -> AccountOpenOrderObservation:
    return decode_account_row(data, "open_order", "open_orders", AccountOpenOrderObservation)
