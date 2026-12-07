"""请求/响应模型。金额字段一律为整数分。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class IssueBody(BaseModel):
    request_no: str = Field(min_length=1, max_length=64)
    amount_cents: int = Field(gt=0, description="金额，单位：分")
    buyer_name: str = Field(min_length=1, max_length=200)
    buyer_tax_no: str = Field(min_length=1, max_length=32)
    seller_tax_no: str = Field(min_length=1, max_length=32)
    org_id: str = ""
    site_id: str = ""
    item_name: str = "会员服务费"
    remark: str = ""


class RedFlushBody(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


class CallbackResponse(BaseModel):
    success: bool
    outcome: str
    request_no: str
    status: str
    applied: bool


class InvoiceView(BaseModel):
    request_no: str
    status: str
    invoice_no: str | None = None
    amount_cents: int
    applied_events: int
