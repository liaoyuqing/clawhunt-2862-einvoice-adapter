"""异步回调处理：验签 → 幂等 → 乱序保护 → 状态推进 → 事件落库。

三条硬性质：

1. 验签失败一律 401，且不写任何业务字段（只写一条拒绝流水，便于排查）；
2. 同一回调重复投递只更新一次：dedup_key 在 (request_no, dedup_key) 上唯一，
   重复请求命中既有事件即返回 duplicate，业务字段不再变动；
3. 乱序保护：状态只能沿状态级别单调推进。已 issued 的发票收到迟到的
   processing 时，事件记为 applied=false，发票状态保持 issued。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain import CALLBACK_STATUSES, InvoiceStatus, is_late_event
from app.errors import InternalErrorCode, InvoiceAPIError
from app.models import Invoice, InvoiceEvent, utcnow
from app.signature import SignatureError, check_freshness, verify_params


@dataclass(frozen=True)
class CallbackPayload:
    """回调请求体的规范化视图。"""

    request_no: str
    status: InvoiceStatus
    invoice_no: str | None
    amount_cents: int | None
    event_id: str | None
    event_time: datetime | None
    timestamp: str | None
    nonce: str | None
    raw: dict[str, object]

    @property
    def dedup_key(self) -> str:
        """幂等键：事件号优先；无事件号时退化为「状态 + 金额 + 事件时间」。"""
        if self.event_id:
            return f"{self.request_no}|{self.event_id}"
        stamp = self.event_time.isoformat() if self.event_time else ""
        return f"{self.request_no}|{self.status.value}|{self.amount_cents}|{stamp}"


@dataclass(frozen=True)
class CallbackResult:
    """回调处理结果，供端点决定响应体。"""

    outcome: str  # applied / duplicate / ignored_stale
    request_no: str
    status: str
    invoice_id: str
    applied: bool


def _parse(raw: dict[str, object]) -> CallbackPayload:
    request_no = str(raw.get("requestNo", "") or raw.get("request_no", "") or "").strip()
    if not request_no:
        raise InvoiceAPIError(InternalErrorCode.INVOICE_PARAM_INVALID, detail="回调缺少 requestNo")
    status_text = str(raw.get("status", "") or "").strip().lower()
    try:
        status = InvoiceStatus(status_text)
    except ValueError as exc:
        raise InvoiceAPIError(
            InternalErrorCode.INVOICE_PARAM_INVALID, detail=f"回调状态非法: {status_text or '(空)'}"
        ) from exc
    if status not in CALLBACK_STATUSES:
        raise InvoiceAPIError(
            InternalErrorCode.INVOICE_PARAM_INVALID, detail=f"回调不支持该状态: {status.value}"
        )
    amount_raw = raw.get("amount")
    amount = int(amount_raw) if amount_raw is not None else None
    event_time: datetime | None = None
    evt = raw.get("eventTime") or raw.get("event_time")
    if evt:
        try:
            event_time = datetime.fromisoformat(str(evt).replace("Z", "+00:00"))
        except ValueError:
            event_time = None
    return CallbackPayload(
        request_no=request_no,
        status=status,
        invoice_no=(str(raw["invoiceNo"]) if raw.get("invoiceNo") else None),
        amount_cents=amount,
        event_id=(str(raw["eventId"]) if raw.get("eventId") else None),
        event_time=event_time,
        timestamp=str(raw["timestamp"]) if raw.get("timestamp") else None,
        nonce=str(raw["nonce"]) if raw.get("nonce") else None,
        raw=dict(raw),
    )


def verify_callback_signature(raw: dict[str, object], app_secret: str, skew_seconds: int) -> None:
    """验签 + 时间窗校验；失败抛 401 类错误，调用方不得继续处理业务。"""
    provided = str(raw.get("sign", "") or "")
    if not provided:
        raise InvoiceAPIError(InternalErrorCode.INVOICE_SIGN_INVALID, detail="回调缺少 sign")
    try:
        ok = verify_params(raw, app_secret, provided)
    except SignatureError as exc:
        raise InvoiceAPIError(InternalErrorCode.INVOICE_SIGN_INVALID, detail=str(exc)) from exc
    if not ok:
        raise InvoiceAPIError(InternalErrorCode.INVOICE_SIGN_INVALID, detail="回调签名不匹配")
    ts = raw.get("timestamp")
    if ts is not None and not check_freshness(str(ts), skew_seconds):
        raise InvoiceAPIError(InternalErrorCode.INVOICE_TIMESTAMP_EXPIRED, detail="回调时间戳超出允许窗口")


def _lock_invoice(session: Session, request_no: str) -> Invoice | None:
    """取发票并加行锁（PG 走 FOR UPDATE；SQLite 本身串行写）。"""
    stmt = select(Invoice).where(Invoice.request_no == request_no, Invoice.deleted_at.is_(None))
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    return session.execute(stmt).scalar_one_or_none()


def handle_callback(
    session: Session,
    raw: dict[str, object],
    *,
    app_secret: str,
    skew_seconds: int,
    source: str = "callback",
) -> CallbackResult:
    """处理一次回调。验签失败抛 InvoiceAPIError(401)。"""
    verify_callback_signature(raw, app_secret, skew_seconds)
    payload = _parse(raw)

    invoice = _lock_invoice(session, payload.request_no)
    if invoice is None:
        raise InvoiceAPIError(
            InternalErrorCode.INVOICE_NOT_FOUND, detail=f"没有 requestNo={payload.request_no} 的发票"
        )

    existing = session.execute(
        select(InvoiceEvent).where(
            InvoiceEvent.request_no == payload.request_no,
            InvoiceEvent.dedup_key == payload.dedup_key,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return CallbackResult(
            outcome="duplicate",
            request_no=payload.request_no,
            status=invoice.status,
            invoice_id=str(invoice.id),
            applied=False,
        )

    current = InvoiceStatus(invoice.status)
    late = is_late_event(current, payload.status)

    event = InvoiceEvent(
        invoice_id=invoice.id,
        org_id=invoice.org_id,
        site_id=invoice.site_id,
        request_no=payload.request_no,
        status=payload.status.value,
        source=source,
        provider_event_id=payload.event_id,
        dedup_key=payload.dedup_key,
        applied=not late,
        event_time=payload.event_time,
        note=None if not late else f"迟到事件：当前 {current.value} >= 到达 {payload.status.value}",
    )
    session.add(event)

    if late:
        session.flush()
        return CallbackResult(
            outcome="ignored_stale",
            request_no=payload.request_no,
            status=invoice.status,
            invoice_id=str(invoice.id),
            applied=False,
        )

    invoice.status = payload.status.value
    invoice.status_updated_at = utcnow()
    invoice.updated_at = utcnow()
    if payload.status is InvoiceStatus.ISSUED:
        invoice.issued_at = payload.event_time or utcnow()
        if payload.invoice_no:
            invoice.invoice_no = payload.invoice_no
    elif payload.status is InvoiceStatus.RED_FLUSHED:
        invoice.red_flushed_at = payload.event_time or utcnow()
    elif payload.status is InvoiceStatus.FAILED:
        invoice.last_error_code = payload.raw.get("errorCode")  # type: ignore[assignment]

    try:
        session.flush()
    except IntegrityError:
        # 并发重复投递：唯一约束兜底，按重复处理。
        session.rollback()
        again = _lock_invoice(session, payload.request_no)
        return CallbackResult(
            outcome="duplicate",
            request_no=payload.request_no,
            status=(again.status if again else current.value),
            invoice_id=str(again.id) if again else "",
            applied=False,
        )

    return CallbackResult(
        outcome="applied",
        request_no=payload.request_no,
        status=invoice.status,
        invoice_id=str(invoice.id),
        applied=True,
    )


def applied_event_count(session: Session, request_no: str, *, provider_only: bool = True) -> int:
    """已落地（真正改了业务字段）的事件数。

    provider_only=True 时只统计服务商来向的事件（callback/query/reconcile），
    本地发起的 processing 记录不算，便于精确断言「同一回调重复 3 次只更新 1 次」。
    """
    stmt = select(InvoiceEvent).where(
        InvoiceEvent.request_no == request_no, InvoiceEvent.applied.is_(True)
    )
    if provider_only:
        stmt = stmt.where(InvoiceEvent.source != "local")
    return len(list(session.execute(stmt).scalars()))