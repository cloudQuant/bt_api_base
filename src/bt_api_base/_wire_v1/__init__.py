"""Private implementation package for wire contract v1 (ST-02 pilot).

Modules here hold *stateless* conversions split by domain. The public entry
points, the kind registry, the schema digest, the typed-part/declaration
helpers and every name that tests or downstream code replace dynamically stay
in :mod:`bt_api_base.wire_codec_v1`, which is the only owner of that state.
Nothing in this package imports the facade at module import time.
"""
