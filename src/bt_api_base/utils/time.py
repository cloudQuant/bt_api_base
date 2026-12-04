"""UTC timestamp conversion utilities."""

from __future__ import annotations

import math as _math
from datetime import datetime

from bt_api_base._compat import UTC as _UTC


def convert_utc_timestamp(timestamp: int | float | str | None) -> datetime | None:
    """Convert Unix timestamp (s, ms, us, or ns) into naive UTC datetime.

    Args:
        timestamp: Unix timestamp in seconds, milliseconds, microseconds, or nanoseconds
            (as ``int``, ``float``, or numeric ``str``).

    Returns:
        Naive UTC ``datetime`` truncated to whole seconds, or ``None`` for invalid input.
    """
    if timestamp is None or isinstance(timestamp, bool):
        return None

    ts: float
    if isinstance(timestamp, str):
        stripped = timestamp.strip()
        if not stripped:
            return None
        try:
            ts = float(stripped)
        except ValueError:
            return None
    elif isinstance(timestamp, (int, float)):
        ts = float(timestamp)
    else:
        return None

    if not _math.isfinite(ts):
        return None

    abs_ts = abs(ts)
    if abs_ts >= 1e17:  # Nanosecond timestamp
        ts /= 1e9
    elif abs_ts >= 1e14:  # Microsecond timestamp
        ts /= 1e6
    elif abs_ts >= 1e11:  # Millisecond timestamp
        ts /= 1e3

    try:
        return datetime.fromtimestamp(ts, tz=_UTC).replace(tzinfo=None, microsecond=0)
    except (OverflowError, OSError, ValueError):
        return None
