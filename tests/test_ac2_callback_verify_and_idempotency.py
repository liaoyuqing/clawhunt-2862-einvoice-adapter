"""AC2：回调验签失败返回 401；同一回调重复 3 次只更新 1 次。"""
from __future__ import annotations

import pytest

from app.domain import InvoiceStatus
from app.models import Invoice, InvoiceEvent
from app.services.callback import applied_event_count
from tests.support import build_harness



async def test_missing_signature_returns_401_and_writes_nothing() -> None:
    async with build_harness() as h:
        request_no = h.new_invoice()
        await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 1000,
                "buyer_name": "示例会员企业甲",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
            },
        )
        payload = h.stub.callback_payload(request_no, InvoiceStatus.ISSUED.value)
        payload.pop("sign")
        r = await h.client.post("/api/finance/invoices/callback", json=payload)
        assert r.status_code == 401, r.text
        assert r.json()["error_code"] == "INVOICE_SIGN_INVALID"
        invoice = h.session.query(Invoice).filter(Invoice.request_no == request_no).one()
        assert invoice.status == InvoiceStatus.PROCESSING.value
        assert h.session.query(InvoiceEvent).filter(InvoiceEvent.request_no == request_no).count() == 1


async def test_tampered_amount_returns_401() -> None:
    async with build_harness() as h:
        request_no = h.new_invoice()
        payload = h.stub.callback_payload(request_no, InvoiceStatus.ISSUED.value)
        broken = h.stub.tamper(payload, "amount")
        r = await h.client.post("/api/finance/invoices/callback", json=broken)
        assert r.status_code == 401, r.text
        assert r.json()["error_code"] == "INVOICE_SIGN_INVALID"


async def test_wrong_secret_returns_401() -> None:
    async with build_harness() as h:
        request_no = h.new_invoice()
        payload = h.stub.callback_payload(request_no, InvoiceStatus.ISSUED.value)
        payload["sign"] = "0" * 64
        r = await h.client.post("/api/finance/invoices/callback", json=payload)
        assert r.status_code == 401
        assert r.json()["error_code"] == "INVOICE_SIGN_INVALID"


async def test_expired_timestamp_returns_401() -> None:
    """时间戳超出窗口（300 秒）→ 401 INVOICE_TIMESTAMP_EXPIRED。"""
    async with build_harness() as h:
        request_no = h.new_invoice()
        payload = h.stub.callback_payload(request_no, InvoiceStatus.ISSUED.value)
        payload["timestamp"] = "1000000000"
        from app.signature import sign_params

        payload["sign"] = sign_params(payload, h.settings.app_secret)
        r = await h.client.post("/api/finance/invoices/callback", json=payload)
        assert r.status_code == 401, r.text
        assert r.json()["error_code"] == "INVOICE_TIMESTAMP_EXPIRED"


async def test_duplicate_callback_three_times_updates_once() -> None:
    """同一回调投递 3 次：只 1 次 applied，发票状态只被写一次。"""
    async with build_harness() as h:
        request_no = h.new_invoice()
        await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 88800,
                "buyer_name": "示例会员企业甲",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
            },
        )
        payload = h.stub.callback_payload(request_no, InvoiceStatus.ISSUED.value, event_id="EVT-FIXED-1")

        outcomes = []
        for _ in range(3):
            r = await h.client.post("/api/finance/invoices/callback", json=payload)
            assert r.status_code == 200, r.text
            outcomes.append(r.json()["outcome"])

        assert outcomes == ["applied", "duplicate", "duplicate"], outcomes
        assert applied_event_count(h.session, request_no) == 1
        # 回调事件表里同一 dedup_key 只有一条
        events = (
            h.session.query(InvoiceEvent)
            .filter(InvoiceEvent.request_no == request_no, InvoiceEvent.dedup_key.like("%EVT-FIXED-1%"))
            .all()
        )
        assert len(events) == 1
        invoice = h.session.query(Invoice).filter(Invoice.request_no == request_no).one()
        assert invoice.status == InvoiceStatus.ISSUED.value