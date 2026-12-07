"""签名与配置的单元测试（HMAC-SHA256、顺序无关、缺配置报错）。"""
from __future__ import annotations

import pytest

from app.config import ConfigError, load_settings
from app.signature import (
    canonical_string,
    check_freshness,
    hmac_hex_length,
    make_nonce,
    sign_params,
    verify_params,
)


def test_canonical_is_order_insensitive() -> None:
    a = canonical_string({"b": 2, "a": 1, "c": None, "d": ""})
    b = canonical_string({"a": 1, "b": 2})
    assert a == b == "a=1&b=2"


def test_signature_is_stable_and_hex64() -> None:
    sig = sign_params({"a": 1, "b": "中文值"}, "secret-x")
    assert sig == sign_params({"b": "中文值", "a": 1}, "secret-x")
    assert len(sig) == hmac_hex_length() == 64
    assert sig == sig.lower()


def test_verify_rejects_tampering() -> None:
    params = {"requestNo": "REQ1", "amount": 100, "timestamp": "1700000000", "nonce": "abc"}
    sig = sign_params(params, "secret-x")
    assert verify_params(params, "secret-x", sig)
    assert not verify_params({**params, "amount": 101}, "secret-x", sig)
    assert not verify_params(params, "wrong-secret", sig)
    assert not verify_params(params, "secret-x", "")


def test_nonce_is_random_hex() -> None:
    a, b = make_nonce(), make_nonce()
    assert a != b
    assert len(a) == 32
    int(a, 16)  # 合法十六进制


def test_freshness_window() -> None:
    assert check_freshness("1700000000", 300, now=1700000100)
    assert not check_freshness("1700000000", 300, now=1700000500)
    assert not check_freshness("not-a-number", 300)


def test_config_requires_secrets() -> None:
    with pytest.raises(ConfigError) as exc:
        load_settings({"INVOICE_PROVIDER_BASE_URL": "http://stub", "INVOICE_DATABASE_URL": "sqlite://"})
    assert "INVOICE_APP_KEY" in str(exc.value)

    settings = load_settings(
        {
            "INVOICE_APP_KEY": "k",
            "INVOICE_APP_SECRET": "s",
            "INVOICE_PROVIDER_BASE_URL": "http://stub/",
            "INVOICE_DATABASE_URL": "sqlite://",
            "INVOICE_LOG_RETENTION_DAYS": "180",
        }
    )
    assert settings.provider_base_url == "http://stub"
    assert settings.log_retention_days == 180
