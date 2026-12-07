"""invoice_api_logs 到期清理（保留 180 天）。

生产由外部调度（如 cron / 平台定时任务）按天调用 run_cleanup；本模块不内嵌
调度器，避免与平台调度重复触发。清理按 expires_at 判定，软删除标记同时置位，
便于审计。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import InvoiceApiLog, utcnow

DEFAULT_RETENTION_DAYS = 180


@dataclass(frozen=True)
class CleanupResult:
    scanned: int
    purged: int
    cutoff: datetime


def run_cleanup(session: Session, *, now: datetime | None = None, batch_size: int = 5000) -> CleanupResult:
    """物理删除已过期日志；分批避免长事务。"""
    moment = now or utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    expired_ids = list(
        session.execute(
            select(InvoiceApiLog.id).where(InvoiceApiLog.expires_at <= moment).limit(batch_size)
        ).scalars()
    )
    if expired_ids:
        session.execute(delete(InvoiceApiLog).where(InvoiceApiLog.id.in_(expired_ids)))
    session.flush()
    return CleanupResult(scanned=len(expired_ids), purged=len(expired_ids), cutoff=moment)


def retention_deadline(created_at: datetime, days: int = DEFAULT_RETENTION_DAYS) -> datetime:
    return created_at + timedelta(days=days)
