"""HTTP 重试（429/Retry-After）与幂等保护测试（BUG-02）。"""

from __future__ import annotations

import pytest

import bt_api_base.feeds.feed as feed_module
from bt_api_base.error import UnifiedRateLimitError
from bt_api_base.exceptions import RequestFailedError, RequestTimeoutError
from bt_api_base.feeds.feed import Feed


def test_http_client_429_sets_retry_after() -> None:
    """429 响应应读取 Retry-After 头并设置到 UnifiedRateLimitError.retry_after。"""
    from bt_api_base.feeds.http_client import HttpClient

    client = HttpClient(venue="TEST")

    class FakeResponse:
        status_code = 429
        headers = {"Retry-After": "2"}

        def json(self):
            return {"code": 429}

    err = client._handle_error(FakeResponse())
    assert isinstance(err, UnifiedRateLimitError)
    assert err.retry_after == 2.0


def test_http_request_uses_retry_after_for_429(monkeypatch) -> None:
    """429 重试应按 Retry-After 等待，而非固定指数退避。"""
    feed = Feed(exchange_name="TEST")
    calls = []
    sleep_args = []

    def fake_request(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            err = UnifiedRateLimitError(venue="TEST", response={"code": 429})
            err.retry_after = 1.5
            raise err
        return {"ok": True}

    monkeypatch.setattr(feed._http_client, "request", fake_request)
    monkeypatch.setattr(feed_module._time, "sleep", lambda s: sleep_args.append(s))

    result = feed.http_request("GET", "https://example.com/api")

    assert result == {"ok": True}
    assert len(calls) == 2  # 第一次 429，第二次成功
    assert sleep_args == [1.5]  # 按 Retry-After 等待


def test_http_request_max_retries_zero_executes_single_attempt() -> None:
    """BUG-02: max_retries=0 must send exactly one request instead of returning None."""
    feed = Feed(exchange_name="TEST")
    calls = []

    def fake_request(**kwargs):
        calls.append(kwargs)
        return {"sent": True}

    feed._http_client.request = fake_request  # type: ignore[method-assign]
    assert feed.http_request("GET", "https://example.invalid/ping", max_retries=0) == {
        "sent": True
    }
    assert len(calls) == 1

    with pytest.raises(ValueError, match="non-negative integer"):
        feed.http_request("GET", "https://example.invalid/ping", max_retries=-1)
    with pytest.raises(ValueError, match="non-negative integer"):
        feed.http_request("GET", "https://example.invalid/ping", max_retries=True)  # type: ignore[arg-type]


def test_http_request_does_not_retry_post_timeout_unless_explicit(monkeypatch) -> None:
    """BUG-02: POST timeout has ambiguous server state and must not auto-retry by default."""
    feed = Feed(exchange_name="TEST")
    monkeypatch.setattr(feed_module._time, "sleep", lambda _s: None)

    calls = 0

    def timeout_request(**_kwargs):
        nonlocal calls
        calls += 1
        raise RequestFailedError(venue="TEST", message="Request timeout: read timed out")

    feed._http_client.request = timeout_request  # type: ignore[method-assign]
    with pytest.raises(RequestTimeoutError):
        feed.http_request("POST", "https://example.invalid/order", body={"qty": 1}, max_retries=3)
    assert calls == 1

    calls = 0
    with pytest.raises(RequestTimeoutError):
        feed.http_request(
            "POST",
            "https://example.invalid/order",
            body={"qty": 1},
            max_retries=3,
            retry_non_idempotent=True,
        )
    assert calls == 3


def test_http_request_does_not_misclassify_404_substring_in_error_text(monkeypatch) -> None:
    """BUG-02: '404' substring in venue code or message must not be treated as HTTP 404."""
    feed = Feed(exchange_name="TEST")
    monkeypatch.setattr(feed_module._time, "sleep", lambda _s: None)
    calls = 0

    def transient_error(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RequestFailedError(
                venue="TEST",
                message="Upstream code -4046 temporarily unavailable",
            )
        return {"ok": True}

    feed._http_client.request = transient_error  # type: ignore[method-assign]
    assert feed.http_request("GET", "https://example.invalid/api", max_retries=2) == {"ok": True}
    assert calls == 2
