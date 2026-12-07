"""AC1：对接口桩跑通「开票 → 回调 → 查询 → 下载」完整流程（集成测试）。

入口：真实的 FastAPI 应用（含回调端点与四个业务端点）+ HttpInvoiceProvider
+ stub 的 ASGI 服务商，全部走 ASGI 传输，签名与鉴权均真实计算。
"""
from __future__ import annotations

import pytest

from app.domain import InvoiceStatus
from app.models import Invoice, InvoiceApiLog
from stub.app import STUB_PDF_BYTES
from tests.support import build_harness



async def test_issue_to_download_end_to_end() -> None:
    async with build_harness() as h:
        request_no = h.new_invoice(amount_cents=123400)

        # 1) 开票：调用服务商，本地进入 processing
        issued = await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 123400,
                "buyer_name": "示例会员企业甲",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
                "org_id": "11111111-1111-1111-1111-111111111111",
                "site_id": "22222222-2222-2222-2222-222222222222",
            },
        )
        assert issued.status_code == 200, issued.text
        assert issued.json()["status"] == InvoiceStatus.PROCESSING.value
        issue_calls = h.stub.calls_of("issue")
        assert len(issue_calls) == 1
        assert issue_calls[0]["code"] == "0"
        # 服务商侧收到的请求确实带签名，且不含 appSecret
        sent = issue_calls[0]["body"]
        assert sent["requestNo"] == request_no
        assert len(str(sent["sign"])) == 64
        assert h.settings.app_secret not in str(sent)

        # 2) 回调 issued：服务商异步通知开票成功
        payload = h.stub.callback_payload(request_no, InvoiceStatus.ISSUED.value)
        acked = await h.client.post("/api/finance/invoices/callback", json=payload)
        assert acked.status_code == 200, acked.text
        body = acked.json()
        assert body["outcome"] == "applied"
        assert body["status"] == InvoiceStatus.ISSUED.value

        # 3) 查询：主动对账，服务商侧仍为 processing/issued，本地不得回退
        stub_invoice = h.stub.invoices[request_no]
        stub_invoice["status"] = "issued"
        queried = await h.client.post(f"/api/finance/invoices/{request_no}/query")
        assert queried.status_code == 200, queried.text
        assert queried.json()["status"] == InvoiceStatus.ISSUED.value
        assert len(h.stub.calls_of("query")) == 1

        # 4) 下载：拿到版式文件字节
        downloaded = await h.client.get(f"/api/finance/invoices/{request_no}/download")
        assert downloaded.status_code == 200, downloaded.text
        assert downloaded.headers["content-type"].startswith("application/pdf")
        assert downloaded.content == STUB_PDF_BYTES
        assert len(h.stub.calls_of("download")) == 1

        # 全流程的四次出站都写进了 invoice_api_logs，且购方税号已脱敏
        logs = h.session.query(InvoiceApiLog).filter(InvoiceApiLog.request_no == request_no).all()
        endpoints = sorted({row.endpoint.rsplit("/", 1)[-1] for row in logs})
        assert endpoints == ["download", "issue", "query"], endpoints
        joined = " ".join(row.request_payload or "" for row in logs)
        assert "91310000MA1FL8XY7K" not in joined
        assert "9131**********XY7K" in joined

        invoice = h.session.query(Invoice).filter(Invoice.request_no == request_no).one()
        assert invoice.status == InvoiceStatus.ISSUED.value
        assert invoice.invoice_no and invoice.invoice_no.startswith("STUB")


async def test_full_flow_states_in_order() -> None:
    """把整条链路的状态变化记录下来，作为 AC1 的可读证据。"""
    async with build_harness() as h:
        request_no = h.new_invoice()
        states: list[str] = []

        r = await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 50000,
                "buyer_name": "示例会员企业乙",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
            },
        )
        states.append(r.json()["status"])

        ack = await h.client.post(
            "/api/finance/invoices/callback",
            json=h.stub.callback_payload(request_no, InvoiceStatus.ISSUED.value),
        )
        states.append(ack.json()["status"])

        q = await h.client.post(f"/api/finance/invoices/{request_no}/query")
        states.append(q.json()["status"])

        d = await h.client.get(f"/api/finance/invoices/{request_no}/download")
        states.append("downloaded:%d" % len(d.content))

        assert states == [
            "processing",
            "issued",
            "issued",
            f"downloaded:{len(STUB_PDF_BYTES)}",
        ], states