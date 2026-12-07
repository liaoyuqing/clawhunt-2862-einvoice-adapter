"""服务商错误码 → 内部统一错误码映射表。

设计要点：

* 映射表是单一事实源，服务商侧任何代码只在这里翻译，调用方只看内部码；
* 未登记的服务商码落到 INVOICE_UNKNOWN，但保留原始 code/message 供排查；
* 每个内部码带 HTTP 状态与是否可重试，供上层决定退避还是直接失败。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class InternalErrorCode(str, Enum):
    """内部统一错误码表。"""

    INVOICE_SIGN_INVALID = "INVOICE_SIGN_INVALID"
    INVOICE_AUTH_FAILED = "INVOICE_AUTH_FAILED"
    INVOICE_TIMESTAMP_EXPIRED = "INVOICE_TIMESTAMP_EXPIRED"
    INVOICE_REPLAY_DETECTED = "INVOICE_REPLAY_DETECTED"
    INVOICE_PARAM_INVALID = "INVOICE_PARAM_INVALID"
    INVOICE_NOT_FOUND = "INVOICE_NOT_FOUND"
    INVOICE_STATE_CONFLICT = "INVOICE_STATE_CONFLICT"
    INVOICE_AMOUNT_MISMATCH = "INVOICE_AMOUNT_MISMATCH"
    INVOICE_TAX_NO_INVALID = "INVOICE_TAX_NO_INVALID"
    INVOICE_SELLER_NOT_REGISTERED = "INVOICE_SELLER_NOT_REGISTERED"
    INVOICE_QUOTA_EXCEEDED = "INVOICE_QUOTA_EXCEEDED"
    INVOICE_RED_FLUSH_FORBIDDEN = "INVOICE_RED_FLUSH_FORBIDDEN"
    INVOICE_DOWNLOAD_NOT_READY = "INVOICE_DOWNLOAD_NOT_READY"
    INVOICE_PROVIDER_BUSY = "INVOICE_PROVIDER_BUSY"
    INVOICE_PROVIDER_UNAVAILABLE = "INVOICE_PROVIDER_UNAVAILABLE"
    INVOICE_UNKNOWN = "INVOICE_UNKNOWN"


@dataclass(frozen=True)
class ErrorSpec:
    """内部码的对外语义。"""

    code: InternalErrorCode
    http_status: int
    retryable: bool
    message: str


SPECS: dict[InternalErrorCode, ErrorSpec] = {
    InternalErrorCode.INVOICE_SIGN_INVALID: ErrorSpec(
        InternalErrorCode.INVOICE_SIGN_INVALID, 401, False, "服务商签名校验失败"
    ),
    InternalErrorCode.INVOICE_AUTH_FAILED: ErrorSpec(
        InternalErrorCode.INVOICE_AUTH_FAILED, 401, False, "appKey 无效或已停用"
    ),
    InternalErrorCode.INVOICE_TIMESTAMP_EXPIRED: ErrorSpec(
        InternalErrorCode.INVOICE_TIMESTAMP_EXPIRED, 401, False, "请求时间戳超出允许窗口"
    ),
    InternalErrorCode.INVOICE_REPLAY_DETECTED: ErrorSpec(
        InternalErrorCode.INVOICE_REPLAY_DETECTED, 409, False, "nonce 已使用过，判定为重放"
    ),
    InternalErrorCode.INVOICE_PARAM_INVALID: ErrorSpec(
        InternalErrorCode.INVOICE_PARAM_INVALID, 400, False, "请求参数缺失或格式不合法"
    ),
    InternalErrorCode.INVOICE_NOT_FOUND: ErrorSpec(
        InternalErrorCode.INVOICE_NOT_FOUND, 404, False, "服务商侧不存在该发票或请求号"
    ),
    InternalErrorCode.INVOICE_STATE_CONFLICT: ErrorSpec(
        InternalErrorCode.INVOICE_STATE_CONFLICT, 409, False, "发票当前状态不允许该操作"
    ),
    InternalErrorCode.INVOICE_AMOUNT_MISMATCH: ErrorSpec(
        InternalErrorCode.INVOICE_AMOUNT_MISMATCH, 422, False, "金额与订单不一致"
    ),
    InternalErrorCode.INVOICE_TAX_NO_INVALID: ErrorSpec(
        InternalErrorCode.INVOICE_TAX_NO_INVALID, 422, False, "购方税号校验不通过"
    ),
    InternalErrorCode.INVOICE_SELLER_NOT_REGISTERED: ErrorSpec(
        InternalErrorCode.INVOICE_SELLER_NOT_REGISTERED, 422, False, "销方未在服务商完成备案"
    ),
    InternalErrorCode.INVOICE_QUOTA_EXCEEDED: ErrorSpec(
        InternalErrorCode.INVOICE_QUOTA_EXCEEDED, 429, True, "开票额度超限，可隔日重试"
    ),
    InternalErrorCode.INVOICE_RED_FLUSH_FORBIDDEN: ErrorSpec(
        InternalErrorCode.INVOICE_RED_FLUSH_FORBIDDEN, 409, False, "该发票不允许红冲"
    ),
    InternalErrorCode.INVOICE_DOWNLOAD_NOT_READY: ErrorSpec(
        InternalErrorCode.INVOICE_DOWNLOAD_NOT_READY, 409, True, "版式文件尚未生成，稍后重试"
    ),
    InternalErrorCode.INVOICE_PROVIDER_BUSY: ErrorSpec(
        InternalErrorCode.INVOICE_PROVIDER_BUSY, 503, True, "服务商限流或繁忙"
    ),
    InternalErrorCode.INVOICE_PROVIDER_UNAVAILABLE: ErrorSpec(
        InternalErrorCode.INVOICE_PROVIDER_UNAVAILABLE, 503, True, "服务商不可用或超时"
    ),
    InternalErrorCode.INVOICE_UNKNOWN: ErrorSpec(
        InternalErrorCode.INVOICE_UNKNOWN, 502, False, "未登记的服务商错误"
    ),
}

#: 服务商错误码 → 内部码。覆盖鉴权、参数、状态、额度、下载、可用性六类。
PROVIDER_ERROR_MAP: dict[str, InternalErrorCode] = {
    "1001": InternalErrorCode.INVOICE_SIGN_INVALID,
    "1002": InternalErrorCode.INVOICE_AUTH_FAILED,
    "1003": InternalErrorCode.INVOICE_TIMESTAMP_EXPIRED,
    "1004": InternalErrorCode.INVOICE_REPLAY_DETECTED,
    "2001": InternalErrorCode.INVOICE_PARAM_INVALID,
    "2002": InternalErrorCode.INVOICE_NOT_FOUND,
    "2003": InternalErrorCode.INVOICE_STATE_CONFLICT,
    "2004": InternalErrorCode.INVOICE_AMOUNT_MISMATCH,
    "2005": InternalErrorCode.INVOICE_TAX_NO_INVALID,
    "2006": InternalErrorCode.INVOICE_SELLER_NOT_REGISTERED,
    "3001": InternalErrorCode.INVOICE_QUOTA_EXCEEDED,
    "3002": InternalErrorCode.INVOICE_RED_FLUSH_FORBIDDEN,
    "4001": InternalErrorCode.INVOICE_DOWNLOAD_NOT_READY,
    "5001": InternalErrorCode.INVOICE_PROVIDER_BUSY,
    "5002": InternalErrorCode.INVOICE_PROVIDER_UNAVAILABLE,
}


class InvoiceAPIError(Exception):
    """适配层统一抛出的领域异常。"""

    def __init__(
        self,
        code: InternalErrorCode,
        *,
        provider_code: str | None = None,
        provider_message: str | None = None,
        detail: str | None = None,
    ) -> None:
        self.code = code
        self.spec = SPECS[code]
        self.provider_code = provider_code
        self.provider_message = provider_message
        self.detail = detail
        super().__init__(self.message)

    @property
    def message(self) -> str:
        return self.detail or self.spec.message

    @property
    def http_status(self) -> int:
        return self.spec.http_status

    @property
    def retryable(self) -> bool:
        return self.spec.retryable

    def to_payload(self) -> dict[str, object]:
        return {
            "error_code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
            "provider_code": self.provider_code,
        }

    def __str__(self) -> str:
        return f"{self.code.value}: {self.message}"


def map_provider_error(provider_code: str | None, provider_message: str | None = None) -> InvoiceAPIError:
    """把服务商返回的 code 翻译成内部异常；未登记码归入 UNKNOWN。"""
    key = (provider_code or "").strip()
    code = PROVIDER_ERROR_MAP.get(key)
    if code is None:
        return InvoiceAPIError(
            InternalErrorCode.INVOICE_UNKNOWN,
            provider_code=key or None,
            provider_message=provider_message,
            detail=f"未登记的服务商错误码 {key or '(空)'}",
        )
    return InvoiceAPIError(code, provider_code=key, provider_message=provider_message)


def mapping_rows() -> list[dict[str, object]]:
    """映射表的结构化快照（README 与测试共用同一来源）。"""
    rows: list[dict[str, object]] = []
    for provider_code, internal in PROVIDER_ERROR_MAP.items():
        spec = SPECS[internal]
        rows.append(
            {
                "provider_code": provider_code,
                "internal_code": internal.value,
                "http_status": spec.http_status,
                "retryable": spec.retryable,
                "message": spec.message,
            }
        )
    return sorted(rows, key=lambda r: str(r["provider_code"]))
