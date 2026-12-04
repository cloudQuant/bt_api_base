"""Regression tests for BUG-11: EventBus thread safety, service_protocol thread-local hot-path caches, OrderBookData copy & ExchangeData serialization."""

from __future__ import annotations

import json
import threading
import uuid

import msgpack

from bt_api_base import service_protocol as sp
from bt_api_base.containers.exchanges.exchange_data import ExchangeData
from bt_api_base.containers.orderbooks.orderbook import OrderBookData
from bt_api_base.event_bus import EventBus


def test_bug11_event_bus_concurrent_emit_and_get_last_errors() -> None:
    bus = EventBus()

    def failing_handler(payload: int) -> None:
        if payload % 2 == 0:
            raise ValueError(f"bad:{payload}")

    bus.on("tick", failing_handler)
    errors_seen: list[int] = []

    def worker(offset: int) -> None:
        for idx in range(50):
            bus.emit("tick", offset + idx)
            snap = bus.get_last_errors()
            errors_seen.append(len(snap))

    threads = [threading.Thread(target=worker, args=(i * 100,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors_seen) == 200


def test_bug11_service_protocol_thread_local_caches_isolated_across_threads() -> None:
    def make_packet(actor: str, seq: int) -> bytes:
        wire = {
            "contract": sp.wire_contract_digest(),
            "header": {
                "protocol_version": 3,
                "kind": "event",
                "message_id": uuid.uuid4().hex,
                "correlation_id": None,
                "identity": {
                    "role": "service",
                    "principal_ref": f"hub-{actor}",
                    "actor_ref": actor,
                    "delegate_ref": None,
                },
                "scope": {
                    "execution_domain_ref": f"domain-{actor}",
                    "account_ref": None,
                    "account_refs": [],
                    "strategy_ref": None,
                    "run_id": None,
                    "manual_book_ref": None,
                    "portfolio_ref": None,
                    "group_id": None,
                    "leg_id": None,
                },
                "operation": f"op.{actor}",
                "schema_id": "sdk.market.event",
                "schema_version": 1,
                "sent_at_utc": "2026-11-04T01:02:03Z",
                "owner_epoch": None,
                "stream_id": f"stream-{actor}",
                "stream_epoch": "e1",
                "sequence": seq,
            },
            "payload": {"actor": actor, "seq": seq},
        }
        return msgpack.packb(wire, use_bin_type=True)

    failures: list[str] = []

    def decode_loop(actor: str) -> None:
        for seq in range(1, 80):
            env = sp.decode_envelope(make_packet(actor, seq))
            if env.header.identity.actor_ref != actor or env.payload["actor"] != actor:
                failures.append(f"mismatch:{actor}")

    threads = [threading.Thread(target=decode_loop, args=(f"a{i}",)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert failures == []


def test_bug11_orderbook_get_all_data_returns_defensive_copy() -> None:
    ob = OrderBookData({}, has_been_json_encoded=True)
    ob._initialized = True
    ob.exchange_name = "BINANCE"
    ob.symbol_name = "BTCUSDT"
    ob.bid_price_list = [65000.0, 64999.0]
    ob.ask_price_list = [65001.0, 65002.0]

    first = ob.get_all_data()
    first["exchange_name"] = "TAMPERED"
    first["bid_price_list"].append(0.0)

    second = ob.get_all_data()
    assert second["exchange_name"] == "BINANCE"
    assert second["bid_price_list"] == [65000.0, 64999.0]
    assert ob.bid_price_list == [65000.0, 64999.0]


def test_bug11_exchange_data_to_dict_is_json_serializable_and_supports_redaction() -> None:
    ed = ExchangeData(
        {
            "exchange_name": "OKX",
            "rest_url": "https://www.okx.com",
            "api_key": "live-key",
            "api_secret": "live-secret",
            "passphrase": "live-passphrase",
        }
    )
    raw = ed.to_dict()
    encoded = json.dumps(raw)
    assert '"exchange_name": "OKX"' in encoded
    assert "get_wss_url" not in raw
    assert "raise400" not in raw

    redacted = ed.to_redacted_dict()
    assert redacted["api_key"] == "***REDACTED***"
    assert redacted["api_secret"] == "***REDACTED***"
    assert redacted["passphrase"] == "***REDACTED***"
    assert "live-secret" not in repr(ed)
