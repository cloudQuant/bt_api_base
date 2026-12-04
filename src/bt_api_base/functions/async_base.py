"""Module documentation"""

from __future__ import annotations

import asyncio
import contextlib as _contextlib
import json
import math as _math
import ssl
import threading as _threading
import traceback
from collections.abc import Callable, Coroutine, Mapping
from threading import Thread
from typing import Any, cast

from aiohttp import ClientSession, ClientTimeout, TCPConnector

from bt_api_base.error import (
    ServerError as _ServerError,
    UnifiedAuthError as _UnifiedAuthError,
    UnifiedError as _UnifiedError,
    UnifiedRateLimitError as _UnifiedRateLimitError,
)
from bt_api_base.exceptions import ConfigurationError, RequestFailedError
from bt_api_base.functions.calculate_time import get_string_tz_time
from bt_api_base.logging_factory import get_logger

__all__ = ["AsyncBase"]


class AsyncBase:
    """Class AsyncBase"""

    def __init__(self, **kwargs: Any) -> None:
        """__init__ method"""
        self.loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: Thread | None = None
        self._stopping = False
        self.keepalive_timeout = 30
        self.client_timeout = 5
        self.limit = 100
        self.session: ClientSession | None = None
        self._ssl_context = self._resolve_ssl_context(kwargs)
        self.async_proxy: str | None = kwargs.get("async_proxy")
        if self.async_proxy is None:
            import urllib.request

            system_proxies = urllib.request.getproxies()
            self.async_proxy = system_proxies.get("https") or system_proxies.get("http")
        self.async_base_logger = get_logger("async_data")
        self.start_loop()

    def start_loop(self) -> tuple[asyncio.AbstractEventLoop, Thread]:
        """start_loop method"""
        existing_thread = getattr(self, "_loop_thread", None)
        if (
            self.loop is not None
            and not self.loop.is_closed()
            and existing_thread is not None
            and existing_thread.is_alive()
        ):
            return self.loop, existing_thread

        self._stopping = False
        if self.loop is None or self.loop.is_closed():
            self.loop = asyncio.new_event_loop()
        loop_thread = Thread(target=self._start_thread_loop, daemon=True)
        self._loop_thread = loop_thread
        loop_thread.start()
        return self.loop, loop_thread

    def _start_thread_loop(self) -> None:
        loop = self.loop
        if loop is None:
            return
        asyncio.set_event_loop(loop)
        try:
            while not getattr(self, "_stopping", False):
                try:
                    if loop.is_closed():
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        self.loop = loop
                    loop.run_forever()
                except Exception:
                    from bt_api_base.feeds.transport_safety import sanitize_text

                    self.async_base_logger.error(sanitize_text(traceback.format_exc()))
                    if not loop.is_closed():
                        loop.close()
        finally:
            if not loop.is_closed():
                with _contextlib.suppress(Exception):
                    loop.close()

    def release(self) -> None:
        """Stop the background event loop thread deterministically."""
        self._stopping = True
        loop = getattr(self, "loop", None)
        if loop is not None and not loop.is_closed():
            with _contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(loop.stop)
        thread = getattr(self, "_loop_thread", None)
        if (
            thread is not None
            and thread is not _threading.current_thread()
            and thread.is_alive()
        ):
            thread.join(timeout=2.0)
        self._loop_thread = None

    def submit(
        self,
        func: Coroutine[Any, Any, Any],
        callback: Callable[[Any], Any] | None = None,
    ) -> None:
        """submit method"""
        loop = self.loop
        if loop is None or loop.is_closed() or getattr(self, "_stopping", False):
            func.close()
            return
        future = asyncio.run_coroutine_threadsafe(func, loop)
        if callback is not None:
            future.add_done_callback(callback)

    @classmethod
    def _resolve_ssl_context(cls, options: Mapping[str, Any]) -> ssl.SSLContext:
        """Return a verified TLS context and reject opt-out configuration."""
        for key in ("verify_ssl", "ssl_verify"):
            if key in options and options[key] is not True:
                raise ConfigurationError(f"{key} cannot disable TLS certificate verification")

        configured = [
            options[key] for key in ("ssl", "async_ssl", "ssl_context") if key in options
        ]
        if any(value is False for value in configured):
            raise ConfigurationError("TLS certificate verification cannot be disabled")
        contexts = [value for value in configured if isinstance(value, ssl.SSLContext)]
        if len({id(value) for value in contexts}) > 1:
            raise ConfigurationError("Conflicting TLS contexts were provided")
        unsupported = [
            value
            for value in configured
            if value is not None and value is not True and not isinstance(value, ssl.SSLContext)
        ]
        if unsupported:
            raise ConfigurationError("TLS configuration must be True or a verified SSLContext")
        context = contexts[0] if contexts else ssl.create_default_context()
        return cls._require_verified_ssl_context(context)

    @staticmethod
    def _require_verified_ssl_context(context: ssl.SSLContext) -> ssl.SSLContext:
        if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
            raise ConfigurationError(
                "TLS context must enable hostname checks and require certificate validation"
            )
        return context

    def get_session(self) -> ClientSession:
        """get_session method"""
        ssl_context = self._require_verified_ssl_context(self._ssl_context)
        conn = TCPConnector(
            ssl=ssl_context,
            keepalive_timeout=self.keepalive_timeout,
            limit=self.limit,
        )
        session = ClientSession(connector=conn)
        return session

    def close(self) -> None:
        """Close the aiohttp session (if any) and stop the background loop thread."""
        loop = getattr(self, "loop", None)
        session = getattr(self, "session", None)
        self.session = None
        defer_release = False
        if session is not None and not session.closed:
            session_loop = getattr(session, "_loop", None) or loop
            running_loop: asyncio.AbstractEventLoop | None = None
            with _contextlib.suppress(RuntimeError):
                running_loop = asyncio.get_running_loop()
            with _contextlib.suppress(Exception):
                if session_loop is not None and session_loop is running_loop:
                    close_task = session_loop.create_task(session.close())

                    def _finalize_same_loop(_task: asyncio.Task[Any]) -> None:
                        if not session.closed:
                            connector = getattr(session, "connector", None)
                            if connector is not None and not getattr(connector, "closed", True):
                                with _contextlib.suppress(Exception):
                                    close_sync = getattr(connector, "_close", None)
                                    if callable(close_sync):
                                        close_sync()
                                session._connector = None  # type: ignore[attr-defined]
                            session._closed = True  # type: ignore[attr-defined]
                        if session_loop is loop:
                            self.release()

                    close_task.add_done_callback(_finalize_same_loop)
                    if session_loop is loop:
                        defer_release = True
                elif (
                    session_loop is not None
                    and not session_loop.is_closed()
                    and session_loop.is_running()
                ):
                    fut = asyncio.run_coroutine_threadsafe(session.close(), session_loop)
                    fut.result(timeout=2.0)
                elif session_loop is not None and not session_loop.is_closed():
                    session_loop.run_until_complete(session.close())
                else:
                    connector = getattr(session, "connector", None)
                    if connector is not None and not getattr(connector, "closed", True):
                        close_sync = getattr(connector, "_close", None)
                        if callable(close_sync):
                            close_sync()
                    session._connector = None  # type: ignore[attr-defined]
                    session._closed = True  # type: ignore[attr-defined]
        if not defer_release:
            self.release()

    async def _decode_async_response(self, resp: Any) -> dict[Any, Any]:
        from bt_api_base.feeds.transport_safety import sanitize_text

        venue = str(getattr(self, "exchange_name", ""))
        status = int(getattr(resp, "status", 200))

        if 200 <= status < 300:
            try:
                parsed = await resp.json(content_type=None)
                if isinstance(parsed, Mapping):
                    return dict(parsed)
                return {"data": parsed, "status_code": status}
            except Exception:
                text = await resp.text()
                return {"text": text, "status_code": status}

        if 400 <= status < 500 and status not in (404, 410, 429):
            try:
                parsed_4xx = await resp.json(content_type=None)
                if isinstance(parsed_4xx, Mapping):
                    return dict(parsed_4xx)
            except Exception:
                pass

        try:
            err_body = await resp.json(content_type=None)
        except Exception:
            err_body = {"text": await resp.text()}

        msg_dict = err_body if isinstance(err_body, Mapping) else {}
        if status == 429:
            err = _UnifiedRateLimitError(venue=venue, response=err_body)
            resp_headers = getattr(resp, "headers", None) or {}
            retry_after = resp_headers.get("Retry-After")
            if retry_after is not None:
                with _contextlib.suppress(ValueError, TypeError):
                    parsed_retry = float(retry_after)
                    if _math.isfinite(parsed_retry) and parsed_retry >= 0:
                        err.retry_after = parsed_retry
            raise err
        if status in (401, 403):
            detail = msg_dict.get("msg", msg_dict.get("message", "Auth error"))
            raise _UnifiedAuthError(
                venue=venue,
                response=err_body,
                message=f"HTTP {status}: {sanitize_text(detail)}",
            )
        if status >= 500:
            raise _ServerError(venue=venue, status=status, response=err_body)
        detail = msg_dict.get("msg", msg_dict.get("message", "Request failed"))
        raise RequestFailedError(
            venue=venue,
            status_code=status,
            message=f"HTTP {status}: {sanitize_text(detail)}",
        )

    async def async_http_request(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        body: dict[str, Any] | str | None = None,
        timeout: float | None = None,
    ) -> dict[Any, Any]:
        """async_http_request method"""
        failure: Exception | None = None
        try:
            session = self.session
            if session is None or session.closed:
                session = self.get_session()
                self.session = session
            # Signed requests must not follow redirects to a different origin.
            params: dict[str, object] = {"allow_redirects": False}
            if timeout is not None:
                params["timeout"] = ClientTimeout(total=float(timeout))
            if headers is not None:
                params["headers"] = headers
            if body is not None:
                params["data"] = (
                    body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
                )
            if self.async_proxy:
                params["proxy"] = self.async_proxy
            func = getattr(session, method.lower(), None)
            if not callable(func):
                raise ValueError(f"Unsupported HTTP method: {method}")
            async with func(url, **params) as resp:
                return await self._decode_async_response(resp)
        except (_UnifiedError, RequestFailedError) as structured_err:
            failure = structured_err
        except Exception as error:
            from bt_api_base.feeds.transport_safety import (
                sanitize_text,
                sensitive_mapping_values,
            )

            sensitive_values = sensitive_mapping_values(headers)
            if isinstance(body, Mapping):
                sensitive_values += sensitive_mapping_values(body)
            message = sanitize_text(error, sensitive_values=sensitive_values)
            safe_traceback = sanitize_text(
                traceback.format_exc(), sensitive_values=sensitive_values
            )
            self.async_base_logger.info(f"rest_async:{get_string_tz_time()} {safe_traceback}")
            failure = RequestFailedError(
                venue=str(getattr(self, "exchange_name", "")),
                message=f"Async request failed: {message}",
            )

        # Raise outside the except block so Python does not retain the raw
        # aiohttp exception (and its signed request URL) as __context__.
        raise failure from None


def _main() -> None:
    r = AsyncBase()
    try:
        _loop = asyncio.new_event_loop()
        _loop.run_until_complete(
            r.async_http_request(
                "get", "https://fapi.binance.com/fapi/v1/depth?symbol=BTCUSDT&limit=10"
            )
        )
    finally:
        r.close()


if __name__ == "__main__":
    _main()
