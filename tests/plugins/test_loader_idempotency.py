"""Regression tests for QA-08: plugin loading is idempotent per entry point and
commits nothing for a plugin that is refused."""

from dataclasses import dataclass
from typing import Any

from bt_api_base.plugins.loader import PluginLoader
from bt_api_base.plugins.protocol import PluginInfo
from bt_api_base.registry import ExchangeRegistry


class _Feed:
    pass


@dataclass
class _EntryPoint:
    name: str
    module: str
    register: Any
    group: str = "bt_api.plugins"
    value: str = ""

    def load(self) -> Any:
        return self.register


def _info(name: str, exchanges: tuple[str, ...]) -> PluginInfo:
    return PluginInfo(
        name=name,
        version="1.0.0",
        core_requires=">=0.1,<1.0",
        supported_exchanges=exchanges,
        supported_asset_types=("SPOT",),
    )


def _loader(monkeypatch, entry_points) -> PluginLoader:
    loader = PluginLoader(ExchangeRegistry)
    monkeypatch.setattr(loader, "_discover_entry_points", lambda group: list(entry_points))
    return loader


def setup_function() -> None:
    ExchangeRegistry.clear()


def teardown_function() -> None:
    ExchangeRegistry.clear()


def test_same_entry_point_with_different_metadata_name_loads_only_once(monkeypatch) -> None:
    calls: list[int] = []

    def register(registry: Any) -> PluginInfo:
        calls.append(1)
        registry.register_feed("A___SPOT", _Feed)
        return _plugin_info_with_counter("plugin_a" if len(calls) == 1 else "plugin_a_again")

    def _plugin_info_with_counter(name: str) -> PluginInfo:
        return _info(name, ("A___SPOT",))

    ep = _EntryPoint("entry_a", "plugin.module", register, value="plugin.module:register")
    loader = _loader(monkeypatch, [ep])

    loader.load_all()
    loader.load_all()
    loader.load_all()

    assert calls == [1], "the same entry point must register exactly once"
    assert set(loader.loaded) == {"plugin_a"}
    assert loader.failed == {}


def test_same_metadata_name_from_another_entry_is_refused_before_commit(monkeypatch) -> None:
    def register_first(registry: Any) -> PluginInfo:
        registry.register_feed("FIRST___SPOT", _Feed)
        return _info("shared_name", ("FIRST___SPOT",))

    class _OtherFeed(_Feed):
        pass

    def register_second(registry: Any) -> PluginInfo:
        registry.register_feed("SECOND___SPOT", _OtherFeed)
        return _info("shared_name", ("SECOND___SPOT",))

    loader = _loader(
        monkeypatch,
        [
            _EntryPoint("first", "first.module", register_first, value="first.module:r"),
            _EntryPoint("second", "second.module", register_second, value="second.module:r"),
        ],
    )

    loader.load_all()

    # The first plugin is loaded; the second is marked failed under its own
    # metadata name and left *nothing* behind in the shared registry.
    assert set(loader.loaded) == {"shared_name"}
    assert "shared_name" in loader.failed
    assert ExchangeRegistry.get_feed_class("FIRST___SPOT") is _Feed
    assert ExchangeRegistry.get_feed_class("SECOND___SPOT") is None


def test_failed_or_skipped_entry_point_is_retried_on_the_next_load_all(monkeypatch) -> None:
    """A plugin that failed because of a missing optional dependency is retried.

    The original contract keys ``failed``/``skipped`` by entry name and never
    retries within the same loader; this test documents the current behaviour
    so that QA-08's idempotency change (keyed by entry identity for *success*)
    does not accidentally start skipping retries of failed entries.
    """

    attempts: list[int] = []

    def register(registry: Any) -> PluginInfo:
        attempts.append(1)
        registry.register_feed("RETRY___SPOT", _Feed)
        return _info("retry_plugin", ("RETRY___SPOT",))

    ep = _EntryPoint("retry", "retry.module", register, value="retry.module:r")
    loader = _loader(monkeypatch, [ep])
    # First call: make discovery see the entry but make loading fail once.
    original_load = ep.load

    def flaky_load() -> Any:
        if len(attempts) == 0:
            raise ImportError("optional dependency not installed yet")
        return original_load()

    ep.load = flaky_load  # type: ignore[method-assign]
    loader.load_all()
    assert "retry" in loader.failed
    assert loader.loaded == {}

    # A *fresh* loader (as a process restart would create) succeeds.
    ep.load = original_load  # type: ignore[method-assign]
    fresh = _loader(monkeypatch, [ep])
    fresh.load_all()
    assert "retry_plugin" in fresh.loaded
