"""Execution observation and strategy command conversions for wire v1 (private)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, TypeVar, cast

from bt_api_base._wire_v1.common import canonical_decimal, parse_decimal
from bt_api_base._wire_v1.errors import WireCodecError
from bt_api_base.execution_command_wire_protocol import (
    StrategyCancelCommand,
    StrategyCommandResult,
    StrategySubmitCommand,
)
from bt_api_base.execution_row_observation_protocol import (
    AccountExecutionOrderObservation,
    AccountExecutionTradeObservation,
)

EXECUTION_ROW_DECIMALS = {
    "order": ("quantity", "filled_quantity", "limit_price"),
    "trade": ("quantity", "price"),
}


# --- execution rows -------------------------------------------------------


def encode_execution_row(payload: Any, field: str) -> dict[str, Any]:

    try:
        data = payload.to_dict()
        if type(payload).from_dict(data) != payload:
            raise ValueError("execution observation cannot be represented faithfully")
        row = data[field]
        for name in EXECUTION_ROW_DECIMALS[field]:
            if row[name] is not None:
                row[name] = canonical_decimal(row[name])
        return cast("dict[str, Any]", data)
    except WireCodecError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None


class _FromDict(Protocol):
    """Minimal contract of the DTOs rebuilt by the command decoders."""

    @classmethod
    def from_dict(cls, mapping: Mapping[str, Any]) -> Any: ...


_CmdT = TypeVar("_CmdT", bound=_FromDict)


def decode_execution_row(data: Mapping[str, Any], field: str, cls: type[_CmdT]) -> _CmdT:

    try:
        row = data[field]
        for name in EXECUTION_ROW_DECIMALS[field]:
            if row[name] is not None:
                parse_decimal(row[name])
        return cast("_CmdT", cls.from_dict(data))
    except WireCodecError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None


def encode_execution_order(value: AccountExecutionOrderObservation) -> dict[str, Any]:
    return encode_execution_row(value, "order")


def decode_execution_order(data: Mapping[str, Any]) -> AccountExecutionOrderObservation:
    return decode_execution_row(data, "order", AccountExecutionOrderObservation)


def encode_execution_trade(value: AccountExecutionTradeObservation) -> dict[str, Any]:
    # The minor-3 typed trade kind has no fee fields (contract semantics
    # "fees: not-present"); a fee-bearing trade travels only in the account
    # execution event v2 envelope (iteration 60 R3). Refuse, never drop it.
    if getattr(value, "fee", None) is not None:
        raise WireCodecError("WIRE_PAYLOAD_INVALID")
    return encode_execution_row(value, "trade")


def decode_execution_trade(data: Mapping[str, Any]) -> AccountExecutionTradeObservation:
    if not isinstance(data, Mapping) or set(data) != AccountExecutionTradeObservation._FIELDS:
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    return decode_execution_row(data, "trade", AccountExecutionTradeObservation)


# --- strategy commands ----------------------------------------------------


def encode_strategy_command(payload: Any) -> dict[str, Any]:

    try:
        data = payload.to_dict()
        if type(payload).from_dict(data) != payload:
            raise ValueError("command cannot be represented faithfully")
        if type(payload) is StrategySubmitCommand:
            for name in ("quantity", "limit_price"):
                if data[name] is not None:
                    data[name] = canonical_decimal(data[name])
        if type(payload) in (StrategySubmitCommand, StrategyCancelCommand):
            data["semantic_fingerprint"] = payload.semantic_fingerprint
        return cast("dict[str, Any]", data)
    except WireCodecError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None


def decode_strategy_command(data: Mapping[str, Any], cls: type[_CmdT]) -> _CmdT:

    try:
        body = dict(data)
        claimed = None
        if cls in (StrategySubmitCommand, StrategyCancelCommand):
            claimed = body.pop("semantic_fingerprint")
            if type(claimed) is not str:
                raise WireCodecError("WIRE_PAYLOAD_INVALID")
        if cls is StrategySubmitCommand:
            for name in ("quantity", "limit_price"):
                if body[name] is not None:
                    parse_decimal(body[name])
        command = cls.from_dict(body)
        if claimed is not None and cast("Any", command).semantic_fingerprint != claimed:
            # The sender's content identity differs from the decoded content:
            # never attach it to this idempotency key.
            raise WireCodecError("WIRE_COMMAND_FINGERPRINT_MISMATCH")
        return cast("_CmdT", command)
    except WireCodecError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None


def decode_strategy_submit(data: Mapping[str, Any]) -> StrategySubmitCommand:
    return decode_strategy_command(data, StrategySubmitCommand)


def decode_strategy_cancel(data: Mapping[str, Any]) -> StrategyCancelCommand:
    return decode_strategy_command(data, StrategyCancelCommand)


def decode_strategy_result(data: Mapping[str, Any]) -> StrategyCommandResult:
    return decode_strategy_command(data, StrategyCommandResult)
