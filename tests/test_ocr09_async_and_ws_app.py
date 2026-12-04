"""Regression tests for OCR-09: AsyncBase.close loop safety and MyWebsocketApp validation/stop."""

from __future__ import annotations

import asyncio
import threading
import time
import warnings
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bt_api_base.feeds.my_websocket_app import MyWebsocketApp
from bt_api_base.functions.async_base import AsyncBase


def test_ocr09_async_base_close_inside_running_loop_neither_deadlocks_nor_leaks() -> None:
    async def _exercise() -> tuple[float, bool, bool]:
        base = AsyncBase()
        session = base.get_session()
        base.session = session

        t0 = time.monotonic()
        base.close()
        elapsed = time.monotonic() - t0
        await asyncio.sleep(0)
        bg_thread = base._loop_thread
        bg_alive = bg_thread.is_alive() if bg_thread is not None else False
        return elapsed, session.closed, bg_alive

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        elapsed, is_closed, bg_alive = asyncio.run(_exercise())

    assert elapsed < 0.5
    assert is_closed is True
    assert bg_alive is False
    unclosed = [w for w in caught if "Unclosed" in str(w.message)]
    assert unclosed == []


def test_ocr09_async_base_close_at_end_of_asyncio_run_without_extra_await() -> None:
    session_ref = []

    async def _exercise_immediate_exit() -> None:
        base = AsyncBase()
        session = base.get_session()
        base.session = session
        session_ref.append(session)
        base.close()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        asyncio.run(_exercise_immediate_exit())

    assert session_ref[0].closed is True
    unclosed = [w for w in caught if "Unclosed" in str(w.message)]
    assert unclosed == []


def test_ocr09_async_base_close_handles_stopped_external_session_loop() -> None:
    ext_loop = asyncio.new_event_loop()
    try:
        base = AsyncBase()
        session = ext_loop.run_until_complete(asyncio.coroutine(base.get_session)() if False else _make_session(ext_loop, base))
        base.session = session
        base.close()
        assert session.closed is True
    finally:
        ext_loop.close()


async def _make_session(loop: asyncio.AbstractEventLoop, base: AsyncBase):
    assert asyncio.get_running_loop() is loop
    return base.get_session()


def test_ocr09_async_base_close_on_own_background_loop_callback() -> None:
    base = AsyncBase()
    loop = base.loop
    assert loop is not None

    fut = asyncio.run_coroutine_threadsafe(_make_session(loop, base), loop)
    session = fut.result(timeout=2.0)
    base.session = session

    done = threading.Event()
    elapsed_box: list[float] = []

    def _close_from_loop() -> None:
        t0 = time.monotonic()
        base.close()
        elapsed_box.append(time.monotonic() - t0)
        done.set()

    loop.call_soon_threadsafe(_close_from_loop)
    assert done.wait(timeout=1.5)
    assert elapsed_box[0] < 0.5
    deadline = time.monotonic() + 2.0
    while not session.closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert session.closed is True


def test_ocr09_my_websocket_app_rejects_missing_exchange_data_with_value_error() -> None:
    with pytest.raises(ValueError, match="exchange_data required when wss_url not provided"):
        MyWebsocketApp()


@pytest.mark.parametrize("bad_gap", [True, False, -1, -0.1, float("nan"), float("inf"), "5"])
def test_ocr09_my_websocket_app_validates_restart_gap(bad_gap) -> None:
    with pytest.raises(ValueError, match="restart_gap"):
        MyWebsocketApp(
            wss_url="wss://example.invalid/ws",
            exchange_data=SimpleNamespace(exchange_name="TEST"),
            restart_gap=bad_gap,
        )


def test_ocr09_my_websocket_app_stop_clears_ws_after_joining_workers() -> None:
    app = MyWebsocketApp(
        wss_url="wss://example.invalid/ws",
        exchange_data=SimpleNamespace(exchange_name="TEST"),
        shutdown_timeout=1.0,
    )
    observed_ws_during_watchdog_exit: list[object] = []
    release_watchdog = threading.Event()

    def _watchdog() -> None:
        release_watchdog.wait(timeout=1.0)
        observed_ws_during_watchdog_exit.append(app.ws)

    sock = SimpleNamespace(close=release_watchdog.set)
    app.ws = sock
    app._watchdog_process = threading.Thread(target=_watchdog, daemon=True)
    app._watchdog_process.start()

    app.stop()

    assert observed_ws_during_watchdog_exit == [sock]
    assert app.ws is None
