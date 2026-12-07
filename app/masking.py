"""日志脱敏：购方税号中间位打码，其余敏感键按名脱敏。

税号长度不定，规则是「前 4 位 + 后 4 位可见，中间全部替换为 *」；
长度不超过 8 时整体打码，避免露出过多字符。
嵌套结构按 key 名递归处理，避免漏掉 items[].buyerTaxNo 这类深层字段。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

#: 需要脱敏的字段名（大小写与下划线不敏感）。
SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "taxno",
        "tax_no",
        "buyertaxno",
        "buyer_tax_no",
        "sellertaxno",
        "seller_tax_no",
        "appsecret",
        "app_secret",
        "secret",
        "sign",
        "token",
        "password",
    }
)

TAX_NO_KEYS: frozenset[str] = frozenset({"taxno", "tax_no", "buyertaxno", "buyer_tax_no", "sellertaxno", "seller_tax_no"})

MASK = "*"


def _normalize(key: str) -> str:
    return key.replace("-", "_").lower()


def is_tax_key(key: str) -> bool:
    return _normalize(key) in TAX_NO_KEYS


def is_sensitive_key(key: str) -> bool:
    return _normalize(key) in SENSITIVE_KEYS


def mask_tax_no(value: str | None) -> str | None:
    """保留前 4 后 4，中间统一打码；不足 9 位整体打码。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return text
    if len(text) <= 8:
        return MASK * len(text)
    keep = 4
    return text[:keep] + MASK * (len(text) - keep * 2) + text[-keep:]


def _mask_sign(value: str) -> str:
    text = str(value)
    if len(text) <= 8:
        return MASK * len(text)
    return text[:4] + MASK * 8 + text[-4:]


def redact(value: Any) -> Any:
    """递归脱敏；不修改入参。"""
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if is_tax_key(name):
                out[name] = mask_tax_no(item if isinstance(item, str) else None)
            elif _normalize(name) == "sign" and isinstance(item, str):
                out[name] = _mask_sign(item)
            elif is_sensitive_key(name):
                out[name] = "***"
            else:
                out[name] = redact(item)
        return out
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [redact(item) for item in value]
    return value
