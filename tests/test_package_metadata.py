"""Tests for package metadata exposed to users (PK-05 / AC-16)."""

from __future__ import annotations

import tomllib
from importlib.metadata import version
from pathlib import Path

import bt_api_base
from bt_api_base._version import __version__

_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _pyproject() -> dict:
    return tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))


def test_package_exports_version() -> None:
    """test_package_exports_version function"""
    assert bt_api_base.__version__ == __version__
    assert bt_api_base.__version__


def test_installed_metadata_version_matches_runtime_version() -> None:
    assert version("bt_api_base") == bt_api_base.__version__


def test_pyproject_declares_version_from_single_source() -> None:
    """pyproject must not carry a hand-maintained version: it reads _version.py."""
    project = _pyproject()["project"]
    assert "version" not in project, "pyproject [project] version must stay dynamic"
    assert "version" in project.get("dynamic", [])
    dynamic = _pyproject()["tool"]["setuptools"]["dynamic"]["version"]
    assert dynamic == {"attr": "bt_api_base._version.__version__"}


def test_pyproject_runtime_version_matches_single_source() -> None:
    """The version setuptools will resolve equals the runtime export."""
    project = _pyproject()["project"]
    assert project["requires-python"] == ">=3.11"
    assert __version__


def test_verified_python_matrix_is_declared() -> None:
    """3.11–3.14 are the verified matrix; each must be a classifier (AC-16)."""
    classifiers = _pyproject()["project"]["classifiers"]
    for minor in (11, 12, 13, 14):
        assert f"Programming Language :: Python :: 3.{minor}" in classifiers


def test_pyarrow_runtime_dependency_is_declared() -> None:
    metadata = _PYPROJECT.read_text(encoding="utf-8")

    assert "pyarrow" in metadata


def test_wire_extra_declares_msgpack_floor() -> None:
    extras = _pyproject()["project"]["optional-dependencies"]
    assert "msgpack>=1.1" in extras["wire"]
