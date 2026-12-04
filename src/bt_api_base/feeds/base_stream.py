"""
 —  WebSocket / CTP SPI / IB TWS
， connect/disconnect/subscribe_topics/_run_loop
"""

from __future__ import annotations

import math as _math
import threading
import time as _time
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any

from bt_api_base.logging_factory import get_logger


class ConnectionState(Enum):
    """"""

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    AUTHENTICATED = "authenticated"
    ERROR = "error"


class BaseDataStream(ABC):
    """

    :
      - connect():
      - disconnect():
      - subscribe_topics(topics):
      - _run_loop(): （）
    """

    def __init__(self, data_queue: Any = None, **kwargs: Any) -> None:
        """__init__ method"""
        self.data_queue = data_queue
        self.stream_name = kwargs.get("stream_name", self.__class__.__name__)
        self._running = False
        self._state = ConnectionState.DISCONNECTED
        self._thread: threading.Thread | None = None
        self._lifecycle_lock = threading.Lock()
        self.logger = get_logger("unknown")

    @property
    def state(self) -> ConnectionState:
        """state method"""
        return self._state

    @state.setter
    def state(self, new_state: ConnectionState) -> None:
        """state method"""
        old_state = self._state
        self._state = new_state
        self.on_state_change(old_state, new_state)

    def on_state_change(self, old_state: ConnectionState, new_state: ConnectionState) -> None:
        """，"""
        self.logger.info(f"{self.stream_name} state: {old_state.value} -> {new_state.value}")

    @abstractmethod
    def connect(self) -> None:
        """"""
        ...

    @abstractmethod
    def disconnect(self) -> None:
        """"""
        ...

    @abstractmethod
    def subscribe_topics(self, topics: list[dict[str, Any]]) -> None:
        """
        :param topics: list of topic dicts, e.g. [{"topic": "kline", "symbol": "BTC-USDT", "period": "1m"}]
        """
        ...

    @abstractmethod
    def _run_loop(self) -> None:
        """， daemon"""
        ...

    def start(self) -> None:
        """"""
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                self._running = True
                return
            self._running = True
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        """"""
        with self._lifecycle_lock:
            self._running = False
            thread = self._thread
        self.disconnect()
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=2.0)

    def is_running(self) -> bool:
        """is_running method"""
        return self._running

    def push_data(self, data: Any) -> None:
        """"""
        if self.data_queue is not None:
            self.data_queue.put(data)
        else:
            self.logger.warning(f"{self.stream_name}: data_queue is None, data dropped")

    def wait_connected(self, timeout: float = 30, interval: float = 0.5) -> bool:
        """
        :param timeout:
        :param interval:
        :return: True if connected, False if timeout
        """
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
            raise ValueError("timeout must be a finite nonnegative number")
        timeout_val = float(timeout)
        if not _math.isfinite(timeout_val) or timeout_val < 0:
            raise ValueError("timeout must be a finite nonnegative number")

        if isinstance(interval, bool) or not isinstance(interval, (int, float)):
            raise ValueError("interval must be a finite positive number")
        interval_val = float(interval)
        if not _math.isfinite(interval_val) or interval_val <= 0:
            raise ValueError("interval must be a finite positive number")

        if self._state in (ConnectionState.CONNECTED, ConnectionState.AUTHENTICATED):
            return True

        deadline = _time.monotonic() + timeout_val
        while True:
            if self._state in (ConnectionState.CONNECTED, ConnectionState.AUTHENTICATED):
                return True
            remaining = deadline - _time.monotonic()
            if remaining <= 0:
                break
            _time.sleep(min(interval_val, remaining))

        if self._state in (ConnectionState.CONNECTED, ConnectionState.AUTHENTICATED):
            return True
        self.logger.warning(f"{self.stream_name}: wait_connected timeout after {timeout}s")
        return False
