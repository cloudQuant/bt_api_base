"""Import-order and lazy-digest contract for service_protocol / wire_codec_v1 (ST-03 / AC-11).

``service_protocol._contract_digest`` imports ``wire_codec_v1`` lazily and
caches the result in ``_CONTRACT_DIGEST_CACHE``. These tests freeze:

* both import orders (service first, wire first) in fresh interpreters;
* reading ``WIRE_CONTRACT_DIGEST`` before/after calling any encoder gives the
  same single cached value;
* the wire registry digest and the service contract digest are stable within a
  process and equal across processes;
* the standard-library-only import test in ``tests/test_service_protocol.py``
  keeps passing (``service_protocol`` must not import msgpack at import time).
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

import bt_api_base.service_protocol as service_protocol
import bt_api_base.wire_codec_v1 as codec

_ORDER_SCRIPT = r"""
import json, sys
order = sys.argv[1]
if order == "service-first":
    import bt_api_base.service_protocol as s
    import bt_api_base.wire_codec_v1 as w
else:
    import bt_api_base.wire_codec_v1 as w
    import bt_api_base.service_protocol as s
first = sys.argv[2] == "digest-first"
if first:
    d = s.WIRE_CONTRACT_DIGEST
    w.schema_digest()
else:
    w.schema_digest()
    d = s.WIRE_CONTRACT_DIGEST
print(json.dumps({
    "service": d,
    "wire": w.schema_digest(),
    "cache_len": len(s._CONTRACT_DIGEST_CACHE),
    "msgpack_loaded": "msgpack" in sys.modules,
    "declaration": w.typed_contract_declaration(),
}))
"""


def _run(order: str, first: str) -> dict:
    proc = subprocess.run(
        [sys.executable, "-c", _ORDER_SCRIPT, order, first],
        capture_output=True,
        text=True,
        check=True,
        cwd="/",
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("order", ["service-first", "wire-first"])
@pytest.mark.parametrize("first", ["digest-first", "function-first"])
def test_import_order_and_lazy_digest_are_consistent(order: str, first: str) -> None:
    result = _run(order, first)
    # The service contract digest (envelope/roles/kinds + typed major) and the
    # wire registry digest are *different* digests by design; the typed
    # declaration is what binds them at connect time.
    assert result["service"] != result["wire"]
    assert len(result["service"]) == 64 and len(result["wire"]) == 64
    assert result["cache_len"] == 1, "exactly one cached digest"
    assert result["declaration"]["registry_digest"] == result["wire"]


def test_msgpack_is_not_imported_by_digest_or_declaration_alone() -> None:
    result = _run("service-first", "digest-first")
    assert result["msgpack_loaded"] is False


def test_digest_is_stable_across_processes() -> None:
    a = _run("service-first", "digest-first")
    b = _run("wire-first", "function-first")
    assert a["service"] == b["service"]


def test_in_process_cache_is_single_and_reused() -> None:
    assert service_protocol._CONTRACT_DIGEST_CACHE == [service_protocol.WIRE_CONTRACT_DIGEST]
    assert service_protocol.WIRE_CONTRACT_DIGEST == service_protocol._contract_digest()
    assert codec.typed_contract_declaration()["registry_digest"] == codec.schema_digest()
    assert service_protocol.WIRE_CONTRACT_DIGEST != codec.schema_digest()


def test_service_protocol_imports_without_third_party_libraries() -> None:
    # Mirrors the standard-library-only expectation in tests/test_service_protocol.py.
    code = (
        "import sys; import bt_api_base.service_protocol; "
        "bad = [m for m in ('msgpack','numpy','pandas','pyarrow') if m in sys.modules]; "
        "print(bad)"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, cwd="/")
    assert proc.stdout.strip() == "[]"
