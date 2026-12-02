"""Shared decimal grammar for wire v1 (private implementation).

Stateless helpers only. ``WireCodecError`` comes from :mod:`_wire_v1.errors`
(module-level import, no facade dependency) so the hot paths pay no import
lookup per call.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from bt_api_base._wire_v1.errors import WireCodecError

MAX_DECIMAL_CHARS = 40

_DECIMAL_RE = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]*[1-9])?")


def canonical_decimal(value: Any) -> str:
    """Return the canonical v1 decimal lexeme for a finite number."""

    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise WireCodecError("WIRE_DECIMAL_INVALID")
    try:
        number = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    except (InvalidOperation, ValueError):
        raise WireCodecError("WIRE_DECIMAL_INVALID") from None
    if not number.is_finite():
        raise WireCodecError("WIRE_DECIMAL_INVALID")
    if number == 0:
        return "0"
    # Bound the exponent before formatting: a huge exponent would otherwise
    # expand into an enormous string before the length check (plan §8.2).
    sign_digits_exponent = number.as_tuple()
    exponent = sign_digits_exponent.exponent
    if not isinstance(exponent, int):  # non-finite: unreachable after is_finite()
        raise ValueError("non-finite decimal")
    digits = sign_digits_exponent.digits
    trailing = len(digits) - len(bytes(digits).rstrip(b"\x00"))
    if number.adjusted() >= MAX_DECIMAL_CHARS or exponent + trailing < -MAX_DECIMAL_CHARS:
        raise WireCodecError("WIRE_DECIMAL_INVALID")
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if not _DECIMAL_RE.fullmatch(text) or len(text) > MAX_DECIMAL_CHARS:
        raise WireCodecError("WIRE_DECIMAL_INVALID")
    return text


def parse_decimal(text: Any) -> Decimal:
    """Parse a canonical v1 decimal lexeme; anything else is rejected."""

    if (
        type(text) is not str
        or len(text) > MAX_DECIMAL_CHARS
        or text == "-0"
        or not _DECIMAL_RE.fullmatch(text)
    ):
        raise WireCodecError("WIRE_DECIMAL_INVALID")
    return Decimal(text)
