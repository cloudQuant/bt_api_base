"""Module-level docstring."""
from __future__ import annotations

import sys
from unittest.mock import patch

import pytest

import bt_api_base.security as security_module
from bt_api_base.security import (
    SecureCredentialManager,
    create_env_template,
    load_credentials_from_env_file,
)


class _FakeCipher:
    def encrypt(self, data: bytes) -> bytes:
        """encrypt method"""
        return b"enc:" + data

    def decrypt(self, data: bytes) -> bytes:
        """decrypt method"""
        assert data.startswith(b"enc:")
        return data[4:]


def test_encrypt_and_decrypt_passthrough_without_cipher() -> None:
    """test_encrypt_and_decrypt_passthrough_without_cipher function"""
    manager = SecureCredentialManager()

    encrypted = manager.encrypt_credential("secret-value")
    decrypted = manager.decrypt_credential(encrypted)

    assert encrypted == "secret-value"
    assert decrypted == "secret-value"


def test_encrypt_and_decrypt_with_cipher() -> None:
    """test_encrypt_and_decrypt_with_cipher function"""
    manager = SecureCredentialManager()
    manager._cipher = _FakeCipher()

    encrypted = manager.encrypt_credential("secret-value")
    decrypted = manager.decrypt_credential(encrypted)

    assert encrypted != "secret-value"
    assert decrypted == "secret-value"


def test_init_with_encryption_key_creates_real_cipher_and_roundtrip() -> None:
    """test_init_with_encryption_key_creates_real_cipher_and_roundtrip function"""
    if not security_module.CRYPTO_AVAILABLE:
        pytest.skip("cryptography unavailable")

    manager = SecureCredentialManager("strong-password")

    encrypted = manager.encrypt_credential("secret-value")
    decrypted = manager.decrypt_credential(encrypted)

    assert manager._cipher is not None
    assert manager._salt is not None
    assert encrypted != "secret-value"
    assert decrypted == "secret-value"


def test_init_with_encryption_key_without_crypto_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """test_init_with_encryption_key_without_crypto_raises function"""
    monkeypatch.setattr(security_module, "CRYPTO_AVAILABLE", False)

    with pytest.raises(ImportError, match="cryptography package required"):
        SecureCredentialManager("strong-password")


def test_load_from_env_returns_value_and_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """test_load_from_env_returns_value_and_default function"""
    monkeypatch.setenv("BT_API_PY_TEST_KEY", "configured")

    assert SecureCredentialManager.load_from_env("BT_API_PY_TEST_KEY") == "configured"
    assert SecureCredentialManager.load_from_env("BT_API_PY_MISSING_KEY", "fallback") == "fallback"


@pytest.mark.parametrize(
    ("api_key", "min_length", "expected"),
    [
        (None, 16, False),
        ("", 16, False),
        ("short", 16, False),
        ("your_token_here", 8, False),
        (" example ", 4, False),
        ("abcd1234efgh5678", 16, True),
    ],
)
def test_validate_api_key_cases(api_key: str | None, min_length: int, expected: bool) -> None:
    """test_validate_api_key_cases function"""
    assert SecureCredentialManager.validate_api_key(api_key, min_length=min_length) is expected


def test_mask_credential_formats_visible_segments() -> None:
    """test_mask_credential_formats_visible_segments function"""
    assert (
        SecureCredentialManager.mask_credential("abcd1234wxyz", visible_chars=4) == "abcd****wxyz"
    )
    assert SecureCredentialManager.mask_credential("abcd1234", visible_chars=0) == "********"


@pytest.mark.parametrize(
    ("exchange", "env_values", "expected"),
    [
        (
            "BINANCE",
            {
                "BINANCE_API_KEY": "binance-key",
                "BINANCE_SECRET": "binance-secret",
                "BINANCE_TESTNET": "true",
            },
            {"api_key": "binance-key", "secret": "binance-secret", "testnet": True},
        ),
        (
            "OKX",
            {
                "OKX_API_KEY": "okx-key",
                "OKX_SECRET": "okx-secret",
                "OKX_PASSPHRASE": "okx-pass",
                "OKX_TESTNET": "false",
            },
            {
                "api_key": "okx-key",
                "secret": "okx-secret",
                "passphrase": "okx-pass",
                "testnet": False,
            },
        ),
        (
            "CTP",
            {
                "CTP_BROKER_ID": "9999",
                "CTP_USER_ID": "user",
                "CTP_PASSWORD": "pass",
                "CTP_MD_FRONT": "md-front",
                "CTP_TD_FRONT": "td-front",
            },
            {
                "broker_id": "9999",
                "user_id": "user",
                "password": "pass",
                "md_front": "md-front",
                "td_front": "td-front",
            },
        ),
        (
            "IB",
            {
                "IB_ACCOUNT_ID": "acct",
                "IB_USERNAME": "user",
                "IB_PASSWORD": "pass",
            },
            {"account_id": "acct", "username": "user", "password": "pass"},
        ),
        ("UNKNOWN", {}, {}),
    ],
)
def test_get_exchange_credentials_plaintext_branches(
    exchange: str,
    env_values: dict[str, str],
    expected: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_get_exchange_credentials_plaintext_branches function"""
    manager = SecureCredentialManager()
    monkeypatch.setattr(
        manager, "load_from_env", lambda key, default=None: env_values.get(key, default)
    )

    assert manager.get_exchange_credentials(exchange) == expected


def test_get_exchange_credentials_decrypts_string_fields_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_get_exchange_credentials_decrypts_string_fields_only function"""
    manager = SecureCredentialManager()
    manager._cipher = object()
    env_values = {
        "OKX_API_KEY": "enc-key",
        "OKX_SECRET": "enc-secret",
        "OKX_PASSPHRASE": "enc-pass",
        "OKX_TESTNET": "true",
    }

    monkeypatch.setattr(
        manager, "load_from_env", lambda key, default=None: env_values.get(key, default)
    )
    monkeypatch.setattr(manager, "decrypt_credential", lambda value: f"decrypted:{value}")

    credentials = manager.get_exchange_credentials("OKX", encrypted=True)

    assert credentials == {
        "api_key": "decrypted:enc-key",
        "secret": "decrypted:enc-secret",
        "passphrase": "decrypted:enc-pass",
        "testnet": True,
    }


def test_load_credentials_from_env_file_missing_file_returns_empty(tmp_path) -> None:
    """test_load_credentials_from_env_file_missing_file_returns_empty function"""
    missing_file = tmp_path / "missing.env"

    assert load_credentials_from_env_file(missing_file) == {}


def test_load_credentials_from_env_file_manual_parse(tmp_path) -> None:
    """test_load_credentials_from_env_file_manual_parse function"""
    env_file = tmp_path / ".env"
    env_file.write_text('FOO=bar\nQUOTED=" spaced value "\n#IGNORED=1\n', encoding="utf-8")

    with patch.dict(sys.modules, {"dotenv":
        None}):
        credentials = load_credentials_from_env_file(env_file)

    assert credentials == {"FOO": "bar", "QUOTED": " spaced value "}


def test_create_env_template_writes_expected_content(tmp_path) -> None:
    """test_create_env_template_writes_expected_content function"""
    env_template = tmp_path / ".env.example"

    create_env_template(env_template)

    content = env_template.read_text(encoding="utf-8")
    assert "BINANCE_API_KEY=your_binance_api_key_here" in content
    assert "ENCRYPTION_KEY=your_encryption_key_here" in content


def test_cross_instance_salted_encryption_roundtrip_and_tamper_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEC-01: credentials encrypted by one instance must decrypt in a fresh instance."""
    import hashlib
    import hmac

    class _SaltedMacCipher:
        def __init__(self, key: bytes) -> None:
            self._key = key

        def encrypt(self, data: bytes) -> bytes:
            tag = hmac.new(self._key, data, hashlib.sha256).digest()
            return tag + data

        def decrypt(self, token: bytes) -> bytes:
            if len(token) < 32:
                raise security_module.InvalidToken("short token")
            tag, payload = token[:32], token[32:]
            expected = hmac.new(self._key, payload, hashlib.sha256).digest()
            if not hmac.compare_digest(tag, expected):
                raise security_module.InvalidToken("bad key or corrupted token")
            return payload

    def _fake_create_cipher(password: str, salt: bytes | None = None):
        actual_salt = salt if salt is not None else b"0123456789abcdef"
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), actual_salt, 1000)
        return _SaltedMacCipher(derived), actual_salt

    monkeypatch.setattr(security_module, "CRYPTO_AVAILABLE", True)
    monkeypatch.setattr(
        SecureCredentialManager, "_create_cipher", staticmethod(_fake_create_cipher)
    )

    writer = SecureCredentialManager("correct-horse-battery-staple", salt=b"fedcba9876543210")
    ciphertext = writer.encrypt_credential("live-exchange-secret")
    assert ciphertext.startswith("btenc:v1:")

    reader = SecureCredentialManager("correct-horse-battery-staple", salt=b"abcdef0123456789")
    assert reader.decrypt_credential(ciphertext) == "live-exchange-secret"

    env_values = {
        "BINANCE_API_KEY": writer.encrypt_credential("bn-key-123"),
        "BINANCE_SECRET": ciphertext,
        "BINANCE_TESTNET": "true",
    }
    monkeypatch.setattr(
        reader, "load_from_env", lambda key, default=None: env_values.get(key, default)
    )
    assert reader.get_exchange_credentials("BINANCE", encrypted=True) == {
        "api_key": "bn-key-123",
        "secret": "live-exchange-secret",
        "testnet": True,
    }

    wrong_reader = SecureCredentialManager("wrong-password", salt=b"1111222233334444")
    with pytest.raises(security_module.InvalidToken):
        wrong_reader.decrypt_credential(ciphertext)

    keyless = SecureCredentialManager()
    with pytest.raises(ValueError, match="encryption_key is required"):
        keyless.decrypt_credential(ciphertext)


def test_require_encryption_rejects_missing_key_and_plaintext_warns() -> None:
    """SEC-01: require_encryption enforces key presence; default mode warns on plaintext."""
    with pytest.raises(ValueError, match="encryption_key is required"):
        SecureCredentialManager(require_encryption=True)

    manager = SecureCredentialManager()
    with pytest.warns(UserWarning, match="plaintext"):
        assert manager.encrypt_credential("raw-secret") == "raw-secret"

