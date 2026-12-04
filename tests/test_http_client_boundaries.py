"""Regression tests for BUG-06: HttpClient header immutability and non-dict error JSON handling."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from bt_api_base.error import ServerError, UnifiedAuthError
from bt_api_base.exceptions import RequestFailedError
from bt_api_base.feeds.http_client import HttpClient


def test_bug06_sync_and_async_request_do_not_mutate_caller_headers() -> None:
    seen_cookie_headers: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_cookie_headers.append(request.headers.get("Cookie"))
        return httpx.Response(200, json={"ok": True})

    client = HttpClient(venue="TEST")
    client._sync_client.close()
    client._sync_client = httpx.Client(transport=httpx.MockTransport(handler))
    client._async_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    caller_headers = {"X-Custom": "value"}
    snapshot = dict(caller_headers)

    try:
        assert client.request(
            "GET",
            "https://example.invalid/ping",
            headers=caller_headers,
            cookies={"sid": "c1"},
        ) == {"ok": True}
        assert caller_headers == snapshot

        assert asyncio.run(
            client.async_request(
                "GET",
                "https://example.invalid/ping",
                headers=caller_headers,
                cookies={"sid": "c2"},
            )
        ) == {"ok": True}
        assert caller_headers == snapshot
    finally:
        asyncio.run(client.aclose())

    assert seen_cookie_headers == ["sid=c1", "sid=c2"]


@pytest.mark.parametrize(
    ("status_code", "payload", "expected_exc"),
    [
        (404, [{"msg": "route missing"}], RequestFailedError),
        (404, "not found scalar", RequestFailedError),
        (401, ["unauthorized"], UnifiedAuthError),
        (502, ["bad gateway"], ServerError),
    ],
)
def test_bug06_handle_error_accepts_non_dict_json_payloads(
    status_code: int, payload: object, expected_exc: type[Exception]
) -> None:
    client = HttpClient(venue="TEST")
    try:
        req = httpx.Request("GET", "https://example.invalid/err")
        resp = httpx.Response(status_code, request=req, json=payload)
        err = client._handle_error(resp)
        assert isinstance(err, expected_exc)
    finally:
        client.close()
