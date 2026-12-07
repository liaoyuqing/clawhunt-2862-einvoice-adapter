"""开票业务编排：建单 → 调服务商 → 查询 → 红冲 → 下载。

业务规则与协议解耦：本模块只依赖 InvoiceProvider 协议，换服务商不改这里。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import InvoiceProvider, IssueRequest, InvoiceSnapshot
from app.domain import InvoiceStatus
from app.errors import InternalErrorCode, InvoiceAPIError
from app.models import Invoice, InvoiceEvent, utcnow
from app.signature import make_nonce


@dataclass(frozen=True)
class CreateInvoiceInput:
    request_no: str
    amount_cents: int
    buyer_name: str
    buyer_tax_no: str
    seller_tax_no: str
    org_id: str
    site_id: str
    item_name: str = "会员服务费"
    remark: str = ""


def _new_uuid(value: str | None) -> uuid.UUID:
    if value:
        try:
            return uuid.UUID(str(value))
        except ValueError:
            pass
    return uuid.uuid4()


def create_invoice(session: Session, data: CreateInvoiceInput, created_by: str = "system") -> Invoice:
    """建单（幂等：同一 request_no 已存在则直接返回）。"""
    if data.amount_cents <= 0:
        raise InvoiceAPIError(InternalErrorCode.INVOICE_PARAM_INVALID, detail="金额必须大于 0 分")
    existing = session.execute(
        select(Invoice).where(Invoice.request_no == data.request_no)
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    invoice = Invoice(
        org_id=_new_uuid(data.org_id),
        site_id=_new_uuid(data.site_id),
        request_no=data.request_no,
        status=InvoiceStatus.PENDING.value,
        amount_cents=data.amount_cents,
        buyer_name=data.buyer_name,
        buyer_tax_no=data.buyer_tax_no,
        seller_tax_no=data.seller_tax_no,
        created_by=created_by,
        status_updated_at=utcnow(),
    )
    session.add(invoice)
    session.flush()
    return invoice


def _record(session: Session, invoice: Invoice, status: InvoiceStatus, note: str) -> None:
    session.add(
        InvoiceEvent(
            invoice_id=invoice.id,
            org_id=invoice.org_id,
            site_id=invoice.site_id,
            request_no=invoice.request_no,
            status=status.value,
            source="local",
            dedup_key=f"local|{status.value}|{make_nonce()}",
            applied=True,
            note=note,
        )
    )


async def issue_invoice(session: Session, invoice: Invoice, provider: InvoiceProvider) -> InvoiceSnapshot:
    """调服务商开票，并把结果写回本地状态。"""
    req = IssueRequest(
        request_no=invoice.request_no,
        amount_cents=invoice.amount_cents,
        buyer_name=invoice.buyer_name,
        buyer_tax_no=invoice.buyer_tax_no,
        seller_tax_no=invoice.seller_tax_no,
        org_id=str(invoice.org_id),
        site_id=str(invoice.site_id),
    )
    snapshot = await provider.issue(req, session=session)
    invoice.status = InvoiceStatus.PROCESSING.value
    invoice.status_updated_at = utcnow()
    invoice.updated_at = utcnow()
    if snapshot.invoice_no:
        invoice.invoice_no = snapshot.invoice_no
    _record(session, invoice, InvoiceStatus.PROCESSING, "已提交服务商，等待异步回调")
    session.flush()
    return snapshot


async def query_invoice(session: Session, invoice: Invoice, provider: InvoiceProvider) -> InvoiceSnapshot:
    """查询服务商并做「以服务商为准」的对账更新（仍受单调推进约束）。"""
    snapshot = await provider.query(invoice.request_no, session=session)
    incoming = _map_status(snapshot.status)
    current = InvoiceStatus(invoice.status)
    from app.domain import is_late_event

    if incoming is not None and not is_late_event(current, incoming):
        invoice.status = incoming.value
        invoice.status_updated_at = utcnow()
        if snapshot.invoice_no:
            invoice.invoice_no = snapshot.invoice_no
        _record(session, invoice, incoming, "对账更新")
    session.flush()
    return snapshot


async def red_flush_invoice(
    session: Session, invoice: Invoice, provider: InvoiceProvider, reason: str
) -> InvoiceSnapshot:
    """红冲：必须先 issued。"""
    if InvoiceStatus(invoice.status) is not InvoiceStatus.ISSUED:
        raise InvoiceAPIError(
            InternalErrorCode.INVOICE_RED_FLUSH_FORBIDDEN,
            detail=f"仅 issued 状态可红冲，当前为 {invoice.status}",
        )
    snapshot = await provider.red_flush(invoice.request_no, reason, session=session)
    invoice.status = InvoiceStatus.RED_FLUSHING.value
    invoice.status_updated_at = utcnow()
    _record(session, invoice, InvoiceStatus.RED_FLUSHING, f"红冲原因：{reason}")
    session.flush()
    return snapshot


async def download_invoice(session: Session, invoice: Invoice, provider: InvoiceProvider) -> bytes:
    """下载版式文件；未 issued 时直接拒绝，避免空文件。"""
    if InvoiceStatus(invoice.status) not in {InvoiceStatus.ISSUED, InvoiceStatus.RED_FLUSHED}:
        raise InvoiceAPIError(
            InternalErrorCode.INVOICE_DOWNLOAD_NOT_READY,
            detail=f"当前状态 {invoice.status} 尚无版式文件",
        )
    return await provider.download(invoice.request_no, session=session)


_STATUS_ALIASES: dict[str, InvoiceStatus] = {
    "pending": InvoiceStatus.PENDING,
    "processing": InvoiceStatus.PROCESSING,
    "issuing": InvoiceStatus.PROCESSING,
    "issued": InvoiceStatus.ISSUED,
    "success": InvoiceStatus.ISSUED,
    "red_flushing": InvoiceStatus.RED_FLUSHING,
    "red_flushed": InvoiceStatus.RED_FLUSHED,
    "failed": InvoiceStatus.FAILED,
}


def _map_status(text: str) -> InvoiceStatus | None:
    return _STATUS_ALIASES.get((text or "").strip().lower())
