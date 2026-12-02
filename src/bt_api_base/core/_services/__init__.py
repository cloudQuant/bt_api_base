"""Private implementation package for ``bt_api_base.core.services`` (ST-05).

Modules here hold the service classes split by responsibility:

* ``connection`` – connection pools (infrastructure)
* ``events``     – event bus (infrastructure)
* ``cache``      – cache and rate limiting (infrastructure)
* ``business``   – market data, trading and account services

``bt_api_base.core.services`` re-exports every class and pins ``__module__``
to that public path, so ``repr``, pickling and the historical import path are
unchanged. Nothing here imports the facade.
"""
