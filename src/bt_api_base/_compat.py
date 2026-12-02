"""Compatibility shims for the supported Python range.

The package requires Python >= 3.11 (``pyproject.toml``), so every name here is
provided by the standard library. The module and its five public names are
kept because sibling SDK/plugin packages import them directly
(``from bt_api_base._compat import Self`` etc.); only the unreachable
``typing_extensions`` / ``StrEnum`` fallbacks for older interpreters were
removed (CL-01, 2026-12-02).
"""

from __future__ import annotations

from datetime import UTC
from enum import StrEnum
from typing import Never, ParamSpec, Self

__all__ = ["Never", "ParamSpec", "Self", "StrEnum", "UTC"]
