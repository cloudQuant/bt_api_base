"""Versioned neutral contract for Gateway five-component readiness proof (v1).

Implements the frozen Iteration 62 Split contract (D62S-01 through D62S-05):
- Immutable ``GatewayReadinessProof`` DTO with the 30 canonical fields covering
  Gateway identity, strategy principal non-bypassability (D62S-03), Risk and
  Execution mandatory readiness (D62S-04, D62S-05), Monitor heartbeat/stop-new
  readiness (D62S-02), and Runtime supervision binding (D62S-02).
- Finite error classification without echoing untrusted claim values.
- Optional ``GatewayReadinessAttestation`` carrying an HMAC-SHA256 integrity tag
  over the canonical proof digest.

These data shapes are wire claims and integrity helpers only: they neither
authenticate a ZMQ CURVE session, prove live provider connectivity, nor grant
order write authority. Server-side principal enforcement in Gateway and Risk
remains the authoritative non-bypassable boundary.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

GATEWAY_READINESS_PROOF_SCHEMA = "bt_api.gateway_readiness_proof.v1"
GATEWAY_READINESS_PROOF_SCHEMA_VERSION = 1
GATEWAY_READINESS_PROOF_DIGEST_DOMAIN = b"bt_api.gateway_readiness_proof.v1\x00"
GATEWAY_READINESS_ATTESTATION_SCHEMA = "bt_api.gateway_readiness_attestation.v1"

GATEWAY_COMPONENT_STATES = frozenset(
    {
        "READY",
        "DEGRADED",
        "UNAVAILABLE",
        "UNREACHABLE",
        "AUTH_FAILED",
        "INCOMPATIBLE",
    }
)
SUPPORTED_GATEWAY_ROUTE_PREFIXES: tuple[str, ...] = ("CTP___",)

GATEWAY_READINESS_ERROR_CODES = frozenset(
    {
        "GATEWAY_READINESS_UNREACHABLE",
        "GATEWAY_READINESS_AUTH_FAILED",
        "GATEWAY_READINESS_VERSION_INCOMPATIBLE",
        "GATEWAY_READINESS_COMPONENT_NOT_READY",
        "GATEWAY_PRINCIPAL_BYPASS_UNSAFE",
        "GATEWAY_RISK_REQUIRED",
        "GATEWAY_EXECUTION_REQUIRED",
        "GATEWAY_DIRECT_PATH_BYPASS_FORBIDDEN",
        "GATEWAY_VENUE_UNSUPPORTED",
        "RUN_BINDING_MISMATCH",
    }
)

_MAX_REF_BYTES = 256
_MAX_INT = 2**63 - 1
_HEX_CHARS = frozenset("0123456789abcdef")


class GatewayReadinessProofError(ValueError):
    """Finite validation error that never echoes untrusted values."""

    def __init__(self, code: str, *, detail: str | None = None) -> None:
        if type(code) is not str or not code or not code.isascii():
            code = "GATEWAY_READINESS_COMPONENT_NOT_READY"
        self.code = code
        self.detail = detail if (type(detail) is str and detail.isascii()) else None
        super().__init__(code)


def _is_ref(value: object) -> bool:
    if type(value) is not str or not value or value != value.strip() or not value.isprintable():
        return False
    try:
        return len(value.encode("utf-8", errors="strict")) <= _MAX_REF_BYTES
    except UnicodeError:
        return False


def _is_hex_256(value: object) -> bool:
    return type(value) is str and len(value) == 64 and all(ch in _HEX_CHARS for ch in value)


def _is_pos_int(value: object) -> bool:
    return type(value) is int and 1 <= value <= _MAX_INT


def _is_nonneg_int(value: object) -> bool:
    return type(value) is int and 0 <= value <= _MAX_INT


def _exact_mapping_keys(value: object, expected: frozenset[str]) -> bool:
    if not isinstance(value, Mapping):
        return False
    keys = list(value)
    return (
        all(type(key) is str for key in keys)
        and len(keys) == len(expected)
        and set(keys) == expected
    )


@dataclass(frozen=True)
class GatewayReadinessProof:
    """Immutable five-component Gateway readiness snapshot (schema v1)."""

    schema_version: int
    proof_generation: int
    issued_at_ns: int
    expires_at_ns: int
    gateway_service_id: str
    gateway_instance_id: str
    gateway_scope_ref: str
    account_scope: str
    strategy_scope: str
    route: str
    strategy_principal_has_submit: bool
    strategy_principal_has_reserve: bool
    delegated_cancel_enabled: bool
    risk_required: bool
    risk_service_ref: str
    risk_protocol_version: str
    risk_state: str
    execution_required: bool
    execution_service_ref: str
    execution_protocol_version: str
    execution_state: str
    execution_direct_path_disabled: bool
    monitor_required: bool
    monitor_service_ref: str
    monitor_protocol_version: str
    last_acked_heartbeat_age_ms: int | None
    monitor_stop_new_active: bool
    runtime_supervision_expected: bool
    runtime_service_ref: str
    registered_run_id: str | None

    _FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            "schema_version",
            "proof_generation",
            "issued_at_ns",
            "expires_at_ns",
            "gateway_service_id",
            "gateway_instance_id",
            "gateway_scope_ref",
            "account_scope",
            "strategy_scope",
            "route",
            "strategy_principal_has_submit",
            "strategy_principal_has_reserve",
            "delegated_cancel_enabled",
            "risk_required",
            "risk_service_ref",
            "risk_protocol_version",
            "risk_state",
            "execution_required",
            "execution_service_ref",
            "execution_protocol_version",
            "execution_state",
            "execution_direct_path_disabled",
            "monitor_required",
            "monitor_service_ref",
            "monitor_protocol_version",
            "last_acked_heartbeat_age_ms",
            "monitor_stop_new_active",
            "runtime_supervision_expected",
            "runtime_service_ref",
            "registered_run_id",
        }
    )

    def __repr__(self) -> str:
        return (
            f"GatewayReadinessProof(schema_version={self.schema_version!r}, "
            f"proof_generation={self.proof_generation!r}, "
            f"risk_state={self.risk_state!r}, "
            f"execution_state={self.execution_state!r})"
        )

    def to_mapping(self) -> dict[str, Any]:
        """Return a fresh plain dictionary containing the 30 canonical fields."""
        return {
            "schema_version": self.schema_version,
            "proof_generation": self.proof_generation,
            "issued_at_ns": self.issued_at_ns,
            "expires_at_ns": self.expires_at_ns,
            "gateway_service_id": self.gateway_service_id,
            "gateway_instance_id": self.gateway_instance_id,
            "gateway_scope_ref": self.gateway_scope_ref,
            "account_scope": self.account_scope,
            "strategy_scope": self.strategy_scope,
            "route": self.route,
            "strategy_principal_has_submit": self.strategy_principal_has_submit,
            "strategy_principal_has_reserve": self.strategy_principal_has_reserve,
            "delegated_cancel_enabled": self.delegated_cancel_enabled,
            "risk_required": self.risk_required,
            "risk_service_ref": self.risk_service_ref,
            "risk_protocol_version": self.risk_protocol_version,
            "risk_state": self.risk_state,
            "execution_required": self.execution_required,
            "execution_service_ref": self.execution_service_ref,
            "execution_protocol_version": self.execution_protocol_version,
            "execution_state": self.execution_state,
            "execution_direct_path_disabled": self.execution_direct_path_disabled,
            "monitor_required": self.monitor_required,
            "monitor_service_ref": self.monitor_service_ref,
            "monitor_protocol_version": self.monitor_protocol_version,
            "last_acked_heartbeat_age_ms": self.last_acked_heartbeat_age_ms,
            "monitor_stop_new_active": self.monitor_stop_new_active,
            "runtime_supervision_expected": self.runtime_supervision_expected,
            "runtime_service_ref": self.runtime_service_ref,
            "registered_run_id": self.registered_run_id,
        }

    @property
    def digest(self) -> str:
        """Domain-separated SHA-256 hex digest of the canonical proof mapping."""
        encoded = json.dumps(
            self.to_mapping(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")
        return hashlib.sha256(GATEWAY_READINESS_PROOF_DIGEST_DOMAIN + encoded).hexdigest()

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> GatewayReadinessProof:
        """Decode a strict 30-field mapping (or clone an existing proof)."""
        if isinstance(raw, cls):
            return raw
        if not _exact_mapping_keys(raw, cls._FIELDS):
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_COMPONENT_NOT_READY",
                detail="proof_mapping_invalid",
            )
        return cls(
            schema_version=raw["schema_version"],
            proof_generation=raw["proof_generation"],
            issued_at_ns=raw["issued_at_ns"],
            expires_at_ns=raw["expires_at_ns"],
            gateway_service_id=raw["gateway_service_id"],
            gateway_instance_id=raw["gateway_instance_id"],
            gateway_scope_ref=raw["gateway_scope_ref"],
            account_scope=raw["account_scope"],
            strategy_scope=raw["strategy_scope"],
            route=raw["route"],
            strategy_principal_has_submit=raw["strategy_principal_has_submit"],
            strategy_principal_has_reserve=raw["strategy_principal_has_reserve"],
            delegated_cancel_enabled=raw["delegated_cancel_enabled"],
            risk_required=raw["risk_required"],
            risk_service_ref=raw["risk_service_ref"],
            risk_protocol_version=raw["risk_protocol_version"],
            risk_state=raw["risk_state"],
            execution_required=raw["execution_required"],
            execution_service_ref=raw["execution_service_ref"],
            execution_protocol_version=raw["execution_protocol_version"],
            execution_state=raw["execution_state"],
            execution_direct_path_disabled=raw["execution_direct_path_disabled"],
            monitor_required=raw["monitor_required"],
            monitor_service_ref=raw["monitor_service_ref"],
            monitor_protocol_version=raw["monitor_protocol_version"],
            last_acked_heartbeat_age_ms=raw["last_acked_heartbeat_age_ms"],
            monitor_stop_new_active=raw["monitor_stop_new_active"],
            runtime_supervision_expected=raw["runtime_supervision_expected"],
            runtime_service_ref=raw["runtime_service_ref"],
            registered_run_id=raw["registered_run_id"],
        )


def parse_gateway_readiness_proof(raw: Any) -> GatewayReadinessProof:
    """Convert a proof DTO (same class or duck-typed mapping/object) into GatewayReadinessProof."""
    if isinstance(raw, GatewayReadinessProof):
        return raw
    if isinstance(raw, Mapping):
        return GatewayReadinessProof.from_mapping(raw)
    to_mapping = getattr(raw, "to_mapping", None)
    if callable(to_mapping):
        mapped = to_mapping()
        if isinstance(mapped, Mapping):
            return GatewayReadinessProof.from_mapping(mapped)
    if all(hasattr(raw, name) for name in GatewayReadinessProof._FIELDS):
        return GatewayReadinessProof.from_mapping(
            {name: getattr(raw, name) for name in GatewayReadinessProof._FIELDS}
        )
    raise GatewayReadinessProofError(
        "GATEWAY_READINESS_COMPONENT_NOT_READY",
        detail="proof_not_mapping",
    )


def validate_gateway_readiness_proof(
    proof: Any,
    *,
    expected_account_scope: str | None = None,
    expected_strategy_scope: str | None = None,
    expected_route: str | None = None,
    expected_run_id: str | None = None,
    now_ns: int | None = None,
    require_ready_for_write: bool = True,
    allow_cancel_during_outage: bool = False,
) -> GatewayReadinessProof:
    """Validate a GatewayReadinessProof v1 with finite error classification.

    Preserves exact semantic parity with Backtrader's composition root:
    - Version mismatch -> ``GATEWAY_READINESS_VERSION_INCOMPATIBLE``
    - Expired or unreachable dependency -> ``GATEWAY_READINESS_UNREACHABLE``
    - Authentication failure -> ``GATEWAY_READINESS_AUTH_FAILED``
    - Strategy principal holding SUBMIT or RESERVE -> ``GATEWAY_PRINCIPAL_BYPASS_UNSAFE``
    - Missing required Risk / Execution / DIRECT_PATH bypass -> dedicated code
    - Scope mismatch -> ``RUN_BINDING_MISMATCH``
    - Non-CTP route -> ``GATEWAY_VENUE_UNSUPPORTED``
    - Unready component / missing monitor or runtime expectation -> ``GATEWAY_READINESS_COMPONENT_NOT_READY``
    """
    parsed = parse_gateway_readiness_proof(proof)

    if (
        type(parsed.schema_version) is not int
        or parsed.schema_version != GATEWAY_READINESS_PROOF_SCHEMA_VERSION
    ):
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_VERSION_INCOMPATIBLE",
            detail="proof_schema_version",
        )

    if (
        not _is_pos_int(parsed.proof_generation)
        or not _is_pos_int(parsed.issued_at_ns)
        or not _is_pos_int(parsed.expires_at_ns)
        or parsed.expires_at_ns <= parsed.issued_at_ns
    ):
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="proof_timestamps_invalid",
        )

    current_ns = time.time_ns() if now_ns is None else now_ns
    if type(current_ns) is not int or current_ns < 0:
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="now_ns_invalid",
        )
    if current_ns >= parsed.expires_at_ns:
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_UNREACHABLE",
            detail="proof_expired",
        )

    text_fields = (
        ("gateway_service_id", parsed.gateway_service_id),
        ("gateway_instance_id", parsed.gateway_instance_id),
        ("gateway_scope_ref", parsed.gateway_scope_ref),
        ("account_scope", parsed.account_scope),
        ("strategy_scope", parsed.strategy_scope),
        ("route", parsed.route),
        ("risk_service_ref", parsed.risk_service_ref),
        ("risk_protocol_version", parsed.risk_protocol_version),
        ("execution_service_ref", parsed.execution_service_ref),
        ("execution_protocol_version", parsed.execution_protocol_version),
        ("monitor_service_ref", parsed.monitor_service_ref),
        ("monitor_protocol_version", parsed.monitor_protocol_version),
        ("runtime_service_ref", parsed.runtime_service_ref),
    )
    for field_name, field_value in text_fields:
        if not _is_ref(field_value):
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_COMPONENT_NOT_READY",
                detail=f"invalid_{field_name}",
            )

    if not any(parsed.route.startswith(prefix) for prefix in SUPPORTED_GATEWAY_ROUTE_PREFIXES):
        raise GatewayReadinessProofError(
            "GATEWAY_VENUE_UNSUPPORTED",
            detail="unsupported_route",
        )

    # Check explicit component states before generic readiness so auth/version/unreachable
    # failures are never collapsed into COMPONENT_NOT_READY.
    for comp_name, comp_state in (
        ("risk", parsed.risk_state),
        ("execution", parsed.execution_state),
    ):
        if type(comp_state) is not str or comp_state not in GATEWAY_COMPONENT_STATES:
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_COMPONENT_NOT_READY",
                detail=f"{comp_name}_state_invalid",
            )
        if comp_state == "INCOMPATIBLE":
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_VERSION_INCOMPATIBLE",
                detail=f"{comp_name}_incompatible",
            )
        if comp_state == "AUTH_FAILED":
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_AUTH_FAILED",
                detail=f"{comp_name}_auth_failed",
            )
        if comp_state == "UNREACHABLE" and not allow_cancel_during_outage:
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_UNREACHABLE",
                detail=f"{comp_name}_unreachable",
            )

    # D62S-03: server-side non-bypassable strategy principal invariant.
    if (
        parsed.strategy_principal_has_submit is not False
        or parsed.strategy_principal_has_reserve is not False
    ):
        raise GatewayReadinessProofError("GATEWAY_PRINCIPAL_BYPASS_UNSAFE")

    if parsed.delegated_cancel_enabled is not True:
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="delegated_cancel_disabled",
        )

    # D62S-02 / D62S-04 / D62S-05 invariants.
    if parsed.risk_required is not True:
        raise GatewayReadinessProofError("GATEWAY_RISK_REQUIRED")
    if parsed.execution_required is not True:
        raise GatewayReadinessProofError("GATEWAY_EXECUTION_REQUIRED")
    if parsed.execution_direct_path_disabled is not True:
        raise GatewayReadinessProofError("GATEWAY_DIRECT_PATH_BYPASS_FORBIDDEN")
    if parsed.monitor_required is not True:
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="monitor_required_false",
        )
    if parsed.runtime_supervision_expected is not True:
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="runtime_supervision_false",
        )
    if type(parsed.monitor_stop_new_active) is not bool:
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="monitor_stop_new_invalid",
        )
    if parsed.last_acked_heartbeat_age_ms is not None and not _is_nonneg_int(
        parsed.last_acked_heartbeat_age_ms
    ):
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="heartbeat_age_invalid",
        )
    if parsed.registered_run_id is not None and not _is_ref(parsed.registered_run_id):
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="registered_run_id_invalid",
        )

    if (
        (expected_account_scope is not None and parsed.account_scope != expected_account_scope)
        or (
            expected_strategy_scope is not None
            and parsed.strategy_scope != expected_strategy_scope
        )
        or (expected_route is not None and parsed.route != expected_route)
    ):
        raise GatewayReadinessProofError(
            "RUN_BINDING_MISMATCH",
            detail="proof_scope_mismatch",
        )

    if expected_run_id is not None and (
        not _is_ref(parsed.registered_run_id) or parsed.registered_run_id != expected_run_id
    ):
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_COMPONENT_NOT_READY",
            detail="runtime_run_id_mismatch",
        )

    if require_ready_for_write:
        if parsed.risk_state != "READY":
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_COMPONENT_NOT_READY",
                detail=f"risk_{parsed.risk_state}",
            )
        if parsed.execution_state != "READY":
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_COMPONENT_NOT_READY",
                detail=f"execution_{parsed.execution_state}",
            )

    return parsed


def compute_readiness_attestation_mac(
    proof_digest: str,
    *,
    issuer_key_id: str,
    shared_key: bytes,
) -> str:
    """Compute a domain-separated HMAC-SHA256 tag over a proof digest."""
    if (
        not _is_hex_256(proof_digest)
        or not _is_ref(issuer_key_id)
        or type(shared_key) is not bytes
        or len(shared_key) < 16
    ):
        raise GatewayReadinessProofError(
            "GATEWAY_READINESS_AUTH_FAILED",
            detail="attestation_key_invalid",
        )
    msg = (
        GATEWAY_READINESS_PROOF_DIGEST_DOMAIN
        + issuer_key_id.encode("utf-8")
        + b"\x00"
        + proof_digest.encode("ascii")
    )
    return hmac.new(shared_key, msg, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class GatewayReadinessAttestation:
    """Signed wire envelope wrapping a ``GatewayReadinessProof`` (v1).

    The MAC binds ``issuer_key_id`` and ``proof.digest``. Verification proves
    wire integrity under the caller's configured shared key; it does not replace
    CURVE session auth or Gateway server-side principal checks.
    """

    proof: GatewayReadinessProof
    issuer_key_id: str
    proof_digest: str
    attestation_mac: str
    schema_version: int = GATEWAY_READINESS_PROOF_SCHEMA_VERSION

    _FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            "schema",
            "schema_version",
            "issuer_key_id",
            "proof",
            "proof_digest",
            "attestation_mac",
        }
    )

    def __post_init__(self) -> None:
        if (
            type(self.schema_version) is not int
            or self.schema_version != GATEWAY_READINESS_PROOF_SCHEMA_VERSION
            or type(self.proof) is not GatewayReadinessProof
            or not _is_ref(self.issuer_key_id)
            or not _is_hex_256(self.proof_digest)
            or not _is_hex_256(self.attestation_mac)
            or self.proof_digest != self.proof.digest
        ):
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_AUTH_FAILED",
                detail="attestation_shape_invalid",
            )

    def __repr__(self) -> str:
        return (
            f"GatewayReadinessAttestation(schema_version={self.schema_version!r}, "
            f"issuer_key_id={self.issuer_key_id!r})"
        )

    def verify_mac(self, shared_key: bytes) -> bool:
        """Return True iff the attestation MAC matches ``shared_key``."""
        try:
            expected = compute_readiness_attestation_mac(
                self.proof.digest,
                issuer_key_id=self.issuer_key_id,
                shared_key=shared_key,
            )
        except GatewayReadinessProofError:
            return False
        return hmac.compare_digest(expected, self.attestation_mac)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "schema": GATEWAY_READINESS_ATTESTATION_SCHEMA,
            "schema_version": self.schema_version,
            "issuer_key_id": self.issuer_key_id,
            "proof": self.proof.to_mapping(),
            "proof_digest": self.proof_digest,
            "attestation_mac": self.attestation_mac,
        }

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> GatewayReadinessAttestation:
        if (
            not _exact_mapping_keys(raw, cls._FIELDS)
            or raw.get("schema") != GATEWAY_READINESS_ATTESTATION_SCHEMA
        ):
            raise GatewayReadinessProofError(
                "GATEWAY_READINESS_AUTH_FAILED",
                detail="attestation_mapping_invalid",
            )
        proof = GatewayReadinessProof.from_mapping(raw["proof"])
        return cls(
            proof=proof,
            issuer_key_id=raw["issuer_key_id"],
            proof_digest=raw["proof_digest"],
            attestation_mac=raw["attestation_mac"],
            schema_version=raw["schema_version"],
        )


__all__ = [
    "GATEWAY_COMPONENT_STATES",
    "GATEWAY_READINESS_ATTESTATION_SCHEMA",
    "GATEWAY_READINESS_ERROR_CODES",
    "GATEWAY_READINESS_PROOF_DIGEST_DOMAIN",
    "GATEWAY_READINESS_PROOF_SCHEMA",
    "GATEWAY_READINESS_PROOF_SCHEMA_VERSION",
    "SUPPORTED_GATEWAY_ROUTE_PREFIXES",
    "GatewayReadinessAttestation",
    "GatewayReadinessProof",
    "GatewayReadinessProofError",
    "compute_readiness_attestation_mac",
    "parse_gateway_readiness_proof",
    "validate_gateway_readiness_proof",
]
