"""
Core services for modern bt_api_py architecture.

ST-05: the implementations live in the private ``bt_api_base.core._services``
package (connection / events / cache / business). This module is the public
facade: it re-exports every service class under its historical name and pins
``__module__`` to ``bt_api_base.core.services`` so that ``repr``, pickling,
``core/__init__`` re-exports and downstream ``isinstance``/``type`` checks are
unchanged. The ``@singleton`` registrations happen when the private modules
are imported below, exactly as they happened at import time before the split.
"""

from __future__ import annotations

import asyncio  # noqa: F401 - historical implicit re-export of the facade
import contextlib  # noqa: F401
import copy  # noqa: F401
import json  # noqa: F401
import time  # noqa: F401
from collections import defaultdict  # noqa: F401
from collections.abc import Callable  # noqa: F401
from dataclasses import dataclass  # noqa: F401
from typing import Any  # noqa: F401

from bt_api_base.core._services.business import (
    AccountService as _AccountService,
)
from bt_api_base.core._services.business import (
    MarketDataService as _MarketDataService,
)
from bt_api_base.core._services.business import (
    TradingService as _TradingService,
)
from bt_api_base.core._services.cache import CacheService as _CacheService
from bt_api_base.core._services.cache import RateLimitService as _RateLimitService
from bt_api_base.core._services.connection import ConnectionConfig as _ConnectionConfig
from bt_api_base.core._services.connection import ConnectionService as _ConnectionService
from bt_api_base.core._services.events import EventService as _EventService
from bt_api_base.core.async_context import (  # noqa: F401 - historical implicit re-export
    AsyncRateLimiter,
    AsyncSemaphore,
    async_circuit_breaker,
    async_retry,
    async_timeout,
)
from bt_api_base.core.dependency_injection import (  # noqa: F401 - historical implicit re-export
    Deferred,
    resolve_deferred,
    singleton,
)
from bt_api_base.core.interfaces import (  # noqa: F401 - historical implicit re-export
    ICache,
    IConnectionManager,
    IEventBus,
    IRateLimiter,
)
from bt_api_base.logging_factory import get_logger  # noqa: F401 - historical implicit re-export

__all__ = [
    "ConnectionConfig",
    "ConnectionService",
    "EventService",
    "CacheService",
    "RateLimitService",
    "MarketDataService",
    "TradingService",
    "AccountService",
]

_PUBLIC_MODULE = __name__

ConnectionConfig = _ConnectionConfig
ConnectionService = _ConnectionService
EventService = _EventService
CacheService = _CacheService
RateLimitService = _RateLimitService
MarketDataService = _MarketDataService
TradingService = _TradingService
AccountService = _AccountService

for _cls in (
    ConnectionConfig,
    ConnectionService,
    EventService,
    CacheService,
    RateLimitService,
    MarketDataService,
    TradingService,
    AccountService,
):
    _cls.__module__ = _PUBLIC_MODULE
del _cls
