"""适配层协议：后续换服务商只换实现，不动业务代码。

日志记录是横切关注点，通过可选的 session 参数交给实现处理：
业务层只负责把当前事务会话传下去，实现负责脱敏后写 invoice_api_logs。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class IssueRequest:
    """开票入参；金额单位为分。"""

    request_no: str
    amount_cents: int
    buyer_name: str
    buyer_tax_no: str
    seller_tax_no: str
    item_name: str = "会员服务费"
    remark: str = ""
    org_id: str = ""
    site_id: str = ""


@dataclass(frozen=True)
class InvoiceSnapshot:
    """查询返回的发票快照。"""

    request_no: str
    status: str
    invoice_no: str | None = None
    amount_cents: int | None = None
    pdf_url: str | None = None
    provider_code: str | None = None
    provider_message: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class InvoiceProvider(Protocol):
    """服务商适配器协议；session 用于写接口流水，可为 None（纯单元测试）。"""

    async def issue(self, req: IssueRequest, session: Session | None = None) -> InvoiceSnapshot: ...

    async def query(self, request_no: str, session: Session | None = None) -> InvoiceSnapshot: ...

    async def red_flush(
        self, request_no: str, reason: str, session: Session | None = None
    ) -> InvoiceSnapshot: ...

    async def download(self, request_no: str, session: Session | None = None) -> bytes: ...
