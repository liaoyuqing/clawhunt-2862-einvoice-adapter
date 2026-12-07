"""发票业务端点：开票、查询、红冲、下载、单条详情。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import InvoiceProvider
from app.api.schemas import InvoiceView, IssueBody, RedFlushBody
from app.db import get_db
from app.deps import get_provider
from app.models import Invoice
from app.services import invoice_service
from app.services.callback import applied_event_count

router = APIRouter(prefix="/api/finance/invoices", tags=["invoices"])


def _load(session: Session, request_no: str) -> Invoice:
    from app.errors import InternalErrorCode, InvoiceAPIError

    invoice = session.execute(
        select(Invoice).where(Invoice.request_no == request_no, Invoice.deleted_at.is_(None))
    ).scalar_one_or_none()
    if invoice is None:
        raise InvoiceAPIError(InternalErrorCode.INVOICE_NOT_FOUND, detail=f"不存在 requestNo={request_no}")
    return invoice


def _view(session: Session, invoice: Invoice) -> InvoiceView:
    return InvoiceView(
        request_no=invoice.request_no,
        status=invoice.status,
        invoice_no=invoice.invoice_no,
        amount_cents=invoice.amount_cents,
        applied_events=applied_event_count(session, invoice.request_no),
    )


@router.post("/issue", response_model=InvoiceView)
async def issue(
    body: IssueBody,
    session: Session = Depends(get_db),
    provider: InvoiceProvider = Depends(get_provider),
) -> InvoiceView:
    """开票：建单（request_no 幂等）→ 调服务商 → 本地置 processing。"""
    invoice = invoice_service.create_invoice(
        session,
        invoice_service.CreateInvoiceInput(
            request_no=body.request_no,
            amount_cents=body.amount_cents,
            buyer_name=body.buyer_name,
            buyer_tax_no=body.buyer_tax_no,
            seller_tax_no=body.seller_tax_no,
            org_id=body.org_id,
            site_id=body.site_id,
            item_name=body.item_name,
            remark=body.remark,
        ),
    )
    await invoice_service.issue_invoice(session, invoice, provider)
    session.commit()
    return _view(session, invoice)


@router.get("/{request_no}", response_model=InvoiceView)
async def detail(request_no: str, session: Session = Depends(get_db)) -> InvoiceView:
    return _view(session, _load(session, request_no))


@router.post("/{request_no}/query", response_model=InvoiceView)
async def query(
    request_no: str,
    session: Session = Depends(get_db),
    provider: InvoiceProvider = Depends(get_provider),
) -> InvoiceView:
    """主动查询服务商并对账。"""
    invoice = _load(session, request_no)
    await invoice_service.query_invoice(session, invoice, provider)
    session.commit()
    return _view(session, invoice)


@router.post("/{request_no}/red-flush", response_model=InvoiceView)
async def red_flush(
    request_no: str,
    body: RedFlushBody,
    session: Session = Depends(get_db),
    provider: InvoiceProvider = Depends(get_provider),
) -> InvoiceView:
    invoice = _load(session, request_no)
    await invoice_service.red_flush_invoice(session, invoice, provider, body.reason)
    session.commit()
    return _view(session, invoice)


@router.get("/{request_no}/download")
async def download(
    request_no: str,
    session: Session = Depends(get_db),
    provider: InvoiceProvider = Depends(get_provider),
) -> Response:
    """下载版式文件（PDF）。"""
    invoice = _load(session, request_no)
    content = await invoice_service.download_invoice(session, invoice, provider)
    session.commit()
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{request_no}.pdf"'},
    )
