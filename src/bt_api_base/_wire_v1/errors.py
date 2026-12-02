"""Exception type for wire contract v1 (private implementation module).

``WireCodecError`` is *defined* here so that every ``_wire_v1`` module can
import it at module level without importing the facade (which would create an
import cycle). The facade re-exports the class and resets ``__module__`` to
``bt_api_base.wire_codec_v1`` so that ``repr``, pickling and the historical
import path are unchanged.
"""

from __future__ import annotations


class WireCodecError(ValueError):
    """Finite, value-free wire contract failure."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)
