"""请求签名：HMAC-SHA256 over 排序后的参数 + timestamp + nonce。

与服务商约定（README「签名算法」一节同步说明）：

1. 取业务参数，丢弃空值（None 与空串）与 sign 字段本身；
2. 追加 timestamp、nonce（十进制秒级时间戳、32 位以内随机串）；
3. 按参数名 ASCII 升序排序，按 URL 编码拼接成 k=v&k=v；
4. sign = hex(HMAC_SHA256(app_secret, canonical))，小写十六进制。

appKey 参与请求头传递、不参与签名字串；appSecret 只用于本地计算与桩侧校验，
不出现在任何请求体、日志或响应里。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections.abc import Iterable, Mapping
from urllib.parse import quote_plus

#: 不参与签名的字段（sign 自身、以及只用于标识调用方的 appKey）。
EXCLUDED_KEYS: frozenset[str] = frozenset({"sign", "appKey"})

NONCE_BYTES = 16


class SignatureError(ValueError):
    """签名串非法或签名不匹配。"""


def make_nonce() -> str:
    """32 位十六进制随机串，不含时间信息，避免可预测。"""
    return secrets.token_hex(NONCE_BYTES)


def make_timestamp(now: float | None = None) -> str:
    """秒级时间戳字符串。"""
    return str(int(now if now is not None else time.time()))


def canonical_string(params: Mapping[str, object]) -> str:
    """生成待签名串。

    空值丢弃，键按 ASCII 升序排序，值做 URL 编码，避免 a=1&b=2 与
    b=2&a=1 得到不同签名这类歧义。
    """
    items: list[tuple[str, str]] = []
    for key, value in params.items():
        if key in EXCLUDED_KEYS:
            continue
        if value is None:
            continue
        text = str(value)
        if text == "":
            continue
        items.append((key, text))
    items.sort(key=lambda kv: kv[0])
    return "&".join(f"{quote_plus(k)}={quote_plus(v)}" for k, v in items)


def sign_params(params: Mapping[str, object], app_secret: str) -> str:
    """返回小写十六进制签名。"""
    if not app_secret:
        raise SignatureError("appSecret 为空，无法签名")
    payload = canonical_string(params).encode("utf-8")
    return hmac.new(app_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_params(params: Mapping[str, object], app_secret: str, provided: str) -> bool:
    """常量时间比较，避免时序侧信道；缺签名直接 False。"""
    if not provided:
        return False
    expected = sign_params(params, app_secret)
    return hmac.compare_digest(expected, provided.strip().lower())


def signed_headers(app_key: str) -> dict[str, str]:
    """请求头：appKey 走头部，避免与业务字段混在一起被改写。"""
    return {"X-Invoice-App-Key": app_key, "Content-Type": "application/json"}


def build_signed_request(
    business: Mapping[str, object],
    app_key: str,
    app_secret: str,
    *,
    timestamp: str | None = None,
    nonce: str | None = None,
) -> tuple[dict[str, object], dict[str, str]]:
    """组装带 timestamp/nonce/sign 的请求体与请求头。"""
    ts = timestamp or make_timestamp()
    nc = nonce or make_nonce()
    merged: dict[str, object] = dict(business)
    merged["timestamp"] = ts
    merged["nonce"] = nc
    merged["sign"] = sign_params(merged, app_secret)
    return merged, signed_headers(app_key)


def check_freshness(timestamp: str, skew_seconds: int, now: float | None = None) -> bool:
    """时间戳必须在 skew_seconds 窗口内，防重放第一层。"""
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    current = int(now if now is not None else time.time())
    return abs(current - ts) <= int(skew_seconds)


def hmac_hex_length() -> int:
    """签名长度（供文档与断言使用，不直接写死常量）。"""
    return len(hmac.new(b"k", b"m", hashlib.sha256).hexdigest())


def assert_no_secret_leak(payload: Iterable[str], secret: str) -> None:
    """开发期自检：任何出站内容都不得包含 appSecret。"""
    if not secret:
        return
    for chunk in payload:
        if secret in chunk:
            raise SignatureError("出站内容命中 appSecret，已中止发送")
