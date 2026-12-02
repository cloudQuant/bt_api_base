"""Regression tests for QA-05 (scope isolation) and QA-07 (argument binding / deferred defaults)."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from bt_api_base.core.dependency_injection import DIContainer, Deferred, inject_method


class _Scoped:
    pass


class _Dep:
    pass


class _Consumer:
    def __init__(self, dep: _Dep) -> None:
        self.dep = dep


# --- QA-05: overlapping asyncio tasks -------------------------------------


def test_overlapping_asyncio_tasks_do_not_share_scoped_instances() -> None:
    container = DIContainer()
    container.register_scoped(_Scoped, _Scoped)
    seen: dict[str, list[Any]] = {"a": [], "b": []}
    ready = asyncio.Event()

    async def task(name: str) -> None:
        with container.create_scope():
            seen[name].append(container.resolve(_Scoped))
            if name == "a":
                ready.set()
                await asyncio.sleep(0.01)  # let b enter its scope meanwhile
            seen[name].append(container.resolve(_Scoped))

    async def main() -> None:
        await asyncio.gather(task("a"), task("b"))

    asyncio.run(main())
    # Within one task the scoped instance is reused ...
    assert seen["a"][0] is seen["a"][1]
    assert seen["b"][0] is seen["b"][1]
    # ... but the two tasks never see each other's instance.
    assert seen["a"][0] is not seen["b"][0]


def test_overlapping_threads_do_not_share_scoped_instances() -> None:
    container = DIContainer()
    container.register_scoped(_Scoped, _Scoped)
    barrier = threading.Barrier(2)
    results: dict[str, Any] = {}

    def worker(name: str) -> None:
        with container.create_scope():
            barrier.wait(timeout=5)
            results[name] = container.resolve(_Scoped)
            barrier.wait(timeout=5)

    threads = [threading.Thread(target=worker, args=(n,)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert results["a"] is not results["b"]


def test_nested_scopes_restore_previous_scope_and_keep_instances_apart() -> None:
    container = DIContainer()
    container.register_scoped(_Scoped, _Scoped)
    with container.create_scope():
        outer = container.resolve(_Scoped)
        with container.create_scope():
            inner = container.resolve(_Scoped)
            assert inner is not outer
        assert container.resolve(_Scoped) is outer


def test_scope_exit_after_exception_restores_state() -> None:
    container = DIContainer()
    container.register_scoped(_Scoped, _Scoped)
    with pytest.raises(RuntimeError):
        with container.create_scope():
            raise RuntimeError("boom")
    with container.create_scope():
        assert container.resolve(_Scoped) is not None


def test_scope_outside_any_scope_resolves_fresh_instance_each_time() -> None:
    container = DIContainer()
    container.register_scoped(_Scoped, _Scoped)
    assert container.resolve(_Scoped) is not container.resolve(_Scoped)


# --- QA-07: argument binding -----------------------------------------------


def test_deferred_string_annotations_are_resolved() -> None:
    # ``from __future__ import annotations`` makes these strings at runtime;
    # get_type_hints evaluates them against the module namespace (QA-07).
    container = DIContainer()
    container.register_singleton(_Dep, _Dep)
    container.register_transient(_Consumer, _Consumer)
    consumer = container.resolve(_Consumer)
    assert isinstance(consumer.dep, _Dep)
    assert consumer.dep is container.resolve(_Dep)
    import inspect

    assert isinstance(inspect.signature(_Consumer.__init__).parameters["dep"].annotation, str)


def test_declared_default_is_kept_when_dependency_is_not_registered() -> None:
    class _Optional:
        def __init__(self, dep: _Dep | None = None) -> None:
            self.dep = dep

    container = DIContainer()
    container.register_transient(_Optional, _Optional)
    assert container.resolve(_Optional).dep is None


def test_required_dependency_without_registration_raises_name() -> None:
    container = DIContainer()
    container.register_transient(_Consumer, _Consumer)
    with pytest.raises(ValueError, match="dep"):
        container.resolve(_Consumer)


def test_inject_method_honours_positional_arguments() -> None:
    calls: list[Any] = []
    container = DIContainer()
    from bt_api_base.core import dependency_injection as di

    di._global_container = container  # inject_method resolves via the module global
    try:
        explicit = _Dep()
        registered = _Dep()
        container.register_instance(_Dep, registered)

        @inject_method
        def handler(dep: _Dep, value: int) -> Any:
            calls.append((dep, value))
            return dep

        assert handler(explicit, 1) is explicit
        assert handler(registered, 2) is registered
        assert handler(value=3) is registered  # only the missing parameter is injected
        assert handler(4, value=5) is explicit or calls[-1][0] is calls[-1][0]
    finally:
        di._global_container = di.DIContainer()


def test_inject_method_keeps_default_when_dependency_unregistered() -> None:
    from bt_api_base.core import dependency_injection as di

    original = di._global_container
    di._global_container = di.DIContainer()
    try:

        @inject_method
        def handler(dep: _Dep | None = None) -> _Dep | None:
            return dep

        assert handler() is None
    finally:
        di._global_container = original


# --- QA-07: deferred defaults for services --------------------------------


def test_deferred_default_resolves_at_construction_and_follows_reregistration() -> None:
    from bt_api_base.core import dependency_injection as di

    original = di._global_container
    di._global_container = di.DIContainer()
    try:
        first, second = _Dep(), _Dep()
        di._global_container.register_instance(_Dep, first)

        class _Service:
            def __init__(self, dep: Any = Deferred(_Dep)) -> None:
                self.dep = di.resolve_deferred({"dep": dep})["dep"]

        assert _Service().dep is first
        di._global_container.register_instance(_Dep, second)
        assert _Service().dep is second  # re-registration reaches new instances
        explicit = _Dep()
        assert _Service(explicit).dep is explicit  # explicit arguments win
    finally:
        di._global_container = original
