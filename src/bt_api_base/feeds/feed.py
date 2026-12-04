"""feed, 、、"""

from __future__ import annotations

import math as _math
import time as _time
from collections.abc import Mapping
from typing import Any, cast

from bt_api_base.exceptions import RequestError, RequestFailedError, RequestTimeoutError
from bt_api_base.feeds.capability import CapabilityMixin
from bt_api_base.feeds.connection_mixin import ConnectionMixin
from bt_api_base.feeds.http_client import HttpClient
from bt_api_base.feeds.transport_safety import (
    is_sensitive_key,
    sanitize_text,
    sanitize_url,
    sanitize_value,
)
from bt_api_base.functions.async_base import AsyncBase
from bt_api_base.logging_factory import get_logger

_MAX_RETRY_AFTER_SECONDS = 60.0


class Feed(AsyncBase, ConnectionMixin, CapabilityMixin):
    """Class Feed"""

    def __init__(self, data_queue: Any = None, **kwargs: Any) -> None:
        """
        feed initial
        :param data_queue: queue.Queue()
        :param kwargs: pass key-worded, variable-length arguments.
        """
        super().__init__(**kwargs)
        self.__init_connection__()
        self.data_queue = data_queue
        self.exchange_name = kwargs.get("exchange_name", "")
        self.proxies = kwargs.get("proxies")
        self.logger = get_logger("feed")
        self._http_client = HttpClient(
            venue=self.exchange_name,
            timeout=kwargs.get("timeout", 10.0),
            proxies=self.proxies,
        )

    def _is_sensitive_key(self, key: Any) -> bool:
        return cast("bool", is_sensitive_key(key))

    def _sanitize_for_log(self, value: Any) -> Any:
        return sanitize_value(value)

    def _sanitize_url_for_log(self, url: Any) -> Any:
        return sanitize_url(url)

    def handle_timeout_exception(
        self,
        url: str,
        method: str,
        body: Any,
        timeout: float | int,
        e: Exception,
    ) -> None:
        """
        handle timeout exception
        :param url: str, url
        :param method: str, method
        :param body: dict, body params
        :param timeout: int, timeout value
        :param e: exception type, exception value, exception traceback
        :return: None
        """
        sanitized_url = self._sanitize_url_for_log(url)
        sanitized_body = self._sanitize_for_log(body)
        self.logger.warning(
            f"exchange -> {self.exchange_name}\n "
            f"url -> {sanitized_url},\n "
            f"method -> {method},\n "
            f"body -> {sanitized_body},\n"
            f"rest timeout -> {timeout}s,\n"
            f"e -> {sanitize_text(e)}"
        )
        self.raise_timeout(timeout, self.exchange_name)

    def handle_request_exception(
        self, url: str, method: str, body: Any, exception: Exception
    ) -> None:
        """
        handle request exception
        :param url: str, url
        :param method: str, method
        :param body: dict, body params
        :param exception: exception type, exception value, exception traceback
        :return: None
        """
        sanitized_url = self._sanitize_url_for_log(url)
        sanitized_body = self._sanitize_for_log(body)
        self.logger.warning(
            f"exchange -> {self.exchange_name}\n "
            f"rest error -> \n "
            f"URL -> {sanitized_url}\n"
            f"METHOD -> {method}\n"
            f"BODY -> {sanitized_body}\n"
            f"ERROR: {sanitize_text(exception)}"
        )
        raise exception

    def handle_json_decode_error(
        self,
        url: str,
        headers: Mapping[str, Any] | None,
        body: Any,
        e: Exception,
    ) -> None:
        """
        handle json decode error
        :param url: str, url
        :param headers: dict headers
        :param body: dict, body params
        :param e: exception type, exception value, exception traceback
        :return: None
        """
        sanitized_url = self._sanitize_url_for_log(url)
        sanitized_headers = self._sanitize_for_log(headers)
        sanitized_body = self._sanitize_for_log(body)
        self.logger.warning(
            f"url -> {sanitized_url},\n headers -> {sanitized_headers},\n "
            f"body:{sanitized_body},\n e:{sanitize_text(e)}"
        )
        self.raise400(self.exchange_name)

    def raise_path_error(self, *args: Any) -> None:
        """
        raise path error
        :param args: pass a variable number of arguments
        :return: None
        """
        raise RequestError(self.exchange_name, detail=f"api not access {args}")

    def raise_timeout(self, timeout: float | int, *args: Any) -> None:
        """
        raise timeout error
        :param timeout: int, timeout
        :param args: pass a variable number of arguments
        :return: None
        """
        raise RequestTimeoutError(self.exchange_name, timeout=timeout)

    def raise400(self, *args: Any) -> None:
        """
        raise 400 error
        :param args: pass a variable number of arguments
        :return: None
        """
        raise RequestError(self.exchange_name, detail="rest request response <400>")

    def raise_proxy_error(self, *args: Any) -> None:
        """
        raise proxy error
        :param args: pass a variable number of arguments
        :return: None
        """
        raise RequestError(self.exchange_name, detail="proxy_error")

    def _retry_backoff(self, attempt: int, exception: Exception) -> None:
        """按 Retry-After（若异常携带）或指数退避等待。"""
        retry_after = getattr(exception, "retry_after", None)
        if retry_after is not None and not isinstance(retry_after, bool):
            try:
                delay = float(retry_after)
                if _math.isfinite(delay) and delay >= 0:
                    _time.sleep(min(delay, _MAX_RETRY_AFTER_SECONDS))
                    return
            except (TypeError, ValueError):
                pass
        _time.sleep(min(0.5 * (2**attempt), 2.0))

    def http_request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str] | None = None,
        body: Any = None,
        timeout: float = 10,
        max_retries: int = 3,
        *,
        retry_non_idempotent: bool = False,
        _include_status: bool = False,
    ) -> Any:
        """
        request http function
        :param method: str, request method, get, post, put, delete
        :param url: str, request url
        :param headers: dict, request headers
        :param body: dict, body
        :param timeout: int, request timeout
        :param max_retries: int, max retry attempts (0 means single attempt with no retries)
        :param retry_non_idempotent: bool, allow retrying POST/PATCH after ambiguous failures
        :return: json, http response
        """
        if type(_include_status) is not bool:
            raise TypeError("_include_status must be a bool")
        if type(retry_non_idempotent) is not bool:
            raise TypeError("retry_non_idempotent must be a bool")
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError("max_retries must be a non-negative integer")
        if headers is None:
            headers = {}

        total_attempts = 1 if max_retries == 0 else max_retries
        upper_method = method.upper()
        is_non_idempotent = upper_method in {"POST", "PATCH"}
        terminal_error: RequestError | None = None

        for attempt in range(total_attempts):
            try:
                return self._http_client.request(
                    method=method,
                    url=url,
                    headers=None if headers is None else dict(headers),
                    json_data=body,
                    timeout=timeout,
                    _include_status=_include_status,
                )
            except RequestFailedError as e:
                msg = str(e)
                status_code = getattr(e, "status_code", None)
                if status_code in (404, 410):
                    terminal_error = RequestError(
                        self.exchange_name,
                        detail=(f"endpoint gone/not found: {self._sanitize_url_for_log(url)}"),
                    )
                    break
                is_timeout = "timeout" in msg.lower()
                can_retry = attempt < total_attempts - 1 and (
                    not is_non_idempotent or retry_non_idempotent or not is_timeout
                )
                if can_retry:
                    self.logger.warning(
                        f"Retry {attempt + 1}/{total_attempts} for "
                        f"{self._sanitize_url_for_log(url)}: {sanitize_text(e)}"
                    )
                    self._retry_backoff(attempt, e)
                    continue
                if is_timeout:
                    self.handle_timeout_exception(url, method, body, timeout, e)
                else:
                    self.handle_request_exception(url, method, body, e)
            except Exception as e:
                from bt_api_base.exceptions import RateLimitError

                can_retry = attempt < total_attempts - 1 and (
                    not is_non_idempotent
                    or retry_non_idempotent
                    or isinstance(e, RateLimitError)
                )
                if can_retry:
                    self.logger.warning(
                        f"Retry {attempt + 1}/{total_attempts} unexpected error for "
                        f"{self._sanitize_url_for_log(url)}: {sanitize_text(e)}"
                    )
                    self._retry_backoff(attempt, e)
                    continue
                self.handle_request_exception(url, method, body, e)
        if terminal_error is not None:
            raise terminal_error from None

    def disconnect(self) -> None:
        """disconnect method"""
        self._http_client.close()
        self.close()
        ConnectionMixin.disconnect(self)

    def cancel_all(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        cancel all order
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def cancel_order(
        self, symbol: Any, order_id: Any, extra_data: Any = None, **kwargs: Any
    ) -> Any:
        """
        cancel order by order_id
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param order_id: order_id, default is None, can be a string passed by user
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_cancel_order(
        self, symbol: Any, order_id: Any, extra_data: Any = None, **kwargs: Any
    ) -> Any:
        """
        cancel order by order_id using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param order_id: order_id, default is None, can be a string passed by user
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_account(self, symbol: Any = "ALL", extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get account info
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_account(self, symbol: Any = "ALL", extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get account info using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_balance(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get balance by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_balance(self, symbol: Any = None, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get balance by symbol using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_clear_price(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get clear price by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_clear_price(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get clear price by symbol using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_deals(
        self,
        symbol: Any,
        count: int = 100,
        start_time: Any = None,
        end_time: Any = None,
        extra_data: Any = None,
        **kwargs: Any,
    ) -> Any:
        """
        get trade history by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param count: default 100, the maximum amount of trade history can be got once
        :param start_time: default None, start time of trade history
        :param end_time: default None, end time of trade history
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_deals(
        self,
        symbol: Any,
        count: int = 100,
        start_time: Any = None,
        end_time: Any = None,
        extra_data: Any = None,
        **kwargs: Any,
    ) -> Any:
        """
        get trade history by symbol using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param count: default 100, the maximum amount of trade history can be got once
        :param start_time: default None, start time of trade history
        :param end_time: default None, end time of trade history
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_depth(self, symbol: str, count: int = 20, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get order_book_data by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param count: default 20, the maximum number of order book level
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_depth(
        self, symbol: Any, count: int = 20, extra_data: Any = None, **kwargs: Any
    ) -> Any:
        """
        get order_book_data by symbol using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param count: default 20, the maximum number of order book level
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_funding_rate(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get funding rate by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_funding_rate(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get funding rate by symbol using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_kline(
        self,
        symbol: str,
        period: str,
        count: int = 20,
        extra_data: Any = None,
        **kwargs: Any,
    ) -> Any:
        """
        get kline or bars by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param period: str, the period of the bar, e.g. "1m"
        :param count: default 20, the maximum number of order book level
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_kline(
        self,
        symbol: Any,
        period: Any,
        count: int = 20,
        extra_data: Any = None,
        **kwargs: Any,
    ) -> Any:
        """
        get kline or bars by symbol using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param period: str, the period of the bar, e.g. "1m"
        :param count: default 20, the maximum number of order book level
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_open_orders(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get open orders by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_open_orders(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get open orders by symbol using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_tick(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get tick price by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_tick(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get tick price by symbol using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def make_order(
        self,
        symbol: str,
        volume: float,
        price: float,
        order_type: str,
        offset: str = "open",
        post_only: bool = False,
        client_order_id: str | None = None,
        extra_data: Any = None,
        **kwargs: Any,
    ) -> Any:
        """
        make order by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param volume: the order volume
        :param price: the order price
        :param order_type: the order type
        :param offset: the order offset
        :param post_only: post_only flag, default is False
        :param client_order_id: the client_order_id, defined by user
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_make_order(
        self,
        symbol: Any,
        volume: Any,
        price: Any,
        order_type: Any,
        offset: str = "open",
        post_only: bool = False,
        client_order_id: Any = None,
        extra_data: Any = None,
        **kwargs: Any,
    ) -> Any:
        """
        make order by symbol
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param volume: the order volume
        :param price: the order price
        :param order_type: the order type
        :param offset: the order offset
        :param post_only: post_only flag, default is False
        :param client_order_id: the client_order_id, defined by user
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def query_order(self, symbol: Any, order_id: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        query order by order_id
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param order_id: order_id, default is None, can be a string passed by user
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_query_order(
        self, symbol: Any, order_id: Any, extra_data: Any = None, **kwargs: Any
    ) -> Any:
        """
        query order by order_id using async
        :param symbol: default None, get all the currency, can be string, e.g. "BTC-USDT".
        :param order_id: order_id, default is None, can be a string passed by user
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def get_mark_price(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get mark price from okx
        :param symbol: symbol name, eg: BTC-USDT.
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: None
        """
        raise NotImplementedError

    def async_get_mark_price(self, symbol: Any, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get mark price from okx using async, it is not blocked and push data to data_queue
        :param symbol: symbol name, eg: BTC-USDT.
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: None
        """
        raise NotImplementedError

    def get_position(self, symbol: str | None = None, extra_data: Any = None, **kwargs: Any) -> Any:
        """
        get position info by symbol (futures/options)
        :param symbol: default None, get all positions.
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError

    def async_get_position(
        self, symbol: str | None = None, extra_data: Any = None, **kwargs: Any
    ) -> Any:
        """
        get position info by symbol using async
        :param symbol: default None, get all positions.
        :param extra_data: extra_data, default is None, can be a dict passed by user
        :param kwargs: pass key-worded, variable-length arguments.
        :return: RequestData
        """
        raise NotImplementedError
