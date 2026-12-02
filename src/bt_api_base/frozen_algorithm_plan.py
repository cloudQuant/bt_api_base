"""Canonical frozen algorithm plan identity; no execution authority."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any, cast

_MAX_INT = 2**63 - 1
_MAX_SLOTS = 4096
_MAX_SNAPSHOT_BYTES = 1024 * 1024
_MAX_CONFIG_NODES = 100_000

PASS_SUPPORTED_ORDER_TYPES = frozenset({"limit", "market", "stop", "stop_limit", "conditional"})
PASS_LIMIT_REQUIRED_ORDER_TYPES = frozenset({"limit", "stop_limit"})
PASS_TRIGGER_REQUIRED_ORDER_TYPES = frozenset({"stop", "stop_limit", "conditional"})
LIMIT_ONLY_ALGORITHM_CLASSES = frozenset({"SLICE", "TWAP"})


class FrozenAlgorithmPlanError(ValueError):
    """Invalid bounded frozen plan."""


def _invalid():
    raise FrozenAlgorithmPlanError("invalid algorithm plan")


def _text(value, field):
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or not value.isprintable()
        or len(value.encode("utf-8", "strict")) > 256
    ):
        raise FrozenAlgorithmPlanError("invalid " + field)
    return value


def _integer(value: object, *, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= _MAX_INT:
        _invalid()
    return cast("int", value)


def _json_value(value: object) -> None:
    # Count every occurrence, including shared subtrees, before serializing.
    # This both bounds expansion cost and rejects cycles without expanding them.
    nodes = 0
    encoded_bytes = 0
    active: set[int] = set()

    def charge(byte_count: int, node_count: int = 1) -> None:
        nonlocal nodes, encoded_bytes
        nodes += node_count
        encoded_bytes += byte_count
        if nodes > _MAX_CONFIG_NODES or encoded_bytes > _MAX_SNAPSHOT_BYTES:
            _invalid()

    def visit(item: object, depth: int) -> None:
        if depth > 8:
            _invalid()
        if item is None:
            charge(4)
        elif type(item) is bool:
            charge(4 if item else 5)
        elif type(item) is int:
            _integer(item)
            charge(len(str(item)))
        elif type(item) is str:
            if len(item) > 256:
                _invalid()
            charge(len(json.dumps(item, ensure_ascii=True)))
        elif type(item) in (list, dict):
            if (type(item) is list and len(item) > _MAX_SLOTS) or (
                type(item) is dict and len(item) > 64
            ):
                _invalid()
            identity = id(item)
            if identity in active:
                _invalid()
            charge(
                2 + max(0, len(cast("list[Any] | dict[Any, Any]", item)) - 1)
            )  # Brackets/braces and commas.
            active.add(identity)
            try:
                if type(item) is list:
                    for entry in cast("list[Any]", item):
                        visit(entry, depth + 1)
                else:
                    for key, entry in cast("dict[Any, Any]", item).items():
                        if type(key) is not str or len(key) > 64:
                            _invalid()
                        charge(len(json.dumps(key, ensure_ascii=True)) + 1)  # Key and colon.
                        visit(entry, depth + 1)
            finally:
                active.remove(identity)
        else:
            _invalid()

    visit(value, 0)


def _encode(value: dict[str, object]) -> str:
    _json_value(value)
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    if len(text) > _MAX_SNAPSHOT_BYTES:
        _invalid()
    return text


def algorithm_plan_digest(plan):
    """Hash a bounded v1 envelope as sorted, ASCII, compact JSON bytes."""
    if (
        type(plan) is not dict
        or set(plan) != {"schema_version", "plan_version", "build_id", "schedule"}
        or type(plan["schema_version"]) is not int
        or plan["schema_version"] != 1
    ):
        raise FrozenAlgorithmPlanError("invalid algorithm plan")
    _text(plan["plan_version"], "plan_version")
    _text(plan["build_id"], "build_id")
    if type(plan["schedule"]) is not dict:
        raise FrozenAlgorithmPlanError("invalid algorithm plan")
    try:
        encoded = _encode(plan).encode("ascii")
    except (FrozenAlgorithmPlanError, TypeError, ValueError, UnicodeError) as error:
        raise FrozenAlgorithmPlanError("invalid algorithm plan") from error
    return hashlib.sha256(encoded).hexdigest()


def _finite_positive(text):
    """True for a finite, positive decimal lexeme (QA-01: ``Infinity``/``NaN`` are not prices)."""
    if type(text) is not str:
        return False
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return False
    return value.is_finite() and value > 0


def _same_finite_decimal(left, right):
    """Finite decimals that compare equal; non-finite or malformed input is False."""
    if type(left) is not str or type(right) is not str:
        return False
    try:
        a, b = Decimal(left), Decimal(right)
    except (InvalidOperation, ValueError):
        return False
    return a.is_finite() and b.is_finite() and a == b


def check_frozen_algorithm_plan(plan, spec):
    """Check persisted self-consistency without loading a current algorithm.

    Preserves v1 limit-only behavior for PASS v1, SLICE v1, and TWAP v1.
    PASS v2 (D62S-05 Scheme A2) additionally permits ``market``, ``stop``,
    ``stop_limit``, and ``conditional`` passthrough orders where ``parent_limit``
    may be ``None`` for non-limit order types while ``SLICE`` and ``TWAP`` remain
    strictly limit-only.
    """
    try:
        digest = algorithm_plan_digest(plan)
        schedule = plan["schedule"]
        if (
            set(schedule) != {"class", "version", "binding", "params"}
            or type(schedule["class"]) is not str
            or not schedule["class"]
            or type(schedule["version"]) is not int
            or schedule["version"] < 1
            or type(schedule["params"]) is not dict
            or type(schedule["binding"]) is not dict
            or set(schedule["binding"])
            != {"deadline_ns", "quantity_step", "parent_limit", "price_step", "retry_limit"}
            or type(schedule["binding"]["deadline_ns"]) is not int
            or schedule["binding"]["deadline_ns"] != spec["expires_at_ns"]
            or plan["plan_version"] != spec["plan_version"]
            or digest != spec["plan_digest"]
        ):
            raise ValueError

        schedule_class = schedule["class"]
        schedule_version = schedule["version"]
        parent_limit = schedule["binding"]["parent_limit"]
        spec_order_type = spec.get("order_type")

        if schedule_class in LIMIT_ONLY_ALGORITHM_CLASSES and spec_order_type not in (
            None,
            "limit",
        ):
            raise ValueError

        if schedule_class == "PASS" and schedule_version == 2:
            order_type = schedule["params"].get("order_type")
            if type(order_type) is not str or order_type not in PASS_SUPPORTED_ORDER_TYPES:
                raise ValueError
            if spec_order_type is not None and spec_order_type != order_type:
                raise ValueError
            # QA-01: a legacy spec that omits ``order_type`` can only vouch for a
            # limit order; every other PASS v2 type needs the spec to declare it.
            if spec_order_type is None and order_type != "limit":
                raise ValueError
            if order_type in PASS_LIMIT_REQUIRED_ORDER_TYPES:
                if not _same_finite_decimal(parent_limit, spec.get("limit_price")):
                    raise ValueError
            else:
                spec_limit = spec.get("limit_price")
                if parent_limit is None:
                    if spec_limit is not None:
                        raise ValueError
                elif not _same_finite_decimal(parent_limit, spec_limit):
                    raise ValueError
            if order_type in PASS_TRIGGER_REQUIRED_ORDER_TYPES:
                trigger_price = schedule["params"].get("trigger_price")
                if not _finite_positive(trigger_price):
                    raise ValueError
                if "trigger_price" in spec and not _same_finite_decimal(
                    trigger_price, spec["trigger_price"]
                ):
                    raise ValueError
        else:
            if spec_order_type not in (None, "limit") or not _same_finite_decimal(
                parent_limit, spec.get("limit_price")
            ):
                raise ValueError
    except (KeyError, TypeError, ValueError, ArithmeticError, FrozenAlgorithmPlanError) as error:
        raise FrozenAlgorithmPlanError("invalid frozen algorithm plan") from error
    return json.loads(_encode(plan))
