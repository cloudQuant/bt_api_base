"""Tests for utils/time.py."""

from __future__ import annotations

from bt_api_base.utils.time import convert_utc_timestamp


class TestConvertUtcTimestamp:
    """Tests for convert_utc_timestamp function."""

    def test_convert_millisecond_timestamp(self):
        """Test converting millisecond timestamp."""
        # 2024-01-01 00:00:00 UTC in milliseconds
        result = convert_utc_timestamp(1704067200000)
        assert result is not None
        assert result.year == 2024

    def test_convert_second_timestamp(self):
        """Test converting second timestamp."""
        # 2024-01-01 00:00:00 UTC in seconds
        result = convert_utc_timestamp(1704067200)
        assert result is not None
        assert result.year == 2024

    def test_convert_string_timestamp(self):
        """Test converting string timestamp."""
        result = convert_utc_timestamp("1704067200000")
        assert result is not None
        assert result.year == 2024

    def test_convert_none_returns_none(self):
        """Test that None input returns None."""
        assert convert_utc_timestamp(None) is None

    def test_convert_invalid_string_returns_none(self):
        """Test that invalid string returns None."""
        assert convert_utc_timestamp("invalid") is None
        assert convert_utc_timestamp("") is None
        assert convert_utc_timestamp(True) is None
        assert convert_utc_timestamp(float("nan")) is None
        assert convert_utc_timestamp(float("inf")) is None

    def test_convert_float_string_and_micro_nano_timestamps(self):
        """BUG-04: support float strings, microseconds, nanoseconds without utcfromtimestamp."""
        assert convert_utc_timestamp("1704067200.5") == convert_utc_timestamp(1704067200)
        assert convert_utc_timestamp(1704067200_000_000) == convert_utc_timestamp(1704067200)
        assert convert_utc_timestamp(1704067200_000_000_000) == convert_utc_timestamp(1704067200)

    def test_websocket_get_timestamp_uses_utc_not_host_timezone(self):
        """BUG-04: MyWebsocketApp.get_timestamp parses ISO-8601 Z as UTC epoch milliseconds."""
        from bt_api_base.feeds.my_websocket_app import MyWebsocketApp

        app = MyWebsocketApp(wss_url="wss://example.invalid/ws")
        assert app.get_timestamp("2024-01-01T00:00:00.123000Z") == 1704067200123
        assert app.get_timestamp("2024-01-01T00:00:00Z") == 1704067200000
