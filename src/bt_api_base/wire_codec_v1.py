"""Versioned MessagePack wire contract v1 for cross-process market data and fill facts.

Iteration 60, step 60.08. The Gateway path encodes the Base neutral
containers once on the publishing side and decodes them once on each
receiving process into the same frozen Base objects (``MarketTickPayload``,
``MarketBar``). The direct path never imports this module's codec dependency:
``msgpack`` is imported lazily inside :func:`encode_message` and
:func:`decode_message` only (plan INV-01).

Contract v1:

* Envelope: a map with exactly ``schema_id``, ``major``, ``minor``, ``kind``,
  ``stream`` (``stream_id``, ``epoch``, ``sequence``), ``data`` and an
  optional ``ext`` (provider-namespaced extensions). Unknown top-level or
  ``data`` keys are rejected: a field that could change the meaning of a
  message is never silently ignored. An unknown ``major`` is rejected; a
  newer ``minor`` is rejected unless the receiver supports it.
* Numbers: prices, sizes and other decimals travel as canonical decimal
  strings (``-?(0|[1-9][0-9]*)(\\.[0-9]*[1-9])?``): no exponent, no NaN or
  infinity, no ``-0``, no leading zeros, no trailing fractional zeros, at most
  40 significant characters. Binary floats are rejected anywhere in a message.
  Integers are limited to the signed 64-bit range.
* Strict decoding: exactly one complete object (trailing bytes rejected),
  text map keys only, duplicate keys rejected, MessagePack extension types
  rejected, bounded message size, nesting depth and container lengths.
* ``sequence`` is a positive 64-bit integer; a stream must change ``epoch``
  before it would wrap.
* Minor 1 permits a tick quality rule reference to be null for observation
  only. Minor 0 requires the reference. New readers accept valid minor 0;
  old readers reject minor 1, and the changed registry digest fences peers.
* Minor 2 adds typed account snapshots and independently scoped position and
  open-order rows. A row does not assert complete snapshot coverage.
* Minor 3 adds account-scoped provider order and trade observations. They
  do not authenticate their source or establish a strategy/intent binding.
* Minor 4 adds the strategy account book snapshot.
* Minor 5 revises the strategy submit/cancel/result commands: they carry the
  SDK request fields (signal, metadata version, tags, position bucket) and a
  semantic fingerprint that the decoder recomputes; results carry the
  fingerprint of the command they answer. Older command shapes are refused.
  Minor 5 also adds *typed parts* (:func:`encode_typed_part`), the
  service-operation registry (:data:`TYPED_SERVICE_OPERATIONS`,
  :data:`GENERIC_SERVICE_OPERATIONS`) and the connect-time typed contract
  declaration (:func:`typed_contract_declaration`).

Field values are data, not proof: a decoded message does not authenticate its
source or grant trading permission (plan INV-05).
"""

from __future__ import annotations

import copy as _copy
import dataclasses
import enum
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from types import MappingProxyType
from typing import Any, TypeAlias, cast

from bt_api_base._wire_v1 import account as _account_codec
from bt_api_base._wire_v1 import book as _book_codec
from bt_api_base._wire_v1 import execution as _execution_codec
from bt_api_base._wire_v1 import market as _market_codec
from bt_api_base._wire_v1.common import canonical_decimal, parse_decimal
from bt_api_base._wire_v1.errors import WireCodecError as _WireCodecError
from bt_api_base.account_book_protocol import (
    StrategyAccountBookSnapshot,
)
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
from bt_api_base.execution_command_wire_protocol import (
    StrategyCancelCommand,
    StrategyCommandResult,
    StrategySubmitCommand,
)
from bt_api_base.execution_query_protocol import ExecutionOrderRecord, ExecutionTradeRecord
from bt_api_base.execution_row_observation_protocol import (
    AccountExecutionOrderObservation,
    AccountExecutionTradeObservation,
)
from bt_api_base.market_history_protocol import MarketBar
from bt_api_base.market_tick_protocol import (
    MARKET_TICK_SCHEMA_VERSION,
    MarketTickPayload,
)
from bt_api_base.paper_fill_protocol import (
    MANAGED_PAPER_FILL_V2_FIELDS,
    MANAGED_PAPER_FILL_V2_SCHEMA,
)

__all__ = [
    "MAX_MESSAGE_BYTES",
    "SCHEMA_ID",
    "SUPPORTED_MAJOR",
    "SUPPORTED_MINOR",
    "GENERIC_SERVICE_OPERATIONS",
    "StreamPosition",
    "TYPED_PART_SCHEMA",
    "TYPED_SERVICE_OPERATIONS",
    "WireCodecError",
    "WireMessageV1",
    "account_observation_from_typed_map",
    "account_observation_to_typed_map",
    "canonical_decimal",
    "check_stream_successor",
    "check_typed_contract_declaration",
    "codec_backend",
    "decode_typed_part",
    "encode_typed_part",
    "typed_contract_declaration",
    "DEFAULT_DECIMAL_FIELDS",
    "command_fingerprint",
    "decode_message",
    "encode_message",
    "parse_decimal",
    "schema_digest",
    "service_operation_contract",
]

SCHEMA_ID = "bt_api.wire.v1"
SUPPORTED_MAJOR = 1
SUPPORTED_MINOR = 5
MAX_MESSAGE_BYTES = 64 * 1024
MAX_DEPTH = 8
MAX_CONTAINER_LEN = 256
MAX_STR_LEN = 4096
_MAX_DECIMAL_CHARS = 40
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1

_DECIMAL_RE = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]*[1-9])?")
_EXT_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_ENVELOPE_KEYS = frozenset({"schema_id", "major", "minor", "kind", "stream", "data"})
_STREAM_KEYS = frozenset({"stream_id", "epoch", "sequence"})
ACCOUNT_OBSERVATION_MAP_SCHEMA = "bt_api.account.observation.map"
_ACCOUNT_OBSERVATION_MAP_VERSION = 1


# ``WireCodecError`` is defined in ``_wire_v1.errors`` so the private codecs
# can import it at module level (no cycle); it is re-exported here and its
# ``__module__`` pinned to the historical public path so repr, pickling and
# import identity are unchanged.
WireCodecError = _WireCodecError
WireCodecError.__module__ = __name__


@dataclasses.dataclass(frozen=True)
class StreamPosition:
    """Stream identity carried with every message."""

    stream_id: str
    epoch: str
    sequence: int

    def __post_init__(self) -> None:
        for name in ("stream_id", "epoch"):
            value = getattr(self, name)
            if type(value) is not str or not value or len(value) > MAX_STR_LEN:
                raise WireCodecError("WIRE_STREAM_INVALID")
        if type(self.sequence) is not int or not 1 <= self.sequence <= _INT64_MAX:
            raise WireCodecError("WIRE_STREAM_INVALID")

    def next(self) -> StreamPosition:
        """The successor in this epoch; exhaustion requires an epoch switch.

        ``sequence`` is a fixed signed-64-bit positive integer starting at 1.
        It never wraps inside an epoch.
        """

        if self.sequence >= _INT64_MAX:
            raise WireCodecError("WIRE_SEQUENCE_EXHAUSTED")
        return StreamPosition(self.stream_id, self.epoch, self.sequence + 1)

    def switch_epoch(self, epoch: str) -> StreamPosition:
        """Start a new epoch of the same stream at sequence 1."""

        if type(epoch) is not str or epoch == self.epoch:
            raise WireCodecError("WIRE_EPOCH_SWITCH_INVALID")
        return StreamPosition(self.stream_id, epoch, 1)


def check_stream_successor(
    previous: StreamPosition | None,
    current: StreamPosition,
    *,
    retired_epochs: frozenset[str] = frozenset(),
) -> None:
    """Accept only the exact next position of a stream (receiver side).

    Within an epoch the sequence must be exactly ``previous + 1``: a repeat is
    ``WIRE_SEQUENCE_REPLAY`` and a jump is ``WIRE_SEQUENCE_GAP``. A different
    epoch must start at sequence 1 and must not be a retired epoch. This only
    detects ordering; it does not authenticate the publisher (INV-05).
    """

    if type(current) is not StreamPosition or (
        previous is not None and type(previous) is not StreamPosition
    ):
        raise WireCodecError("WIRE_STREAM_INVALID")
    if type(retired_epochs) is not frozenset:
        raise WireCodecError("WIRE_STREAM_INVALID")
    if current.epoch in retired_epochs:
        raise WireCodecError("WIRE_EPOCH_RETIRED")
    if previous is None:
        return
    if current.stream_id != previous.stream_id:
        raise WireCodecError("WIRE_STREAM_MISMATCH")
    if current.epoch != previous.epoch:
        if current.sequence != 1:
            raise WireCodecError("WIRE_EPOCH_SWITCH_INVALID")
        return
    if current.sequence <= previous.sequence:
        raise WireCodecError("WIRE_SEQUENCE_REPLAY")
    if current.sequence != previous.sequence + 1:
        raise WireCodecError("WIRE_SEQUENCE_GAP")


@dataclasses.dataclass(frozen=True)
class WireMessageV1:
    """One decoded message: a frozen Base container plus its stream identity."""

    kind: str
    payload: Any
    stream: StreamPosition
    minor: int
    extensions: Mapping[str, Mapping[str, Any]]


# ---------------------------------------------------------------------------
# Decimal grammar (implemented in _wire_v1.common; re-exported for callers)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Kind registry (conversions live in _wire_v1.*; tables are re-exported here
# because tests and schema_digest read them from this module)
# ---------------------------------------------------------------------------

# Re-exported under the historical private names: tests read/replace these
# attributes on this module and schema_digest() looks them up here.

_ACCOUNT_DECIMALS = _account_codec.ACCOUNT_DECIMALS
_account_decimal_fields = _account_codec.account_decimal_fields
_check_account_declared_state = _account_codec.check_account_declared_state
_encode_account = _account_codec.encode_account
_decode_account = _account_codec.decode_account
_encode_account_row = _account_codec.encode_account_row
_decode_account_row = _account_codec.decode_account_row
_encode_position = _account_codec.encode_position
_decode_position = _account_codec.decode_position
_encode_open_order = _account_codec.encode_open_order
_decode_open_order = _account_codec.decode_open_order

_BOOK_FIELDS = _book_codec.BOOK_FIELDS
_BOOK_DECIMAL_MAPS = _book_codec.BOOK_DECIMAL_MAPS
_COST_FIELDS = _book_codec.COST_FIELDS
_CUT_FIELDS = _book_codec.CUT_FIELDS
_WATERMARK_FIELDS = _book_codec.WATERMARK_FIELDS

_EXECUTION_ROW_DECIMALS = _execution_codec.EXECUTION_ROW_DECIMALS
_encode_execution_row = _execution_codec.encode_execution_row
_decode_execution_row = _execution_codec.decode_execution_row
_encode_execution_order = _execution_codec.encode_execution_order
_decode_execution_order = _execution_codec.decode_execution_order
_encode_execution_trade = _execution_codec.encode_execution_trade
_decode_execution_trade = _execution_codec.decode_execution_trade
_encode_strategy_command = _execution_codec.encode_strategy_command
_decode_strategy_command = _execution_codec.decode_strategy_command
_decode_strategy_submit = _execution_codec.decode_strategy_submit
_decode_strategy_cancel = _execution_codec.decode_strategy_cancel
_decode_strategy_result = _execution_codec.decode_strategy_result

_TICK_FLOATS = _market_codec.TICK_FLOATS
_TICK_ENUMS = _market_codec.TICK_ENUMS
_TICK_TUPLES = _market_codec.TICK_TUPLES
_TICK_FIELDS = _market_codec.TICK_FIELDS
_INSTRUMENT_FIELDS = _market_codec.INSTRUMENT_FIELDS
_BAR_FIELDS = _market_codec.BAR_FIELDS
_FILL_DECIMALS = _market_codec.FILL_DECIMALS
_FILL_INTEGERS = _market_codec.FILL_INTEGERS
_FillFact = _market_codec.FillFact
_encode_tick = _market_codec.encode_tick
_decode_tick = _market_codec.decode_tick
_encode_bar = _market_codec.encode_bar
_decode_bar = _market_codec.decode_bar
_encode_fill = _market_codec.encode_fill
_decode_fill = _market_codec.decode_fill

# ``_COST_DECIMALS`` stays here: tests replace it and ``schema_digest`` reads it.
# The book codec receives it explicitly so it never imports this module.
_COST_DECIMALS = ("quantity", "cost_basis", "average_cost")


def _encode_strategy_book(snapshot: StrategyAccountBookSnapshot) -> dict[str, Any]:
    return cast(
        "dict[str, Any]", _book_codec.encode_strategy_book(snapshot, cost_decimals=_COST_DECIMALS)
    )


def _decode_strategy_book(data: Mapping[str, Any]) -> StrategyAccountBookSnapshot:
    return _book_codec.decode_strategy_book(data, cost_decimals=_COST_DECIMALS)


# Normative registry for the semantics of minor-2 account messages. Changes to
# these rules (including changes in account_protocol validators) MUST update
# this revision/manifest and the compatible wire version as appropriate.
# The digest binds this declared contract, not arbitrary Python source code;
# behavioural regression tests are still required to detect implementation
# drift from the declaration.
_ACCOUNT_WIRE_SEMANTICS = {
    "revision": 1,
    "common": {
        "source_is_not_authority": True,
        "decimal_format": "canonical-signed-base10-no-exponent-no-negative-zero",
        "decimal_max_characters": _MAX_DECIMAL_CHARS,
        "utc_timestamp": "explicit-Z-up-to-6-fractional-digits",
        "max_message_bytes": MAX_MESSAGE_BYTES,
        "max_depth": MAX_DEPTH,
        "max_array_and_map_length": MAX_CONTAINER_LEN,
        "max_string_bytes": MAX_STR_LEN,
    },
    "account_scope": {
        "provider_and_environment": "exact-match",
        "venue": "exact-match-except-ctp-simnow",
        "ctp_simnow_instrument_venues": ["CFFEX", "CZCE", "DCE", "GFEX", "INE", "SHFE"],
        "instrument_and_resource_product_type": "exact-match",
        "account_key_is_provider_claim_not_authority": True,
    },
    "snapshot": {
        "consistency": ["multi_query", "provider_atomic"],
        "coverage": "nonempty-unique-resources-containing-all-rows",
        "balances_complete_and_positions_complete": "exact-bool",
        "open_orders": "missing-means-unknown-present-empty-is-not-missing",
        "open_orders_complete": "true-only-if-open-orders-present",
        "row_uniqueness": "balance-resource-currency-position-resource-instrument-side-order-resource-instrument-id",
        "time_order": "started-at-most-completed-each-row-at-most-completed",
    },
    "balance": {
        "total_available_locked": "each-optional-signed-decimal",
        "missing_differs_from_zero": True,
    },
    "valuation": {
        "available_cash_and_equity": "each-optional-signed-decimal",
        "currency_conversion_implied": False,
    },
    "position": {
        "sides": ["long", "net", "short"],
        "quantity": "required-signed-net-nonnegative-long-short",
        "average_price": "optional-signed-decimal",
        "missing_row_means_zero": False,
        "single_row_proves_complete_snapshot": False,
    },
    "open_order": {
        "sides": ["buy", "sell"],
        "position_sides": ["long", "net", "short"],
        "statuses": ["open", "partially_filled"],
        "quantity": "positive",
        "filled_quantity": "at-least-zero-and-less-than-quantity",
        "status_filled_relation": "open-zero-partially-filled-positive",
        "limit_and_stop_price": "optional-signed-decimal",
        "reduce_only": "exact-bool-or-null",
        "time_order": "created-at-most-observed",
        "terminal_or_strategy_ownership": False,
    },
}


def _check_account_wire_bounds(root: Any) -> None:
    """Apply the decoder's collection/string limits before publishing."""
    stack = [root]
    while stack:
        value = stack.pop()
        if type(value) is dict:
            if len(value) > MAX_CONTAINER_LEN:
                raise WireCodecError("WIRE_VALUE_INVALID")
            stack.extend(value.keys())
            stack.extend(value.values())
        elif type(value) is list:
            if len(value) > MAX_CONTAINER_LEN:
                raise WireCodecError("WIRE_VALUE_INVALID")
            stack.extend(value)
        elif type(value) is str:
            try:
                encoded = value.encode("utf-8", errors="strict")
            except UnicodeEncodeError:
                raise WireCodecError("WIRE_VALUE_INVALID") from None
            if len(encoded) > MAX_STR_LEN:
                raise WireCodecError("WIRE_VALUE_INVALID")


# Each entry is (payload type or marker, encoder, decoder); spelled out so the
# facade's ``entry[1](payload)``/``entry[2](body)`` calls stay typed.
_KindEncoder: TypeAlias = Callable[[Any], dict[str, Any]]
_KindDecoder: TypeAlias = Callable[[Mapping[str, Any]], Any]
_KindEntry: TypeAlias = tuple[type[Any], _KindEncoder, _KindDecoder]
_KINDS: dict[str, _KindEntry] = {
    "tick": (MarketTickPayload, _encode_tick, _decode_tick),
    "bar": (MarketBar, _encode_bar, _decode_bar),
    "fill": (_FillFact, _encode_fill, _decode_fill),
    "account": (AccountObservation, _encode_account, _decode_account),
    "account_position": (AccountPositionObservation, _encode_position, _decode_position),
    "account_open_order": (AccountOpenOrderObservation, _encode_open_order, _decode_open_order),
    "execution_order": (
        AccountExecutionOrderObservation,
        _encode_execution_order,
        _decode_execution_order,
    ),
    "execution_trade": (
        AccountExecutionTradeObservation,
        _encode_execution_trade,
        _decode_execution_trade,
    ),
    "strategy_submit": (StrategySubmitCommand, _encode_strategy_command, _decode_strategy_submit),
    "strategy_cancel": (StrategyCancelCommand, _encode_strategy_command, _decode_strategy_cancel),
    "strategy_result": (StrategyCommandResult, _encode_strategy_command, _decode_strategy_result),
    "strategy_account_book": (
        StrategyAccountBookSnapshot,
        _encode_strategy_book,
        _decode_strategy_book,
    ),
}


_COMMAND_KINDS = frozenset({"strategy_submit", "strategy_cancel", "strategy_result"})
_BOUNDED_KINDS = frozenset(
    {
        "account",
        "account_position",
        "account_open_order",
        "execution_order",
        "execution_trade",
        "strategy_submit",
        "strategy_cancel",
        "strategy_result",
        "strategy_account_book",
    }
)

# ---------------------------------------------------------------------------
# Typed parts and the service-operation registry (minor 5, acceptance G5)
# ---------------------------------------------------------------------------

#: A typed part is one registered kind nested in a v3 service envelope
#: payload. It is encoded once by the producer and rebuilt by the receiver
#: directly into the Base object; no base64 or second MessagePack layer.
TYPED_PART_SCHEMA = "bt_api.wire.v1.part"
_TYPED_PART_VERSION = 1
_TYPED_PART_FIELDS = frozenset(
    {"schema_id", "schema_version", "major", "minor", "registry_digest", "kind", "data"}
)
#: Stream kinds (tick, bar, fill) travel as stream messages, not RPC parts.
_TYPED_PART_KINDS = _BOUNDED_KINDS

#: Service operations whose business payload is a typed contract. ``form``
#: names the nested representation and ``reply``/``request`` the kind. Any
#: generic representation of these payloads must be refused by receivers.
TYPED_SERVICE_OPERATIONS: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        "account.snapshot.typed": MappingProxyType(
            {
                "reply": "account",
                "form": "account_observation_map",
                "location": "result.snapshot.payload.observation",
            }
        ),
        "execution.account_books.query": MappingProxyType(
            {
                "reply": "strategy_account_book",
                "form": "typed_part",
                "location": "result.strategy_account_book",
                "views": "OWNER_BOOK",
            }
        ),
        # Iteration 60 WP6: the order-entry request is one typed command part
        # and the reply carries a typed result bound to its fingerprint.
        "orders.submit": MappingProxyType(
            {
                "request": "strategy_submit",
                "reply": "strategy_result",
                "form": "typed_part",
                "location": "arguments.command",
                "reply_location": "result.command_result",
            }
        ),
        "orders.cancel": MappingProxyType(
            {
                "request": "strategy_cancel",
                "reply": "strategy_result",
                "form": "typed_part",
                "location": "arguments.command",
                "reply_location": "result.command_result",
            }
        ),
    }
)

#: Operations that still use generic MessagePack maps, each with the reason.
#: Exact names take precedence over ``family.*`` entries. Together with
#: :data:`TYPED_SERVICE_OPERATIONS` this covers the SDK/Gateway service
#: surface; :func:`service_operation_contract` refuses an unlisted operation.
GENERIC_SERVICE_OPERATIONS: Mapping[str, str] = MappingProxyType(
    {
        "service.*": "control plane; discover carries the typed contract declaration",
        "account.snapshot": "legacy generic form of account.snapshot.typed; explicit opt-in only",
        "account.read_after": "journal event pages; state/view-delta events have no typed kind",
        "account.head": "cursor control; no business payload",
        "account.progress": "consumer cursor control; no business payload",
        "account.ack": "consumer cursor control; no business payload",
        "account.configuration": "deployment metadata; no typed kind",
        "account.server_time_probe": "clock probe; no typed kind",
        "account.instrument_metadata": "provider metadata parsed by the provider parser",
        "account.reconciliation_cut": "reconciliation diagnostic; no typed kind",
        "execution.account_books.query:non-owner-views": "recovery/journal views; no typed kind",
        "orders.submit:binding-less-hosts": (
            "legacy SDK request map, only on hosts configured without command_bindings:"
            " group and account-group owners, approved-target/recovery owners (the CTP"
            " execution runtime host requires its declared command_binding since iteration"
            " 60); configured clients always send typed"
        ),
        "orders.cancel:binding-less-hosts": (
            "legacy SDK request map, only on hosts configured without command_bindings:"
            " group and account-group owners, approved-target/recovery owners (the CTP"
            " execution runtime host requires its declared command_binding since iteration"
            " 60); configured clients always send typed"
        ),
        "orders.*": "durable execution records, group legs and recovery references; no typed kind",
        "market.*": "market event/read envelopes; tick/bar stream kinds are not used on this path",
        "analysis.*": "research analysis jobs; no typed kind",
        "events.*": "framework event append; no typed kind",
        "groups.*": "group order workflows; no typed kind",
        "monitor.*": "monitor control and reads; no typed kind",
        "owner.*": "account owner control; no typed kind",
        "paper.*": "paper import workflow; no typed kind",
        "policy.*": "risk policy and budget workflow; no typed kind",
        "reservations.*": "reservation workflow; no typed kind",
        "risk.*": "risk journal reads; no typed kind",
        "telemetry.*": "telemetry; no typed kind",
    }
)


def service_operation_contract(operation: str) -> tuple[str, Any]:
    """Return ``("typed", entry)`` or ``("generic", reason)`` for an operation.

    An operation in neither registry has no approved wire contract and is
    refused with ``WIRE_OPERATION_UNREGISTERED``.
    """

    if type(operation) is not str or not operation:
        raise WireCodecError("WIRE_OPERATION_UNREGISTERED")
    if operation in TYPED_SERVICE_OPERATIONS:
        return "typed", TYPED_SERVICE_OPERATIONS[operation]
    if operation in GENERIC_SERVICE_OPERATIONS:
        return "generic", GENERIC_SERVICE_OPERATIONS[operation]
    family = operation.split(".", 1)[0] + ".*"
    if family in GENERIC_SERVICE_OPERATIONS:
        return "generic", GENERIC_SERVICE_OPERATIONS[family]
    raise WireCodecError("WIRE_OPERATION_UNREGISTERED")


_SCHEMA_DIGEST_CACHE: tuple[tuple[Any, ...], tuple[Any, ...], str] | None = None


def _schema_fast_refs() -> tuple[Any, ...]:
    return (
        SCHEMA_ID,
        SUPPORTED_MAJOR,
        SUPPORTED_MINOR,
        ACCOUNT_OBSERVATION_MAP_SCHEMA,
        _ACCOUNT_OBSERVATION_MAP_VERSION,
        MARKET_TICK_SCHEMA_VERSION,
        MANAGED_PAPER_FILL_V2_SCHEMA,
        MANAGED_PAPER_FILL_V2_FIELDS,
        _TICK_FIELDS,
        _INSTRUMENT_FIELDS,
        _TICK_FLOATS,
        _BAR_FIELDS,
        _FILL_DECIMALS,
        _FILL_INTEGERS,
        AccountObservation._FIELDS,
        AccountObservation._LEGACY_FIELDS,
        AccountKey._FIELDS,
        AccountResourceKey._FIELDS,
        AccountBalance._FIELDS,
        AccountPosition._FIELDS,
        AccountOpenOrder._FIELDS,
        AccountValuation._FIELDS,
        AccountPositionObservation._FIELDS,
        AccountOpenOrderObservation._FIELDS,
        AccountExecutionOrderObservation._FIELDS,
        AccountExecutionTradeObservation._FIELDS,
        ExecutionOrderRecord,
        ExecutionTradeRecord,
        StrategySubmitCommand,
        StrategyCancelCommand,
        StrategyCommandResult,
        _BOOK_FIELDS,
        _BOOK_DECIMAL_MAPS,
        _COST_FIELDS,
        _COST_DECIMALS,
        _CUT_FIELDS,
        _WATERMARK_FIELDS,
        TYPED_PART_SCHEMA,
        _TYPED_PART_VERSION,
        _TYPED_PART_FIELDS,
        _TYPED_PART_KINDS,
    )


def _snapshot_mutable_tables() -> tuple[Any, ...]:
    return (
        _copy.deepcopy(_ACCOUNT_WIRE_SEMANTICS),
        dict(_TICK_ENUMS),
        _copy.deepcopy(_ACCOUNT_DECIMALS),
        _copy.deepcopy(_EXECUTION_ROW_DECIMALS),
        {k: dict(v) for k, v in TYPED_SERVICE_OPERATIONS.items()},
        dict(GENERIC_SERVICE_OPERATIONS),
    )


def schema_digest() -> str:
    """Digest of the v1 kind registry, compared in the connection handshake.

    Two peers with the same version but different field tables must refuse
    to talk instead of interpreting messages differently.
    """
    global _SCHEMA_DIGEST_CACHE
    fast_refs = _schema_fast_refs()
    current_maps = (
        _ACCOUNT_WIRE_SEMANTICS,
        _TICK_ENUMS,
        _ACCOUNT_DECIMALS,
        _EXECUTION_ROW_DECIMALS,
        TYPED_SERVICE_OPERATIONS,
        GENERIC_SERVICE_OPERATIONS,
    )
    cached = _SCHEMA_DIGEST_CACHE
    if cached is not None and fast_refs == cached[0] and current_maps == cached[1]:
        return cached[2]

    registry = {
        "schema_id": SCHEMA_ID,
        "major": SUPPORTED_MAJOR,
        "minor": SUPPORTED_MINOR,
        "account_wire_semantics": _ACCOUNT_WIRE_SEMANTICS,
        "account_observation_rpc_map": {
            "schema_id": ACCOUNT_OBSERVATION_MAP_SCHEMA,
            "schema_version": _ACCOUNT_OBSERVATION_MAP_VERSION,
            "kind": "account",
            "source_decimal_spelling": "preserve-exactly-or-reject",
            "cursor": "rpc-snapshot-cursor-not-a-stream-sequence",
        },
        "kinds": {
            "tick": {
                "payload_schema_version": MARKET_TICK_SCHEMA_VERSION,
                "quality_contract_ref": "nullable-v2-non-executable-when-null",
                "fields": list(_TICK_FIELDS),
                "instrument": list(_INSTRUMENT_FIELDS),
                "decimals": sorted(_TICK_FLOATS),
                "enums": {
                    k: [member.value for member in cast("Sequence[Any]", v)]
                    for k, v in sorted(_TICK_ENUMS.items())
                },
            },
            "bar": {"fields": list(_BAR_FIELDS)},
            "fill": {
                "schema": MANAGED_PAPER_FILL_V2_SCHEMA,
                "fields": sorted(MANAGED_PAPER_FILL_V2_FIELDS),
                "decimals": list(_FILL_DECIMALS),
                "integers": list(_FILL_INTEGERS),
            },
            "account": {
                "introduced_minor": 2,
                "observation_fields": sorted(AccountObservation._FIELDS),
                "without_open_orders_fields": sorted(AccountObservation._LEGACY_FIELDS),
                "account_key_fields": sorted(AccountKey._FIELDS),
                "resource_fields": sorted(AccountResourceKey._FIELDS),
                "instrument_fields": list(_INSTRUMENT_FIELDS),
                "balance_fields": sorted(AccountBalance._FIELDS),
                "position_fields": sorted(AccountPosition._FIELDS),
                "open_order_fields": sorted(AccountOpenOrder._FIELDS),
                "valuation_fields": sorted(AccountValuation._FIELDS),
                "decimals": _ACCOUNT_DECIMALS,
            },
            "account_position": {
                "introduced_minor": 2,
                "fields": sorted(AccountPositionObservation._FIELDS),
                "account_key_fields": sorted(AccountKey._FIELDS),
                "resource_fields": sorted(AccountResourceKey._FIELDS),
                "instrument_fields": list(_INSTRUMENT_FIELDS),
                "position_fields": sorted(AccountPosition._FIELDS),
                "decimals": _ACCOUNT_DECIMALS["positions"],
            },
            "account_open_order": {
                "introduced_minor": 2,
                "fields": sorted(AccountOpenOrderObservation._FIELDS),
                "account_key_fields": sorted(AccountKey._FIELDS),
                "resource_fields": sorted(AccountResourceKey._FIELDS),
                "instrument_fields": list(_INSTRUMENT_FIELDS),
                "open_order_fields": sorted(AccountOpenOrder._FIELDS),
                "decimals": _ACCOUNT_DECIMALS["open_orders"],
            },
            "execution_order": {
                "introduced_minor": 3,
                "fields": sorted(AccountExecutionOrderObservation._FIELDS),
                "account_fields": sorted(AccountKey._FIELDS),
                "row_fields": [f.name for f in dataclasses.fields(ExecutionOrderRecord)],
                "decimal_fields": _EXECUTION_ROW_DECIMALS["order"],
                "semantics_revision": 1,
                "semantics": {
                    "status": [
                        "open",
                        "partially_filled",
                        "partially_filled_canceled",
                        "partially_filled_terminal",
                        "terminal_unfilled",
                        "unknown",
                        "filled",
                        "canceled",
                        "rejected",
                        "trigger_pending",
                        "triggered",
                    ],
                    "quantity": "positive; filled-nonnegative-and-at-most-quantity",
                    "scope": "exact-provider-environment-product-and-account-venue-with-ctp-simnow-rule",
                    "binding": "declared-only; independently-verify-source-and-intent",
                    "terminality": "provider-status-is-unverified; quantity-and-terminal-proof-required",
                },
            },
            "execution_trade": {
                "introduced_minor": 3,
                "fields": sorted(AccountExecutionTradeObservation._FIELDS),
                "account_fields": sorted(AccountKey._FIELDS),
                "row_fields": [f.name for f in dataclasses.fields(ExecutionTradeRecord)],
                "decimal_fields": _EXECUTION_ROW_DECIMALS["trade"],
                "semantics_revision": 1,
                "semantics": {
                    "quantity_and_price": "positive-canonical-decimal",
                    "scope": "exact-provider-environment-product-and-account-venue-with-ctp-simnow-rule",
                    "order_binding": "declared-only; independently-verify-source-and-order",
                    "fees": "not-present-and-not-implied-zero",
                },
            },
            "strategy_submit": {
                "introduced_minor": 5,
                "fields": [f.name for f in dataclasses.fields(StrategySubmitCommand)]
                + ["semantic_fingerprint"],
                "account_fields": sorted(AccountKey._FIELDS),
                "instrument_fields": list(_INSTRUMENT_FIELDS),
                "decimal_fields": ["quantity", "limit_price"],
                "semantics_revision": 2,
                "semantics": {
                    "sides": ["buy", "sell"],
                    "order_types": ["market", "limit"],
                    "time_in_force": ["GTC", "GFD", "DAY", "IOC", "FOK"],
                    "quantity_units": ["base", "contracts", "lots", "native"],
                    "quantity_and_limit_price": "positive-canonical-decimal; market-has-no-limit",
                    "price_currency": "optional; None-means-unknown-not-zero-or-default",
                    "position_side": ["long", "short", "net", None],
                    "position_effect": ["open", "close", "close_today", "close_yesterday", None],
                    "position_mode": ["net", "dual_side", None],
                    "position_bucket": ["today", "yesterday", None],
                    "hedge_class": ["speculation", "arbitrage", "hedge", None],
                    "reduce_only": "exact-bool; true-conflicts-with-explicit-open-effect",
                    "deadline": "optional-utc-epoch-ns; None-does-not-prove-validity",
                    "tags": "at-most-16-sorted-unique-reference-keys; text-values",
                    "semantic_fingerprint": "sha256-of-kind-account-route-strategy-idempotency"
                    "-and-business-fields; excludes-request_id-and-run_id; recomputed-on-decode",
                    "authorization": "not-provided; source-scope-and-idempotency-must-be-verified",
                    "unrepresentable_fields": "must-be-rejected-by-converter-never-dropped",
                },
            },
            "strategy_cancel": {
                "introduced_minor": 5,
                "fields": [f.name for f in dataclasses.fields(StrategyCancelCommand)]
                + ["semantic_fingerprint"],
                "account_fields": sorted(AccountKey._FIELDS),
                "instrument_fields": list(_INSTRUMENT_FIELDS),
                "semantics_revision": 2,
                "semantics": "client-order-id-required; no-authority-or-provider-identity-proof; "
                "semantic-fingerprint-recomputed-on-decode",
            },
            "strategy_account_book": {
                "introduced_minor": 4,
                "fields": list(_BOOK_FIELDS),
                "decimal_maps": list(_BOOK_DECIMAL_MAPS),
                "position_cost_fields": list(_COST_FIELDS),
                "position_cost_decimals": list(_COST_DECIMALS),
                "ledger_cut_fields": list(_CUT_FIELDS),
                "watermark_fields": list(_WATERMARK_FIELDS),
                "semantics_revision": 2,
                "semantics": {
                    "decimals": "canonical-lexeme; numerically-exact-round-trip-or-reject",
                    "rows": "at-most-wire-container-limit; larger-books-are-refused",
                    "financials": "only-with-complete-financial-cut; else-no-financial-rows",
                    "authority": "declared-only; route-and-owner-binding-verified-by-caller",
                    # R2-D: contract version 2 declares the cut identity.
                    "contract_version": "exactly-2; other-versions-refused",
                    "same_transaction": "position-and-financial-cut-ids-equal; verdict-BALANCED",
                },
            },
            "strategy_result": {
                "introduced_minor": 5,
                "fields": [f.name for f in dataclasses.fields(StrategyCommandResult)],
                "account_fields": sorted(AccountKey._FIELDS),
                "semantics_revision": 2,
                "semantics": {
                    "operation": ["submit", "cancel"],
                    "outcome": ["unknown", "accepted", "rejected"],
                    "accepted": "acknowledgement-only-not-terminal-or-authentication-proof",
                    "unknown": "not-safe-resubmit-or-rejection",
                    "observed_at": "optional-utc-epoch-ns-with-optional-source-precision-ns",
                    "command_fingerprint": "semantic-fingerprint-of-the-answered-command",
                },
            },
        },
        "typed_part": {
            "schema_id": TYPED_PART_SCHEMA,
            "schema_version": _TYPED_PART_VERSION,
            "fields": sorted(_TYPED_PART_FIELDS),
            "kinds": sorted(_TYPED_PART_KINDS),
        },
        "service_operations": {
            "typed": {
                name: dict(sorted(entry.items()))
                for name, entry in sorted(TYPED_SERVICE_OPERATIONS.items())
            },
            "generic": dict(sorted(GENERIC_SERVICE_OPERATIONS.items())),
        },
    }
    blob = json.dumps(registry, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(blob).hexdigest()
    _SCHEMA_DIGEST_CACHE = (fast_refs, _snapshot_mutable_tables(), digest)
    return digest


# ---------------------------------------------------------------------------
# Encode / decode
# ---------------------------------------------------------------------------


def codec_backend() -> str:
    """Return ``"c"`` when msgpack's C extension is active, else ``"python"``.

    Wire contract v1 is only a performance improvement over JSON with the C
    extension (iteration 60.10 measurement); deployments should check this.
    """
    try:
        import msgpack
    except ImportError:
        return "python"
    return (
        "c"
        if getattr(msgpack.unpackb, "__module__", None) == "msgpack._cmsgpack"
        and getattr(msgpack.Packer, "__module__", None) == "msgpack._cmsgpack"
        else "python"
    )


def _msgpack() -> Any:
    try:
        import msgpack
    except ImportError:  # pragma: no cover - exercised only without the extra
        raise WireCodecError("WIRE_CODEC_UNAVAILABLE") from None
    return msgpack


def _check_extensions(extensions: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(extensions, Mapping) or len(extensions) > 16:
        raise WireCodecError("WIRE_EXTENSION_INVALID")
    checked: dict[str, dict[str, Any]] = {}
    for provider, fields in extensions.items():
        if type(provider) is not str or not _EXT_KEY_RE.fullmatch(provider):
            raise WireCodecError("WIRE_EXTENSION_INVALID")
        if not isinstance(fields, Mapping) or len(fields) > 64:
            raise WireCodecError("WIRE_EXTENSION_INVALID")
        values: dict[str, Any] = {}
        for key, value in fields.items():
            if type(key) is not str or not _EXT_KEY_RE.fullmatch(key):
                raise WireCodecError("WIRE_EXTENSION_INVALID")
            if value is not None and type(value) not in (str, int, bool):
                raise WireCodecError("WIRE_EXTENSION_INVALID")
            values[key] = value
        checked[provider] = values
    return checked


def encode_message(
    kind: str,
    payload: Any,
    *,
    stream: StreamPosition,
    extensions: Mapping[str, Mapping[str, Any]] | None = None,
) -> bytes:
    """Encode one frozen Base container into a v1 MessagePack message."""

    if type(kind) is not str:
        raise WireCodecError("WIRE_KIND_INVALID")
    entry = _KINDS.get(kind)
    if entry is None:
        raise WireCodecError("WIRE_KIND_INVALID")
    if entry[0] is _FillFact:
        if not isinstance(payload, Mapping):
            raise WireCodecError("WIRE_KIND_INVALID")
    elif type(payload) is not entry[0]:
        raise WireCodecError("WIRE_KIND_INVALID")
    if type(stream) is not StreamPosition:
        raise WireCodecError("WIRE_STREAM_INVALID")
    message: dict[str, Any] = {
        "schema_id": SCHEMA_ID,
        "major": SUPPORTED_MAJOR,
        "minor": SUPPORTED_MINOR,
        "kind": kind,
        "stream": {
            "stream_id": stream.stream_id,
            "epoch": stream.epoch,
            "sequence": stream.sequence,
        },
        "data": entry[1](payload),
    }
    if extensions:
        message["ext"] = _check_extensions(extensions)
    if kind in _BOUNDED_KINDS:
        _check_values(message)
        _check_account_wire_bounds(message)
    data = _msgpack().packb(message, use_bin_type=True)
    if len(data) > MAX_MESSAGE_BYTES:
        raise WireCodecError("WIRE_MESSAGE_TOO_LARGE")
    return cast("bytes", data)


def _no_duplicates(pairs: list[tuple[Any, Any]]) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for key, value in pairs:
        if type(key) is not str:
            raise WireCodecError("WIRE_MAP_KEY_INVALID")
        if key in result:
            raise WireCodecError("WIRE_DUPLICATE_KEY")
        result[key] = value
    return result


def _reject_ext(code: int, data: bytes) -> Any:
    raise WireCodecError("WIRE_EXTENSION_TYPE_INVALID")


_PLAIN_SCALARS = frozenset({str, bool, type(None)})


def _check_values(root: Any) -> None:
    """Reject floats, binary, out-of-range integers and over-deep nesting.

    Iterative with a fast path for the common scalar types: this check runs
    on every received message, so it avoids per-value recursion.
    """
    stack = [(root, 0)]
    pop = stack.pop
    push = stack.append
    while stack:
        value, depth = pop()
        if depth > MAX_DEPTH:
            raise WireCodecError("WIRE_DEPTH_EXCEEDED")
        kind = type(value)
        if kind in _PLAIN_SCALARS:
            continue
        if kind is int:
            if not _INT64_MIN <= value <= _INT64_MAX:
                raise WireCodecError("WIRE_INTEGER_RANGE")
        elif kind is dict:
            child = depth + 1
            for item in value.values():
                push((item, child))
        elif kind is list:
            child = depth + 1
            for item in value:
                push((item, child))
        elif kind is float:
            raise WireCodecError("WIRE_FLOAT_FORBIDDEN")
        else:
            raise WireCodecError("WIRE_VALUE_INVALID")


def _plain_typed_map(value: Any, depth: int = 0) -> Any:
    """Copy a service-frozen value while enforcing typed map limits.

    ``WireEnvelope`` freezes maps and lists as mapping proxies and tuples;
    only those exact built-in representations are accepted here.
    """
    if depth > MAX_DEPTH:
        raise WireCodecError("WIRE_DEPTH_EXCEEDED")
    kind = type(value)
    if kind in (dict, MappingProxyType):
        if len(value) > MAX_CONTAINER_LEN:
            raise WireCodecError("WIRE_VALUE_INVALID")
        result = {}
        for key, item in value.items():
            if type(key) is not str:
                raise WireCodecError("WIRE_MAP_KEY_INVALID")
            result[key] = _plain_typed_map(item, depth + 1)
        return result
    if kind in (tuple, list):
        if len(value) > MAX_CONTAINER_LEN:
            raise WireCodecError("WIRE_VALUE_INVALID")
        return [_plain_typed_map(item, depth + 1) for item in value]
    if value is None or kind in (str, bool):
        return value
    if kind is int and _INT64_MIN <= value <= _INT64_MAX:
        return value
    raise WireCodecError("WIRE_VALUE_INVALID")


def _check_typed_map_bounds(value: dict[str, Any]) -> None:
    _check_values(value)
    _check_account_wire_bounds(value)
    # A conservative text-size bound also caps the map before it enters the
    # independently bounded service envelope, without packing it twice.
    try:
        size = len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        raise WireCodecError("WIRE_VALUE_INVALID") from None
    if size > MAX_MESSAGE_BYTES:
        raise WireCodecError("WIRE_MESSAGE_TOO_LARGE")


def account_observation_to_typed_map(observation: AccountObservation) -> dict[str, Any]:
    """Create an account RPC value without a fictitious stream sequence.

    Decimal spelling is preserved exactly or rejected: changing it would
    change the existing journal snapshot's equal-cursor identity. This map is
    only data; service authentication and account authorization remain with
    the caller and receiver.
    """
    if type(observation) is not AccountObservation:
        raise WireCodecError("WIRE_KIND_INVALID")
    data = _encode_account(observation)
    if data != observation.to_dict():
        raise WireCodecError("WIRE_DECIMAL_NONCANONICAL")
    result = {
        "schema_id": ACCOUNT_OBSERVATION_MAP_SCHEMA,
        "schema_version": _ACCOUNT_OBSERVATION_MAP_VERSION,
        "major": SUPPORTED_MAJOR,
        "minor": SUPPORTED_MINOR,
        "kind": "account",
        "registry_digest": schema_digest(),
        "data": data,
    }
    _check_typed_map_bounds(result)
    return result


def account_observation_from_typed_map(value: Any) -> AccountObservation:
    """Validate and rebuild an account observation in an authenticated RPC."""
    raw = _plain_typed_map(value)
    if type(raw) is not dict or set(raw) != {
        "schema_id",
        "schema_version",
        "major",
        "minor",
        "kind",
        "registry_digest",
        "data",
    }:
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    _check_typed_map_bounds(raw)
    if raw["schema_id"] != ACCOUNT_OBSERVATION_MAP_SCHEMA or raw["kind"] != "account":
        raise WireCodecError("WIRE_SCHEMA_UNSUPPORTED")
    if (
        type(raw["schema_version"]) is not int
        or raw["schema_version"] != _ACCOUNT_OBSERVATION_MAP_VERSION
        or type(raw["major"]) is not int
        or raw["major"] != SUPPORTED_MAJOR
    ):
        raise WireCodecError("WIRE_SCHEMA_UNSUPPORTED")
    if (
        type(raw["minor"]) is not int
        or raw["minor"] != SUPPORTED_MINOR
        or type(raw["registry_digest"]) is not str
        or raw["registry_digest"] != schema_digest()
    ):
        # Another typed minor or registry: explicit refusal, never a fallback.
        raise WireCodecError("WIRE_TYPED_CONTRACT_MISMATCH")
    if type(raw["data"]) is not dict:
        raise WireCodecError("WIRE_PAYLOAD_INVALID")
    return _decode_account(raw["data"])


def encode_typed_part(kind: str, payload: Any) -> dict[str, Any]:
    """Encode one Base object as a typed part for a v3 envelope payload.

    The part names this receiver contract (schema, major, minor and registry
    digest). It is plain data: it does not authenticate the producer.
    """

    if type(kind) is not str or kind not in _TYPED_PART_KINDS:
        raise WireCodecError("WIRE_KIND_INVALID")
    entry = _KINDS[kind]
    if type(payload) is not entry[0]:
        raise WireCodecError("WIRE_KIND_INVALID")
    part = {
        "schema_id": TYPED_PART_SCHEMA,
        "schema_version": _TYPED_PART_VERSION,
        "major": SUPPORTED_MAJOR,
        "minor": SUPPORTED_MINOR,
        "registry_digest": schema_digest(),
        "kind": kind,
        "data": entry[1](payload),
    }
    _check_typed_map_bounds(part)
    return part


def decode_typed_part(value: Any, *, kind: str) -> Any:
    """Rebuild the Base object of one typed part of the expected ``kind``.

    A part produced against another typed contract (minor or registry digest)
    is refused with ``WIRE_TYPED_CONTRACT_MISMATCH``; there is no generic
    fallback. Accepts the frozen form of a decoded service envelope.
    """

    if type(kind) is not str or kind not in _TYPED_PART_KINDS:
        raise WireCodecError("WIRE_KIND_INVALID")
    raw = _plain_typed_map(value)
    if type(raw) is not dict or set(raw) != _TYPED_PART_FIELDS:
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    _check_typed_map_bounds(raw)
    if raw["schema_id"] != TYPED_PART_SCHEMA or raw["schema_version"] != _TYPED_PART_VERSION:
        raise WireCodecError("WIRE_SCHEMA_UNSUPPORTED")
    if type(raw["schema_version"]) is not int or type(raw["major"]) is not int:
        raise WireCodecError("WIRE_SCHEMA_UNSUPPORTED")
    if raw["major"] != SUPPORTED_MAJOR:
        raise WireCodecError("WIRE_MAJOR_UNSUPPORTED")
    if (
        type(raw["minor"]) is not int
        or raw["minor"] != SUPPORTED_MINOR
        or type(raw["registry_digest"]) is not str
        or raw["registry_digest"] != schema_digest()
    ):
        raise WireCodecError("WIRE_TYPED_CONTRACT_MISMATCH")
    if raw["kind"] != kind:
        raise WireCodecError("WIRE_KIND_INVALID")
    if type(raw["data"]) is not dict:
        raise WireCodecError("WIRE_PAYLOAD_INVALID")
    try:
        return _KINDS[kind][2](raw["data"])
    except WireCodecError:
        raise
    except Exception:
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None


_DECLARATION_FIELDS = frozenset({"schema_id", "major", "minor", "registry_digest"})


def typed_contract_declaration() -> dict[str, Any]:
    """This peer's typed contract, advertised in ``service.discover``."""

    return {
        "schema_id": SCHEMA_ID,
        "major": SUPPORTED_MAJOR,
        "minor": SUPPORTED_MINOR,
        "registry_digest": schema_digest(),
    }


def check_typed_contract_declaration(value: Any) -> None:
    """Refuse a peer whose typed contract differs from this one.

    Equal contracts are required: there is no downgrade to an older minor and
    no fallback to generic maps. ``WIRE_TYPED_CONTRACT_INVALID`` reports a
    malformed declaration and ``WIRE_TYPED_CONTRACT_MISMATCH`` any difference.
    """

    if type(value) is MappingProxyType:
        value = dict(value)
    if type(value) is not dict or set(value) != _DECLARATION_FIELDS:
        raise WireCodecError("WIRE_TYPED_CONTRACT_INVALID")
    if (
        type(value["schema_id"]) is not str
        or type(value["major"]) is not int
        or type(value["minor"]) is not int
        or type(value["registry_digest"]) is not str
    ):
        raise WireCodecError("WIRE_TYPED_CONTRACT_INVALID")
    if value != typed_contract_declaration():
        raise WireCodecError("WIRE_TYPED_CONTRACT_MISMATCH")


def decode_message(data: bytes, *, supported_minor: int = SUPPORTED_MINOR) -> WireMessageV1:
    """Strictly decode one v1 message into its frozen Base container."""

    if type(supported_minor) is not int or not 0 <= supported_minor <= SUPPORTED_MINOR:
        raise WireCodecError("WIRE_MINOR_UNSUPPORTED")
    if type(data) is not bytes:
        raise WireCodecError("WIRE_FRAME_INVALID")
    if len(data) > MAX_MESSAGE_BYTES:
        raise WireCodecError("WIRE_MESSAGE_TOO_LARGE")
    msgpack = _msgpack()
    try:
        message = msgpack.unpackb(
            data,
            raw=False,
            use_list=True,
            strict_map_key=False,  # key type is checked by _no_duplicates
            object_pairs_hook=_no_duplicates,
            ext_hook=_reject_ext,
            max_str_len=MAX_STR_LEN,
            max_bin_len=0,
            max_array_len=MAX_CONTAINER_LEN,
            max_map_len=MAX_CONTAINER_LEN,
            max_ext_len=0,
        )
    except WireCodecError:
        raise
    except msgpack.ExtraData:
        raise WireCodecError("WIRE_TRAILING_BYTES") from None
    except Exception:
        raise WireCodecError("WIRE_FRAME_INVALID") from None
    if not isinstance(message, dict):
        raise WireCodecError("WIRE_FRAME_INVALID")
    _check_values(message)

    keys = set(message)
    if not _ENVELOPE_KEYS.issubset(keys) or keys - _ENVELOPE_KEYS - {"ext"}:
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    if message["schema_id"] != SCHEMA_ID:
        raise WireCodecError("WIRE_SCHEMA_UNSUPPORTED")
    major, minor = message["major"], message["minor"]
    if type(major) is not int or major != SUPPORTED_MAJOR:
        raise WireCodecError("WIRE_MAJOR_UNSUPPORTED")
    if type(minor) is not int or minor < 0 or minor > supported_minor:
        raise WireCodecError("WIRE_MINOR_UNSUPPORTED")
    if type(message["kind"]) is not str:
        raise WireCodecError("WIRE_KIND_INVALID")
    entry = _KINDS.get(message["kind"])
    if entry is None:
        raise WireCodecError("WIRE_KIND_INVALID")
    stream = message["stream"]
    if not isinstance(stream, dict) or set(stream) != _STREAM_KEYS:
        raise WireCodecError("WIRE_STREAM_INVALID")
    position = StreamPosition(stream["stream_id"], stream["epoch"], stream["sequence"])
    body = message["data"]
    if not isinstance(body, dict):
        raise WireCodecError("WIRE_FIELD_SET_INVALID")
    if message["kind"] in {"account", "account_position", "account_open_order"} and minor < 2:
        raise WireCodecError("WIRE_MINOR_UNSUPPORTED")
    if message["kind"] in {"execution_order", "execution_trade"} and minor < 3:
        raise WireCodecError("WIRE_MINOR_UNSUPPORTED")
    if message["kind"] in _COMMAND_KINDS and minor < 5:
        # The minor-3 command shape had no fingerprint or SDK request fields.
        raise WireCodecError("WIRE_MINOR_UNSUPPORTED")
    if message["kind"] == "strategy_account_book" and minor < 4:
        raise WireCodecError("WIRE_MINOR_UNSUPPORTED")
    # A legacy v1.0 tick required a concrete rule reference. Do not let a
    # producer claim the older version while sending a v1.1 null value.
    if (
        message["kind"] == "tick"
        and minor == 0
        and "quality_contract_ref" in body
        and body["quality_contract_ref"] is None
    ):
        raise WireCodecError("WIRE_PAYLOAD_INVALID")
    try:
        payload = entry[2](body)
    except WireCodecError:
        raise
    except Exception:
        # Base container validation rejected the values.
        raise WireCodecError("WIRE_PAYLOAD_INVALID") from None
    extensions = _check_extensions(message.get("ext", {}))
    return WireMessageV1(
        kind=message["kind"],
        payload=payload,
        stream=position,
        minor=minor,
        extensions=extensions,
    )


# ---------------------------------------------------------------------------
# Command identity
# ---------------------------------------------------------------------------


DEFAULT_DECIMAL_FIELDS = frozenset(
    {
        "quantity",
        "price",
        "limit_price",
        "stop_price",
        "trigger_price",
        "notional",
        "amount",
    }
)


def command_fingerprint(
    command: Mapping[str, Any], *, decimal_fields: frozenset[str] = DEFAULT_DECIMAL_FIELDS
) -> str:
    """Semantic fingerprint used for "same command ID, same content" checks.

    Equivalent encodings produce the same fingerprint: key order, absent vs.
    ``None`` optional fields, and numerically equal values of the declared
    ``decimal_fields`` (``"1.50"``, ``1.5``, ``Decimal("1.5")``) all agree.
    Every other string, including identifiers such as ``"007"``, is compared
    verbatim. Any change of account, route, strategy, command type or
    business parameter changes the fingerprint.
    """

    if not isinstance(command, Mapping):
        raise WireCodecError("WIRE_VALUE_INVALID")

    def normalize(value: Any, key: str | None) -> Any:
        if key in decimal_fields and value is not None and not isinstance(value, bool):
            return {"$d": canonical_decimal(value)}
        if isinstance(value, Mapping):
            if any(type(item) is not str for item in value):
                raise WireCodecError("WIRE_MAP_KEY_INVALID")
            return {k: normalize(v, k) for k, v in value.items() if v is not None}
        if isinstance(value, (list, tuple)):
            return [normalize(item, None) for item in value]
        if isinstance(value, enum.Enum):
            return value.value
        if value is None or isinstance(value, (bool, str, int)):
            return value
        if isinstance(value, (float, Decimal)):
            return {"$d": canonical_decimal(value)}
        raise WireCodecError("WIRE_VALUE_INVALID")

    canonical = normalize(dict(command), None)
    blob = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()
