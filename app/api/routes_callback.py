"""异步回调端点：POST /api/finance/invoices/callback。

验签失败 → 401；重复投递 → 200 且 duplicate；迟到事件 → 200 且 ignored_stale。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.schemas import CallbackResponse
from app.config import Settings, get_settings
from app.db import get_db
from app.services.callback import handle_callback

router = APIRouter(prefix="/api/finance/invoices", tags=["invoices"])


@router.post("/callback", response_model=CallbackResponse)
async def callback(
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Any:
    """接收服务商状态回调。"""
    raw: dict[str, Any] = await request.json()
    if not isinstance(raw, dict):
        from app.errors import InternalErrorCode, InvoiceAPIError

        raise InvoiceAPIError(InternalErrorCode.INVOICE_PARAM_INVALID, detail="回调体必须是 JSON 对象")
    result = handle_callback(
        session,
        raw,
        app_secret=settings.app_secret,
        skew_seconds=settings.callback_skew_seconds,
    )
    session.commit()
    return CallbackResponse(
        success=True,
        outcome=result.outcome,
        request_no=result.request_no,
        status=result.status,
        applied=result.applied,
    )
