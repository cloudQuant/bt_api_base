"""Unit tests for GatewayReadinessProof v1, attestation, and PASS v2 plan/terms."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal

import pytest

from bt_api_base.execution_parent_protocol import (
    ExecutionParentProtocolError,
    LimitParentTerms,
    PassParentTerms,
)
from bt_api_base.frozen_algorithm_plan import (
    FrozenAlgorithmPlanError,
    algorithm_plan_digest,
    check_frozen_algorithm_plan,
)
from bt_api_base.gateway_readiness_protocol import (
    GatewayReadinessAttestation,
    GatewayReadinessProof,
    GatewayReadinessProofError,
    compute_readiness_attestation_mac,
    parse_gateway_readiness_proof,
    validate_gateway_readiness_proof,
)
from bt_api_base.market_protocol import MarketInstrumentKey

NOW_NS = 1_700_000_000_000_000_000
SHARED_KEY = b"k" * 32


def _make_proof(**overrides) -> GatewayReadinessProof:
    fields = {
        "schema_version": 1,
        "proof_generation": 1,
        "issued_at_ns": NOW_NS - 1_000_000,
        "expires_at_ns": NOW_NS + 60_000_000_000,
        "gateway_service_id": "gw-svc-01",
        "gateway_instance_id": "gw-inst-01",
        "gateway_scope_ref": "scope-ctp-simnow",
        "account_scope": "acct-simnow-01",
        "strategy_scope": "strat-alpha-01",
        "route": "CTP___FUTURE",
        "strategy_principal_has_submit": False,
        "strategy_principal_has_reserve": False,
        "delegated_cancel_enabled": True,
        "risk_required": True,
        "risk_service_ref": "risk-svc-01",
        "risk_protocol_version": "2.0",
        "risk_state": "READY",
        "execution_required": True,
        "execution_service_ref": "exec-svc-01",
        "execution_protocol_version": "2.0",
        "execution_state": "READY",
        "execution_direct_path_disabled": True,
        "monitor_required": True,
        "monitor_service_ref": "mon-svc-01",
        "monitor_protocol_version": "1.0",
        "last_acked_heartbeat_age_ms": 250,
        "monitor_stop_new_active": False,
        "runtime_supervision_expected": True,
        "runtime_service_ref": "rt-svc-01",
        "registered_run_id": "run-20261123-001",
    }
    fields.update(overrides)
    return GatewayReadinessProof(**fields)


def test_readiness_proof_roundtrip_digest_and_redacted_repr():
    proof = _make_proof()
    wire = proof.to_mapping()
    assert len(wire) == 30
    reloaded = GatewayReadinessProof.from_mapping(json.loads(json.dumps(wire)))
    assert reloaded == proof
    assert reloaded.digest == proof.digest
    assert len(proof.digest) == 64
    assert replace(proof, proof_generation=2).digest != proof.digest
    assert "acct-simnow-01" not in repr(proof)
    assert "strat-alpha-01" not in repr(proof)
    assert validate_gateway_readiness_proof(
        proof,
        expected_account_scope="acct-simnow-01",
        expected_strategy_scope="strat-alpha-01",
        expected_route="CTP___FUTURE",
        expected_run_id="run-20261123-001",
        now_ns=NOW_NS,
    ) == proof


def test_readiness_proof_parse_accepts_duck_typed_object():
    proof = _make_proof()

    class _Mirror:
        def __init__(self, mapping):
            for key, value in mapping.items():
                setattr(self, key, value)

    parsed = parse_gateway_readiness_proof(_Mirror(proof.to_mapping()))
    assert parsed == proof


@pytest.mark.parametrize(
    "overrides,expected_code",
    [
        ({"schema_version": 2}, "GATEWAY_READINESS_VERSION_INCOMPATIBLE"),
        ({"risk_state": "INCOMPATIBLE"}, "GATEWAY_READINESS_VERSION_INCOMPATIBLE"),
        ({"execution_state": "INCOMPATIBLE"}, "GATEWAY_READINESS_VERSION_INCOMPATIBLE"),
        ({"risk_state": "AUTH_FAILED"}, "GATEWAY_READINESS_AUTH_FAILED"),
        ({"execution_state": "AUTH_FAILED"}, "GATEWAY_READINESS_AUTH_FAILED"),
        ({"risk_state": "UNREACHABLE"}, "GATEWAY_READINESS_UNREACHABLE"),
        ({"execution_state": "UNREACHABLE"}, "GATEWAY_READINESS_UNREACHABLE"),
        ({"expires_at_ns": NOW_NS}, "GATEWAY_READINESS_UNREACHABLE"),
        ({"strategy_principal_has_submit": True}, "GATEWAY_PRINCIPAL_BYPASS_UNSAFE"),
        ({"strategy_principal_has_reserve": True}, "GATEWAY_PRINCIPAL_BYPASS_UNSAFE"),
        ({"risk_required": False}, "GATEWAY_RISK_REQUIRED"),
        ({"execution_required": False}, "GATEWAY_EXECUTION_REQUIRED"),
        ({"execution_direct_path_disabled": False}, "GATEWAY_DIRECT_PATH_BYPASS_FORBIDDEN"),
        ({"route": "OKX___SWAP"}, "GATEWAY_VENUE_UNSUPPORTED"),
        ({"delegated_cancel_enabled": False}, "GATEWAY_READINESS_COMPONENT_NOT_READY"),
        ({"monitor_required": False}, "GATEWAY_READINESS_COMPONENT_NOT_READY"),
        ({"runtime_supervision_expected": False}, "GATEWAY_READINESS_COMPONENT_NOT_READY"),
        ({"risk_state": "DEGRADED"}, "GATEWAY_READINESS_COMPONENT_NOT_READY"),
        ({"execution_state": "UNAVAILABLE"}, "GATEWAY_READINESS_COMPONENT_NOT_READY"),
        ({"registered_run_id": "run-wrong"}, "GATEWAY_READINESS_COMPONENT_NOT_READY"),
    ],
)
def test_readiness_proof_finite_error_classification(overrides, expected_code):
    proof = _make_proof(**overrides)
    with pytest.raises(GatewayReadinessProofError) as exc_info:
        validate_gateway_readiness_proof(
            proof,
            expected_account_scope="acct-simnow-01",
            expected_strategy_scope="strat-alpha-01",
            expected_route="CTP___FUTURE",
            expected_run_id="run-20261123-001",
            now_ns=NOW_NS,
        )
    assert exc_info.value.code == expected_code
    assert "acct-simnow-01" not in str(exc_info.value)


def test_readiness_proof_allows_cancel_during_risk_or_exec_outage():
    proof = _make_proof(risk_state="UNREACHABLE", execution_state="UNREACHABLE")
    validated = validate_gateway_readiness_proof(
        proof,
        now_ns=NOW_NS,
        require_ready_for_write=False,
        allow_cancel_during_outage=True,
    )
    assert validated == proof


def test_readiness_proof_scope_mismatch_and_strict_mapping_keys():
    proof = _make_proof()
    with pytest.raises(GatewayReadinessProofError) as exc_info:
        validate_gateway_readiness_proof(
            proof,
            expected_account_scope="acct-other",
            now_ns=NOW_NS,
        )
    assert exc_info.value.code == "RUN_BINDING_MISMATCH"

    wire = proof.to_mapping()
    wire["unexpected"] = 1
    with pytest.raises(GatewayReadinessProofError) as extra_exc:
        GatewayReadinessProof.from_mapping(wire)
    assert extra_exc.value.code == "GATEWAY_READINESS_COMPONENT_NOT_READY"


def test_readiness_attestation_sign_verify_and_tamper_detection():
    proof = _make_proof()
    mac = compute_readiness_attestation_mac(
        proof.digest,
        issuer_key_id="gw-key-v1",
        shared_key=SHARED_KEY,
    )
    att = GatewayReadinessAttestation(
        proof=proof,
        issuer_key_id="gw-key-v1",
        proof_digest=proof.digest,
        attestation_mac=mac,
    )
    reloaded = GatewayReadinessAttestation.from_mapping(json.loads(json.dumps(att.to_mapping())))
    assert reloaded == att
    assert reloaded.verify_mac(SHARED_KEY) is True
    assert reloaded.verify_mac(b"x" * 32) is False
    assert "acct-simnow-01" not in repr(att)

    tampered = att.to_mapping()
    tampered["proof"]["proof_generation"] = 99
    with pytest.raises(GatewayReadinessProofError) as exc_info:
        GatewayReadinessAttestation.from_mapping(tampered)
    assert exc_info.value.code == "GATEWAY_READINESS_AUTH_FAILED"


def _make_pass_v2_plan(order_type: str, *, parent_limit, trigger_price=None):
    params = {"order_type": order_type}
    if trigger_price is not None:
        params["trigger_price"] = trigger_price
    plan = {
        "schema_version": 1,
        "plan_version": "plan-v2",
        "build_id": "build-iter62",
        "schedule": {
            "class": "PASS",
            "version": 2,
            "binding": {
                "deadline_ns": 500,
                "quantity_step": "1",
                "parent_limit": parent_limit,
                "price_step": "0.5",
                "retry_limit": 0,
            },
            "params": params,
        },
    }
    digest = algorithm_plan_digest(plan)
    spec = {
        "expires_at_ns": 500,
        "plan_version": "plan-v2",
        "plan_digest": digest,
        "order_type": order_type,
        "limit_price": parent_limit,
    }
    if trigger_price is not None:
        spec["trigger_price"] = trigger_price
    return plan, spec


@pytest.mark.parametrize(
    "order_type,parent_limit,trigger_price",
    [
        ("limit", "3500", None),
        ("market", None, None),
        ("stop", None, "3510"),
        ("stop_limit", "3520", "3510"),
        ("conditional", None, "3490"),
    ],
)
def test_frozen_algorithm_plan_pass_v2_supports_all_passthrough_order_types(
    order_type, parent_limit, trigger_price
):
    plan, spec = _make_pass_v2_plan(
        order_type, parent_limit=parent_limit, trigger_price=trigger_price
    )
    checked = check_frozen_algorithm_plan(plan, spec)
    assert checked["schedule"]["class"] == "PASS"
    assert checked["schedule"]["version"] == 2


def test_frozen_algorithm_plan_rejects_non_limit_slice_and_bad_pass_v2():
    slice_plan = {
        "schema_version": 1,
        "plan_version": "plan-v1",
        "build_id": "build-iter62",
        "schedule": {
            "class": "SLICE",
            "version": 1,
            "binding": {
                "deadline_ns": 500,
                "quantity_step": "1",
                "parent_limit": "3500",
                "price_step": "0.5",
                "retry_limit": 1,
            },
            "params": {"maximum": "2"},
        },
    }
    digest = algorithm_plan_digest(slice_plan)
    spec_market = {
        "expires_at_ns": 500,
        "plan_version": "plan-v1",
        "plan_digest": digest,
        "order_type": "market",
        "limit_price": "3500",
    }
    with pytest.raises(FrozenAlgorithmPlanError):
        check_frozen_algorithm_plan(slice_plan, spec_market)

    # PASS v2 limit order without limit_price must fail closed
    bad_plan, bad_spec = _make_pass_v2_plan("limit", parent_limit=None)
    with pytest.raises(FrozenAlgorithmPlanError):
        check_frozen_algorithm_plan(bad_plan, bad_spec)

    # PASS v2 stop order without trigger_price must fail closed
    bad_stop, bad_stop_spec = _make_pass_v2_plan("stop", parent_limit=None, trigger_price=None)
    with pytest.raises(FrozenAlgorithmPlanError):
        check_frozen_algorithm_plan(bad_stop, bad_stop_spec)


def test_pass_parent_terms_roundtrip_and_negative_validation():
    instrument = MarketInstrumentKey("ctp", "SHFE", "simnow", "future", "rb2701", "rb2701")
    market_terms = PassParentTerms(
        account_scope="acct-1",
        strategy_scope="strat-1",
        parent_ref="parent-mkt-1",
        instrument=instrument,
        side="buy",
        offset="open",
        quantity_unit="contracts",
        quantity=Decimal("2"),
        order_type="market",
    )
    assert PassParentTerms.from_mapping(market_terms.to_mapping()) == market_terms

    stop_limit_terms = PassParentTerms(
        account_scope="acct-1",
        strategy_scope="strat-1",
        parent_ref="parent-sl-1",
        instrument=instrument,
        side="sell",
        offset="close",
        quantity_unit="contracts",
        quantity=Decimal("1"),
        order_type="stop_limit",
        limit_price=Decimal("3520"),
        trigger_price=Decimal("3510"),
    )
    assert PassParentTerms.from_mapping(stop_limit_terms.to_mapping()) == stop_limit_terms

    # Market order with limit_price rejected
    with pytest.raises(ExecutionParentProtocolError):
        PassParentTerms(
            account_scope="acct-1",
            strategy_scope="strat-1",
            parent_ref="parent-bad",
            instrument=instrument,
            side="buy",
            offset="open",
            quantity_unit="contracts",
            quantity=Decimal("1"),
            order_type="market",
            limit_price=Decimal("3500"),
        )

    # Existing LimitParentTerms remains strictly limit-only
    limit_terms = LimitParentTerms(
        account_scope="acct-1",
        strategy_scope="strat-1",
        parent_ref="parent-lmt-1",
        instrument=instrument,
        side="buy",
        offset="open",
        quantity_unit="contracts",
        quantity=Decimal("1"),
        limit_price=Decimal("3500"),
        order_type="limit",
    )
    assert LimitParentTerms.from_mapping(limit_terms.to_mapping()) == limit_terms
