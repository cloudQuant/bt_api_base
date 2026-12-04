"""Regression tests for OCR-10: cache isolation/nonpositive TTL and credential salt cache bounds."""

from __future__ import annotations

import base64
import hashlib
import hmac
import sys
from unittest.mock import patch

import pytest

import bt_api_base.security as security_module
from bt_api_base.cache import ExchangeInfoCache, SimpleCache
from bt_api_base.security import SecureCredentialManager, load_credentials_from_env_file


def test_ocr10_simple_cache_nonpositive_ttl_does_not_evict_live_entries() -> None:
    cache = SimpleCache(max_size=2)
    cache.set("k1", "v1", ttl=60.0)
    cache.set("k2", "v2", ttl=60.0)

    # Setting a zero/negative TTL entry must not evict live keys or persist an entry.
    cache.set("ephemeral", "gone", ttl=0.0)
    cache.set("negative", "gone", ttl=-5.0)
    assert cache.get("ephemeral") is None
    assert cache.get("negative") is None
    assert cache.get("k1") == "v1"
    assert cache.get("k2") == "v2"

    # Setting ttl=0 on an existing key invalidates it immediately.
    cache.set("k1", "updated", ttl=0.0)
    assert cache.get("k1") is None


def test_ocr10_exchange_info_cache_returns_defensive_copies() -> None:
    cache = ExchangeInfoCache()
    source_pairs = ["BTCUSDT", "ETHUSDT"]
    cache.set_trading_pairs("BINANCE", source_pairs)
    source_pairs.append("SOLUSDT")

    fetched_pairs = cache.get_trading_pairs("BINANCE")
    assert fetched_pairs == ["BTCUSDT", "ETHUSDT"]
    assert fetched_pairs is not None
    fetched_pairs.clear()
    assert cache.get_trading_pairs("BINANCE") == ["BTCUSDT", "ETHUSDT"]

    source_info = {"filters": [{"filterType": "LOT_SIZE", "minQty": "0.001"}]}
    cache.set_exchange_info("BINANCE", "BTCUSDT", source_info)
    source_info["filters"][0]["minQty"] = "999"

    fetched_info = cache.get_exchange_info("BINANCE", "BTCUSDT")
    assert fetched_info == {"filters": [{"filterType": "LOT_SIZE", "minQty": "0.001"}]}
    assert fetched_info is not None
    fetched_info["filters"][0]["minQty"] = "0"
    assert cache.get_exchange_info("BINANCE", "BTCUSDT") == {
        "filters": [{"filterType": "LOT_SIZE", "minQty": "0.001"}]
    }


def test_ocr10_secure_credential_manager_Rejects_forged_salts_and_bounds_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _HmacCipher:
        def __init__(self, key: bytes) -> None:
            self._key = key

        def encrypt(self, data: bytes) -> bytes:
            return hmac.new(self._key, data, hashlib.sha256).digest() + data

        def decrypt(self, token: bytes) -> bytes:
            if len(token) < 32:
                raise security_module.InvalidToken("short")
            tag, payload = token[:32], token[32:]
            expected = hmac.new(self._key, payload, hashlib.sha256).digest()
            if not hmac.compare_digest(tag, expected):
                raise security_module.InvalidToken("invalid signature")
            return payload

    def _fast_cipher(password: str, salt: bytes | None = None):
        actual_salt = salt if salt is not None else b"0123456789abcdef"
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), actual_salt, 10)
        return _HmacCipher(derived), actual_salt

    monkeypatch.setattr(security_module, "CRYPTO_AVAILABLE", True)
    monkeypatch.setattr(
        SecureCredentialManager, "_create_cipher", staticmethod(_fast_cipher)
    )

    reader = SecureCredentialManager("master-secret", salt=b"base-salt-000000")
    assert len(reader._derived_ciphers) == 1

    # 100 forged tokens with random salts must NOT be cached before authentication succeeds.
    for i in range(100):
        forged_salt = base64.urlsafe_b64encode(f"forged-salt-{i:04d}".encode()).decode("ascii")
        forged_body = base64.urlsafe_b64encode(b"x" * 48).decode("ascii")
        with pytest.raises(security_module.InvalidToken):
            reader.decrypt_credential(f"btenc:v1:{forged_salt}:{forged_body}")
    assert len(reader._derived_ciphers) == 1

    # Authentic tokens across 80 distinct salts remain bounded by _MAX_DERIVED_CIPHERS.
    for i in range(80):
        salt_i = f"valid-salt-{i:05d}".encode()
        writer = SecureCredentialManager("master-secret", salt=salt_i)
        token = writer.encrypt_credential(f"sec-{i}")
        assert reader.decrypt_credential(token) == f"sec-{i}"

    assert len(reader._derived_ciphers) <= security_module._MAX_DERIVED_CIPHERS
    assert reader._salt in reader._derived_ciphers


def test_ocr10_load_credentials_from_env_file_fallback_preserves_inner_quotes_and_export(
    tmp_path,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "export API_KEY='quoted_key'\n"
        'PASS_WITH_QUOTE="ab\'cd"\n'
        "UNQUOTED_QUOTE=pa'ss\"\n",
        encoding="utf-8",
    )
    with patch.dict(sys.modules, {"dotenv": None}):
        parsed = load_credentials_from_env_file(env_file)

    assert parsed == {
        "API_KEY": "quoted_key",
        "PASS_WITH_QUOTE": "ab'cd",
        "UNQUOTED_QUOTE": "pa'ss\"",
    }
