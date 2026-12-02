"""Contract tests for QA-01: parent-order semantics bound by plan version.

``check_frozen_algorithm_plan`` must bind the parent order type, limit price and
trigger price for PASS v2 while keeping legacy limit-only plans readable:
``limit`` (and ``stop_limit``) require a positive parent limit equal to the
spec; ``market`` forbids any limit; trigger types require a finite positive
trigger; legacy specs that omit ``order_type``/``trigger_price`` are read as
limit-only. The repository had no direct tests for this function before.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from bt_api_base.execution_parent_protocol import ExecutionParentProtocolError, PassParentTerms
from bt_api_base.frozen_algorithm_plan import (
    FrozenAlgorithmPlanError,
    algorithm_plan_digest,
    check_frozen_algorithm_plan,
)
from bt_api_base.market_protocol import MarketInstrumentKey

INSTRUMENT = MarketInstrumentKey("alpha", "venue-a", "paper", "future", "X", "X")


def _plan(schedule_class: str, version: int, params: dict, parent_limit, binding_extra=None):
    binding = {
        "deadline_ns": 1,
        "quantity_step": "1",
        "parent_limit": parent_limit,
        "price_step": "1",
        "retry_limit": 1,
        **(binding_extra or {}),
    }
    plan = {
        "schema_version": 1,
        "plan_version": "2",
        "build_id": "build",
        "schedule": {
            "class": schedule_class,
            "version": version,
            "binding": binding,
            "params": params,
        },
    }
    # The digest covers the bounded envelope without itself and travels in the
    # spec (``spec["plan_digest"]``), exactly as persisted plans are checked.
    return plan, algorithm_plan_digest(plan)


def _spec(plan_digest, **overrides):
    spec = {"expires_at_ns": 1, "plan_version": "2", "plan_digest": plan_digest}
    spec.update(overrides)
    return spec


def _check(plan_and_digest, **spec):
    plan, digest = plan_and_digest
    return check_frozen_algorithm_plan(plan, _spec(digest, **spec))


# --- PASS v2: every order type, positive and negative -----------------------


@pytest.mark.parametrize("order_type", ["limit", "market", "stop", "stop_limit", "conditional"])
def test_pass_v2_each_order_type_round_trips_when_consistent(order_type):
    limit = "10" if order_type in ("limit", "stop_limit") else None
    trigger = "9" if order_type in ("stop", "stop_limit", "conditional") else None
    params = {"order_type": order_type}
    if trigger is not None:
        params["trigger_price"] = trigger
    plan = _plan("PASS", 2, params, limit)
    spec = {"order_type": order_type}
    if limit is not None:
        spec["limit_price"] = limit
    if trigger is not None:
        spec["trigger_price"] = trigger
    assert _check(plan, **spec)["schedule"]["params"]["order_type"] == order_type


def test_pass_v2_unknown_order_type_is_rejected():
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(_plan("PASS", 2, {"order_type": "pegged"}, "10"), order_type="pegged")


def test_pass_v2_limit_requires_parent_limit_equal_to_spec():
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(_plan("PASS", 2, {"order_type": "limit"}, None), limit_price="10")
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(_plan("PASS", 2, {"order_type": "limit"}, "10"), limit_price="10.5")
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(_plan("PASS", 2, {"order_type": "limit"}, "10"))  # spec has no limit


def test_pass_v2_market_rejects_any_limit_price():
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(_plan("PASS", 2, {"order_type": "market"}, "5"), order_type="market")
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(
            _plan("PASS", 2, {"order_type": "market"}, None), order_type="market", limit_price="5"
        )


def test_pass_v2_trigger_types_require_finite_positive_trigger():
    for bad in (None, "0", "-1", "Infinity", "NaN", 9):
        params = {"order_type": "stop"}
        if bad is not None:
            params["trigger_price"] = bad
        with pytest.raises(FrozenAlgorithmPlanError):
            _check(
                _plan("PASS", 2, params, None),
                order_type="stop",
                trigger_price="9" if bad is None else bad,
            )


def test_pass_v2_trigger_must_match_spec_when_spec_declares_one():
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(
            _plan("PASS", 2, {"order_type": "stop", "trigger_price": "9"}, None),
            order_type="stop",
            trigger_price="9.5",
        )
    # Spec without trigger_price (legacy) still accepts a valid plan trigger.
    assert _check(
        _plan("PASS", 2, {"order_type": "stop", "trigger_price": "9"}, None), order_type="stop"
    )


def test_pass_v2_order_type_must_match_spec_order_type():
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(_plan("PASS", 2, {"order_type": "limit"}, "10"), order_type="market")


# --- legacy specs keep limit-only compatibility ----------------------------


def test_legacy_spec_without_order_type_reads_as_limit_only():
    # Old spec: no order_type, has limit_price -> limit plan accepted, others refused.
    assert _check(_plan("PASS", 2, {"order_type": "limit"}, "10"), limit_price="10")
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(
            _plan("PASS", 2, {"order_type": "stop_limit", "trigger_price": "9"}, "10"),
            limit_price="10",
        )
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(_plan("PASS", 2, {"order_type": "market"}, None), limit_price="10")


def test_pass_v1_slice_and_twap_remain_limit_only():
    assert _check(_plan("PASS", 1, {}, "10"), limit_price="10")
    assert _check(_plan("SLICE", 1, {}, "10"), limit_price="10")
    assert _check(_plan("TWAP", 1, {}, "10"), limit_price="10")
    for cls in ("SLICE", "TWAP"):
        with pytest.raises(FrozenAlgorithmPlanError):
            _check(_plan(cls, 1, {}, None), limit_price="10")
    with pytest.raises(FrozenAlgorithmPlanError):
        _check(_plan("SLICE", 1, {}, "10"), order_type="market", limit_price="10")


def test_tampered_plan_is_rejected_by_digest():
    plan, _digest = _plan("PASS", 2, {"order_type": "limit"}, "10")
    plan["schedule"]["binding"]["parent_limit"] = "11"
    with pytest.raises(FrozenAlgorithmPlanError):
        _check((plan, _digest), limit_price="10")


# --- PassParentTerms mirrors the same semantics ----------------------------


def _terms(order_type, limit_price, trigger_price):
    # PassParentTerms takes Decimal prices (not lexemes) and validates them
    # with the same finite-positive rule as the frozen plan.
    limit_price = None if limit_price is None else Decimal(limit_price)
    trigger_price = None if trigger_price is None else Decimal(trigger_price)
    return PassParentTerms(
        "acct",
        "strat",
        "parent",
        INSTRUMENT,
        "buy",
        "open",
        "contracts",
        Decimal("1"),
        order_type,
        limit_price,
        trigger_price,
    )


@pytest.mark.parametrize("order_type", ["limit", "market", "stop", "stop_limit", "conditional"])
def test_parent_terms_accept_consistent_combinations(order_type):
    limit = "10" if order_type in ("limit", "stop_limit") else None
    trigger = "9" if order_type in ("stop", "stop_limit", "conditional") else None
    assert _terms(order_type, limit, trigger).order_type == order_type


def test_parent_terms_reject_inconsistent_combinations():
    with pytest.raises(ExecutionParentProtocolError):
        _terms("market", "10", None)  # market with limit
    with pytest.raises(ExecutionParentProtocolError):
        _terms("limit", None, None)  # limit without limit price
    with pytest.raises(ExecutionParentProtocolError):
        _terms("limit", "10", "7")  # unrelated trigger on a limit order
    with pytest.raises(ExecutionParentProtocolError):
        _terms("stop", None, "Infinity")
    with pytest.raises(ExecutionParentProtocolError):
        _terms("stop", None, None)
    with pytest.raises(ExecutionParentProtocolError):
        _terms("pegged", None, None)
