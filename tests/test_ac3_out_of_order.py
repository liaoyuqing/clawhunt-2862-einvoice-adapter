"""AC3：先到 issued、后到 processing 的乱序回调，最终状态为 issued。"""
from __future__ import annotations

import pytest

from app.domain import InvoiceStatus
from app.models import Invoice, InvoiceEvent
from app.services.callback import applied_event_count
from tests.support import build_harness



async def test_late_processing_does_not_overwrite_issued() -> None:
    async with build_harness() as h:
        request_no = h.new_invoice()
        await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 77700,
                "buyer_name": "示例会员企业甲",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
            },
        )

        issued = h.stub.callback_payload(request_no, "issued", event_id="EVT-ISSUED")
        r1 = await h.client.post("/api/finance/invoices/callback", json=issued)
        assert r1.status_code == 200 and r1.json()["outcome"] == "applied"

        late = h.stub.callback_payload(request_no, "processing", event_id="EVT-PROC-LATE")
        r2 = await h.client.post("/api/finance/invoices/callback", json=late)
        assert r2.status_code == 200, r2.text
        assert r2.json()["outcome"] == "ignored_stale"
        assert r2.json()["status"] == "issued"

        invoice = h.session.query(Invoice).filter(Invoice.request_no == request_no).one()
        assert invoice.status == "issued"
        assert invoice.issued_at is not None
        # 迟到事件有记录（applied=False），可审计但不动业务字段
        stale = (
            h.session.query(InvoiceEvent)
            .filter(InvoiceEvent.request_no == request_no, InvoiceEvent.dedup_key.like("%EVT-PROC-LATE%"))
            .one()
        )
        assert stale.applied is False
        assert "迟到事件" in (stale.note or "")
        assert applied_event_count(h.session, request_no) == 1


async def test_query_with_stale_provider_status_does_not_regress() -> None:
    """乱序保护同样覆盖主动查询回填：服务商侧仍报 processing 时不回退。"""
    async with build_harness() as h:
        request_no = h.new_invoice()
        await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 6600,
                "buyer_name": "示例会员企业甲",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
            },
        )
        await h.client.post(
            "/api/finance/invoices/callback",
            json=h.stub.callback_payload(request_no, "issued", event_id="EVT-ISSUED-2"),
        )
        h.stub.invoices[request_no]["status"] = "processing"
        r = await h.client.post(f"/api/finance/invoices/{request_no}/query")
        assert r.json()["status"] == "issued"


async def test_red_flushed_not_overwritten_by_late_issued() -> None:
    """更长的乱序：red_flushed 之后迟到的 issued 也不得回退。"""
    async with build_harness() as h:
        request_no = h.new_invoice()
        await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 100,
                "buyer_name": "示例会员企业甲",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
            },
        )
        await h.client.post(
            "/api/finance/invoices/callback",
            json=h.stub.callback_payload(request_no, "issued", event_id="E1"),
        )
        h.stub.invoices[request_no]["status"] = "issued"
        await h.client.post(
            f"/api/finance/invoices/{request_no}/red-flush", json={"reason": "服务名称变更重开"}
        )
        await h.client.post(
            "/api/finance/invoices/callback",
            json=h.stub.callback_payload(request_no, "red_flushed", event_id="E2"),
        )
        late = await h.client.post(
            "/api/finance/invoices/callback",
            json=h.stub.callback_payload(request_no, "issued", event_id="E3"),
        )
        assert late.json()["outcome"] == "ignored_stale"
        assert late.json()["status"] == "red_flushed"