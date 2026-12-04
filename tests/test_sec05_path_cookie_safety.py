"""Regression tests for SEC-05: path traversal prevention in config readers & CRLF/semicolon cookie injection defense."""

from __future__ import annotations

from pathlib import Path

import pytest

from bt_api_base.config_loader import get_exchange_config_path
from bt_api_base.feeds.http_client import HttpClient
from bt_api_base.functions.utils import read_yaml_file


@pytest.mark.parametrize(
    "bad_name",
    [
        "../pyproject.toml",
        "../../etc/passwd",
        "/etc/passwd",
        "sub/okx.yaml",
        "sub\\okx.yaml",
        "okx.yaml\x00.txt",
        "..",
        ".",
        "",
    ],
)
def test_sec05_get_exchange_config_path_rejects_traversal(bad_name: str) -> None:
    with pytest.raises(ValueError, match="Invalid config filename"):
        get_exchange_config_path(bad_name)


def test_sec05_get_exchange_config_path_allows_clean_filename() -> None:
    path = get_exchange_config_path("okx.yaml")
    assert path.name == "okx.yaml"


@pytest.mark.parametrize(
    "bad_name",
    [
        "../secret.yaml",
        "../../pyproject.toml",
        "/etc/passwd",
        "nested\\evil.yaml",
        "ok.yaml\x00",
        "",
    ],
)
def test_sec05_read_yaml_file_rejects_traversal(tmp_path: Path, bad_name: str) -> None:
    (tmp_path / "configs").mkdir()
    (tmp_path / "secret.yaml").write_text("leaked: true\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid YAML file_name"):
        read_yaml_file(bad_name, data_root=tmp_path)


def test_sec05_read_yaml_file_reads_confined_config(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "configs"
    cfg_dir.mkdir()
    (cfg_dir / "venue.yaml").write_text("id: okx\n", encoding="utf-8")
    assert read_yaml_file("venue.yaml", data_root=tmp_path) == {"id": "okx"}


@pytest.mark.parametrize(
    "bad_cookies",
    [
        {"sid": "val\r\nX-Injected: pwned"},
        {"sid": "val\nInjected: 1"},
        {"sid": "val; admin=true"},
        {"sid\r\nBad": "val"},
        {"sid;evil": "val"},
        {"sid=evil": "val"},
        {"": "val"},
        {"sid": "val\x00null"},
    ],
)
def test_sec05_http_client_rejects_cookie_injection(bad_cookies: dict[str, str]) -> None:
    client = HttpClient(venue="TEST")
    try:
        with pytest.raises(ValueError, match="Invalid cookie"):
            client.request("GET", "https://example.invalid/api", cookies=bad_cookies)
    finally:
        client.close()


@pytest.mark.asyncio
async def test_sec05_async_http_client_rejects_cookie_injection() -> None:
    client = HttpClient(venue="TEST")
    try:
        with pytest.raises(ValueError, match="Invalid cookie"):
            await client.async_request(
                "GET",
                "https://example.invalid/api",
                cookies={"sid": "abc\r\nX-Injected: 1"},
            )
    finally:
        await client.aclose()
