"""Contract tests for cleanup items CL-05 (config path) and CL-06 (.DS_Store)."""

from __future__ import annotations

import importlib.resources as resources
import subprocess
import warnings
from pathlib import Path

import pytest

import bt_api_base.config_loader as config_loader

_REPO = Path(__file__).resolve().parents[1]
_PACKAGE_CONFIGS = Path(config_loader.__file__).resolve().parent / "configs"


def test_config_path_for_non_binance_name_is_package_configs_dir_without_existence_check() -> None:
    # The base package ships no configs/ directory; the function still returns a
    # deterministic path and does not raise (public contract, CL-05).
    path = config_loader.get_exchange_config_path("okx.yaml")
    assert path == _PACKAGE_CONFIGS / "okx.yaml"
    assert not path.exists()


def test_config_path_binance_without_plugin_falls_back_to_package_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Simulate "bt_api_binance not installed": resources.files() raises.
    def _missing(name: str):
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(resources, "files", _missing)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no DeprecationWarning on the fallback path
        path = config_loader.get_exchange_config_path("binance.yaml")
    assert path == _PACKAGE_CONFIGS / "binance.yaml"


def test_config_path_binance_plugin_without_resource_falls_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Plugin installed but its configs/binance.yaml is absent: silent fallback.
    class _Root:
        @staticmethod
        def joinpath(*parts: str) -> Path:
            return tmp_path / "bt_api_binance" / Path(*parts)

    monkeypatch.setattr(resources, "files", lambda name: _Root())
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        path = config_loader.get_exchange_config_path("binance.yaml")
    assert path == _PACKAGE_CONFIGS / "binance.yaml"


def test_config_path_binance_with_plugin_resource_prefers_plugin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource = tmp_path / "bt_api_binance" / "configs" / "binance.yaml"
    resource.parent.mkdir(parents=True)
    resource.write_text("exchange: binance\n", encoding="utf-8")

    class _Root:
        @staticmethod
        def joinpath(*parts: str) -> Path:
            return tmp_path / "bt_api_binance" / Path(*parts)

    monkeypatch.setattr(resources, "files", lambda name: _Root())
    with pytest.warns(DeprecationWarning):
        path = config_loader.get_exchange_config_path("binance.yaml")
    assert path == resource


def test_config_path_never_consults_plugin_for_other_names(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def _record(name: str):
        calls.append(name)
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(resources, "files", _record)
    config_loader.get_exchange_config_path("okx.yaml")
    config_loader.get_exchange_config_path("binance.yml")  # different name: no special case
    assert calls == []


def test_ds_store_is_not_tracked_and_is_ignored() -> None:
    # CL-06: the repository must not track .DS_Store; .gitignore must cover it.
    tracked = subprocess.run(
        ["git", "ls-files", ".DS_Store"], cwd=_REPO, capture_output=True, text=True
    ).stdout.strip()
    assert tracked == "", f".DS_Store is still tracked: {tracked}"
    assert ".DS_Store" in (_REPO / ".gitignore").read_text(encoding="utf-8")
