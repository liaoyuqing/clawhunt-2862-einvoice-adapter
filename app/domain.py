"""发票领域模型：状态机与乱序判定。

状态推进只允许沿 STATUS_RANK 单调不减；到达同级别或更低级别的事件一律视为
迟到/重复事件，不写业务字段。issued、red_flushed、failed 因此不会被迟到的
processing 覆盖。
"""
from __future__ import annotations

from enum import Enum


class InvoiceStatus(str, Enum):
    """内部统一发票状态。"""

    PENDING = "pending"
    PROCESSING = "processing"
    ISSUED = "issued"
    RED_FLUSHING = "red_flushing"
    RED_FLUSHED = "red_flushed"
    FAILED = "failed"

    def __str__(self) -> str:  # pragma: no cover - 便于日志
        return self.value


STATUS_RANK: dict[InvoiceStatus, int] = {
    InvoiceStatus.PENDING: 10,
    InvoiceStatus.PROCESSING: 20,
    InvoiceStatus.ISSUED: 30,
    InvoiceStatus.RED_FLUSHING: 40,
    InvoiceStatus.RED_FLUSHED: 50,
    InvoiceStatus.FAILED: 90,
}

#: 服务商回调只应出现这几个状态。
CALLBACK_STATUSES: frozenset[InvoiceStatus] = frozenset(
    {InvoiceStatus.PROCESSING, InvoiceStatus.ISSUED, InvoiceStatus.FAILED, InvoiceStatus.RED_FLUSHED}
)

#: 已经终态、不会被低级别事件覆盖的状态（用于说明与报表）。
TERMINAL_STATUSES: frozenset[InvoiceStatus] = frozenset(
    {InvoiceStatus.ISSUED, InvoiceStatus.RED_FLUSHED, InvoiceStatus.FAILED}
)


def status_rank(status: InvoiceStatus | str) -> int:
    """取状态级别；未知状态按最低级别处理前的显式报错。"""
    if isinstance(status, InvoiceStatus):
        return STATUS_RANK[status]
    try:
        return STATUS_RANK[InvoiceStatus(status)]
    except (ValueError, KeyError) as exc:
        raise ValueError(f"未知发票状态: {status!r}") from exc


def is_late_event(current: InvoiceStatus | str, incoming: InvoiceStatus | str) -> bool:
    """判断 incoming 是否为迟到/重复事件（不得更新业务字段）。"""
    return status_rank(incoming) <= status_rank(current)
