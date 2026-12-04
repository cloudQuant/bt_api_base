"""Regression tests for BUG-12: dict helpers, bool rejection, @cached collision safety, DI cycle detection, PluginLoader idempotency & Registry unregister cleanup."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from bt_api_base.auth_config import IbAuthConfig, IbWebAuthConfig
from bt_api_base.cache import cached
from bt_api_base.core.dependency_injection import DIContainer
from bt_api_base.functions.utils import (
    from_dict_get_float,
    from_dict_get_int,
    from_dict_get_string,
)
from bt_api_base.plugins.errors import PluginOptionalDependencyError
from bt_api_base.plugins.loader import PluginLoader
from bt_api_base.plugins.protocol import PluginInfo
from bt_api_base.registry import ExchangeRegistry


def test_bug12_from_dict_helpers_handle_none_and_reject_bools() -> None:
    assert from_dict_get_string({"k": None}, "k", default="fallback") == "fallback"
    assert from_dict_get_string({"k": None}, "k") is None
    assert from_dict_get_int({"k": True}, "k", default=9) == 9
    assert from_dict_get_int({"k": False}, "k", default=9) == 9
    assert from_dict_get_float({"k": True}, "k", default=1.5) == 1.5
    assert from_dict_get_float({"k": False}, "k", default=1.5) == 1.5


def test_bug12_auth_config_rejects_bool_ports_client_ids_and_timeouts() -> None:
    with pytest.raises(ValueError, match="port"):
        IbAuthConfig(port=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="client_id"):
        IbAuthConfig(client_id=False)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timeout"):
        IbWebAuthConfig(timeout=True)  # type: ignore[arg-type]


def test_bug12_cached_decorator_prevents_delimiter_and_type_collisions() -> None:
    calls: list[tuple[Any, Any]] = []

    @cached(ttl=60.0)
    def combine(*args: Any, **kwargs: Any) -> int:
        calls.append((args, kwargs))
        return len(calls)

    assert combine("a:b") != combine("a", "b")
    assert combine(1) != combine("1")
    assert combine(True) != combine(1)
    assert combine((1, 2)) != combine([1, 2])
    assert combine("x=1") != combine(x=1)
    assert len(calls) == 9
    # Repeat calls hit cache without incrementing call count
    assert combine(True) != combine(1)
    assert len(calls) == 9


def test_bug12_di_container_detects_circular_dependencies() -> None:
    container = DIContainer()

    class ServiceA:
        def __init__(self, b: ServiceB) -> None:
            self.b = b

    class ServiceB:
        def __init__(self, a: ServiceA) -> None:
            self.a = a

    # Evaluate annotations cleanly via local registration
    ServiceA.__init__.__annotations__["b"] = ServiceB
    ServiceB.__init__.__annotations__["a"] = ServiceA

    container.register_singleton(ServiceA, ServiceA)
    container.register_singleton(ServiceB, ServiceB)

    with pytest.raises(ValueError, match="Circular dependency detected"):
        container.resolve(ServiceA)


def test_bug12_plugin_loader_idempotent_on_failed_and_skipped_mismatched_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @dataclass
    class _EP:
        name: str
        value: str
        fn: Any
        module: str = "demo.mod"
        group: str = "bt_api.plugins"

        def load(self) -> Any:
            return self.fn

    fail_calls = 0
    skip_calls = 0

    def bad_register(_reg: Any) -> PluginInfo:
        nonlocal fail_calls
        fail_calls += 1
        # Undeclared exchange triggers PluginRegistrationError with info.name != entry_name
        return PluginInfo(
            name="different_meta_name",
            version="1.0.0",
            core_requires=">=0.1,<1.0",
            supported_exchanges=("MISSING___SPOT",),
            supported_asset_types=("SPOT",),
        )

    def skip_register(_reg: Any) -> PluginInfo:
        nonlocal skip_calls
        skip_calls += 1
        raise PluginOptionalDependencyError("missing extra")

    reg = ExchangeRegistry.create_isolated()
    loader = PluginLoader(reg)
    eps = [
        _EP("ep_fail", "demo.mod:bad", bad_register),
        _EP("ep_skip", "demo.mod:skip", skip_register),
    ]
    monkeypatch.setattr(loader, "_discover_entry_points", lambda group: list(eps))

    loader.load_all()
    loader.load_all()
    assert fail_calls == 1
    assert skip_calls == 1


def test_bug12_registry_unregister_cleans_all_associated_maps() -> None:
    reg = ExchangeRegistry.create_isolated()

    class _Feed:
        pass

    class _ED:
        pass

    class _Stream:
        pass

    reg.register_feed("DEMO___SPOT", _Feed)
    reg.register_exchange_data("DEMO___SPOT", _ED)
    reg.register_stream("DEMO___SPOT", "market", _Stream)
    reg.register_balance_handler("DEMO___SPOT", lambda x: x)

    assert reg.unregister_feed("DEMO___SPOT") is True
    assert reg.get_feed_class("DEMO___SPOT") is None
    assert reg.get_exchange_data_class("DEMO___SPOT") is None
    assert reg.get_stream_classes("DEMO___SPOT") == {}
    assert reg.get_balance_handler("DEMO___SPOT") is None
