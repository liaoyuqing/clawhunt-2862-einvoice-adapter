"""AC4：错误码映射表不少于 10 条，每条都有测试。

测试分两层：
1. 纯映射层：逐条断言 服务商码 → 内部码 / HTTP 状态 / 是否可重试；
2. 端到端：把 requestNo 命名为 ERR-<code>-demo 让桩返回该码，验证适配器
   真的翻译成内部码并抛出对应异常（不是只测字典）。
"""
from __future__ import annotations

import pytest

from app.errors import PROVIDER_ERROR_MAP, InternalErrorCode, InvoiceAPIError, map_provider_error, mapping_rows
from app.adapters.base import IssueRequest
from tests.support import APP_KEY, APP_SECRET, build_harness


CODES = sorted(PROVIDER_ERROR_MAP)


def test_table_has_at_least_ten_entries() -> None:
    assert len(PROVIDER_ERROR_MAP) >= 10, len(PROVIDER_ERROR_MAP)
    assert len(set(PROVIDER_ERROR_MAP.values())) >= 10


@pytest.mark.parametrize("provider_code", CODES)
def test_each_provider_code_maps(provider_code: str) -> None:
    err = map_provider_error(provider_code, "服务商原文")
    assert isinstance(err, InvoiceAPIError)
    assert err.code is PROVIDER_ERROR_MAP[provider_code]
    assert err.provider_code == provider_code
    assert err.http_status in {400, 401, 404, 409, 422, 429, 502, 503}
    assert isinstance(err.retryable, bool)


@pytest.mark.parametrize("provider_code", CODES)
async def test_each_provider_code_end_to_end(provider_code: str) -> None:
    """桩强制返回该码，适配器应抛出对应内部码。"""
    async with build_harness() as h:
        request_no = f"ERR-{provider_code}-DEMO"
        with pytest.raises(InvoiceAPIError) as exc:
            await h.provider.issue(
                IssueRequest(
                    request_no=request_no,
                    amount_cents=100,
                    buyer_name="示例会员企业甲",
                    buyer_tax_no="91310000MA1FL8XY7K",
                    seller_tax_no="91310000MA1AB6CD3E",
                ),
                session=h.session,
            )
        assert exc.value.code is PROVIDER_ERROR_MAP[provider_code]
        assert exc.value.provider_code == provider_code


def test_unknown_code_falls_back() -> None:
    err = map_provider_error("9999")
    assert err.code is InternalErrorCode.INVOICE_UNKNOWN
    assert err.http_status == 502
    assert "未登记" in err.message


def test_mapping_rows_snapshot() -> None:
    rows = mapping_rows()
    assert len(rows) == len(PROVIDER_ERROR_MAP)
    assert all({"provider_code", "internal_code", "http_status", "retryable", "message"} <= set(r) for r in rows)


async def test_bad_app_key_maps_to_auth_failed() -> None:
    async with build_harness() as h:
        h.stub.app_key = "另一个无效的 appKey"
        with pytest.raises(InvoiceAPIError) as exc:
            await h.provider.issue(
                IssueRequest(
                    request_no="REQ-AUTH",
                    amount_cents=100,
                    buyer_name="示例会员企业甲",
                    buyer_tax_no="91310000MA1FL8XY7K",
                    seller_tax_no="91310000MA1AB6CD3E",
                )
            )
        assert exc.value.code is InternalErrorCode.INVOICE_AUTH_FAILED