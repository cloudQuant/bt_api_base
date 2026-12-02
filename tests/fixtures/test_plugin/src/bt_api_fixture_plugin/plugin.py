"""Minimal bt_api plugin used only by bt_api_base artifact smoke tests (AC-05)."""

from bt_api_base.plugins.errors import PluginOptionalDependencyError
from bt_api_base.plugins.protocol import PluginInfo


class FixtureFeed:
    def __init__(self, data_queue, **kwargs):
        self.data_queue = data_queue
        self.kwargs = kwargs


def register_plugin(registry):
    registry.register_feed("FIXTURE___SPOT", FixtureFeed)
    return PluginInfo(
        name="fixture_plugin",
        version="0.0.1",
        core_requires=">=0.1,<1.0",
        supported_exchanges=("FIXTURE___SPOT",),
        supported_asset_types=("SPOT",),
        plugin_module=__name__,
    )


def register_plugin_missing_dependency(registry):
    raise PluginOptionalDependencyError("fixture optional dependency is not installed")


def register_plugin_broken(registry):
    raise RuntimeError("fixture plugin is broken on purpose")
