"""把内部错误码渲染成统一的 HTTP 响应。"""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from app.errors import InvoiceAPIError


async def invoice_error_handler(_request: Request, exc: InvoiceAPIError) -> JSONResponse:
    return JSONResponse(status_code=exc.http_status, content={"success": False, **exc.to_payload()})
