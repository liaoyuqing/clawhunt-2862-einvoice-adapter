"""HttpInvoiceProvider：国内数电发票开放平台通用模式实现。

四个调用（开票 / 查询 / 红冲 / 下载）共用一套签名、超时、错误码翻译与流水落库：

* 鉴权：appKey 走请求头，appSecret 只用于本地 HMAC-SHA256 计算；
* 每次请求写入 invoice_api_logs（请求/响应经脱敏，购方税号中间位打码）；
* 服务商返回非 0 code 一律翻译成内部统一错误码后抛出 InvoiceAPIError；
* 传输层异常（超时、连接失败）映射成 INVOICE_PROVIDER_UNAVAILABLE，可重试。

对接点（README 同步说明）：把 INVOICE_PROVIDER_BASE_URL 指向真实服务商网关即可，
本仓库 stub/ 下的接口桩按同一套路径与字段实现，可离线跑通全流程。
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.adapters.base import IssueRequest, InvoiceSnapshot
from app.config import Settings
from app.errors import InternalErrorCode, InvoiceAPIError, map_provider_error
from app.masking import redact
from app.models import InvoiceApiLog, utcnow
from app.signature import build_signed_request
from datetime import timedelta

ISSUE_PATH = "/api/v1/einvoice/issue"
QUERY_PATH = "/api/v1/einvoice/query"
RED_FLUSH_PATH = "/api/v1/einvoice/red-flush"
DOWNLOAD_PATH = "/api/v1/einvoice/download"

#: 服务商响应里表示成功的 code。
SUCCESS_CODES: frozenset[str] = frozenset({"0", "0000", "SUCCESS"})


def _dumps(value: Any) -> str:
    return json.dumps(redact(value), ensure_ascii=False, separators=(",", ":"), default=str)


class HttpInvoiceProvider:
    """HTTP 版发票服务商适配器。"""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] | None = None,
        retention_days: int | None = None,
    ) -> None:
        self.settings = settings
        self._client = client
        self._clock = clock or time.time
        self._retention_days = retention_days if retention_days is not None else settings.log_retention_days

    # -- 基础设施 ---------------------------------------------------------
    async def _http(self, payload: dict[str, object], headers: dict[str, str], path: str) -> httpx.Response:
        url = f"{self.settings.provider_base_url}{path}"
        if self._client is not None:
            return await self._client.post(url, json=payload, headers=headers)
        async with httpx.AsyncClient(timeout=self.settings.http_timeout_seconds) as client:
            return await client.post(url, json=payload, headers=headers)

    def _log(
        self,
        session: Session | None,
        *,
        endpoint: str,
        direction: str,
        request_payload: dict[str, object] | None = None,
        response_payload: dict[str, object] | None = None,
        http_status: int | None = None,
        provider_code: str | None = None,
        internal_code: str | None = None,
        duration_ms: int | None = None,
        request_no: str | None = None,
        error_message: str | None = None,
        org_id: str = "",
        site_id: str = "",
    ) -> None:
        """落一条接口日志；未注入 session 时跳过（纯单元测试用）。"""
        if session is None:
            return
        now = utcnow()
        row = InvoiceApiLog(
            org_id=_as_uuid_or_nil(org_id),
            site_id=_as_uuid_or_nil(site_id),
            request_no=request_no,
            direction=direction,
            endpoint=endpoint,
            method="POST",
            http_status=http_status,
            provider_code=provider_code,
            internal_code=internal_code,
            duration_ms=duration_ms,
            request_payload=_dumps(request_payload) if request_payload is not None else None,
            response_payload=_dumps(response_payload) if response_payload is not None else None,
            error_message=error_message,
            created_at=now,
            expires_at=now + timedelta(days=self._retention_days),
        )
        session.add(row)
        session.flush()

    async def _call(
        self,
        business: dict[str, object],
        path: str,
        *,
        request_no: str | None,
        session: Session | None,
        org_id: str = "",
        site_id: str = "",
    ) -> dict[str, object]:
        """统一的签名 → 发送 → 解析 → 错误映射 → 流水。"""
        payload, headers = build_signed_request(
            business,
            self.settings.app_key,
            self.settings.app_secret,
            timestamp=str(int(self._clock())),
        )
        started = time.perf_counter()
        try:
            response = await self._http(payload, headers, path)
        except httpx.HTTPError as exc:
            elapsed = int((time.perf_counter() - started) * 1000)
            self._log(
                session,
                endpoint=path,
                direction="outbound",
                request_payload=payload,
                http_status=None,
                internal_code=InternalErrorCode.INVOICE_PROVIDER_UNAVAILABLE.value,
                duration_ms=elapsed,
                request_no=request_no,
                error_message=f"{type(exc).__name__}: {exc}",
                org_id=org_id,
                site_id=site_id,
            )
            raise InvoiceAPIError(
                InternalErrorCode.INVOICE_PROVIDER_UNAVAILABLE,
                detail=f"调用服务商 {path} 失败：{type(exc).__name__}",
            ) from exc

        elapsed = int((time.perf_counter() - started) * 1000)
        try:
            body = response.json()
        except ValueError:
            body = {"raw": response.text[:2000]}
        if not isinstance(body, dict):
            body = {"data": body}

        provider_code = str(body.get("code", "") or "")
        ok = provider_code in SUCCESS_CODES
        self._log(
            session,
            endpoint=path,
            direction="outbound",
            request_payload=payload,
            response_payload=body,
            http_status=response.status_code,
            provider_code=provider_code or None,
            internal_code=None if ok else _internal_of(provider_code),
            duration_ms=elapsed,
            request_no=request_no,
            org_id=org_id,
            site_id=site_id,
        )
        if not ok:
            raise map_provider_error(provider_code, str(body.get("message", "")))
        return body

    # -- 四个调用 ---------------------------------------------------------
    async def issue(self, req: IssueRequest, session: Session | None = None) -> InvoiceSnapshot:
        business: dict[str, object] = {
            "requestNo": req.request_no,
            "amount": req.amount_cents,
            "buyerName": req.buyer_name,
            "buyerTaxNo": req.buyer_tax_no,
            "sellerTaxNo": req.seller_tax_no,
            "itemName": req.item_name,
            "remark": req.remark,
        }
        body = await self._call(
            business, ISSUE_PATH, request_no=req.request_no, session=session, org_id=req.org_id, site_id=req.site_id
        )
        return _snapshot(req.request_no, body)

    async def query(self, request_no: str, session: Session | None = None) -> InvoiceSnapshot:
        body = await self._call({"requestNo": request_no}, QUERY_PATH, request_no=request_no, session=session)
        return _snapshot(request_no, body)

    async def red_flush(
        self, request_no: str, reason: str, session: Session | None = None
    ) -> InvoiceSnapshot:
        business = {"requestNo": request_no, "reason": reason}
        body = await self._call(business, RED_FLUSH_PATH, request_no=request_no, session=session)
        return _snapshot(request_no, body)

    async def download(self, request_no: str, session: Session | None = None) -> bytes:
        """下载版式文件（PDF 字节）。"""
        body = await self._call({"requestNo": request_no}, DOWNLOAD_PATH, request_no=request_no, session=session)
        data = body.get("data") or {}
        content = ""
        if isinstance(data, dict):
            content = str(data.get("pdfBase64", "") or "")
        if not content:
            raise InvoiceAPIError(
                InternalErrorCode.INVOICE_UNKNOWN, detail="服务商未返回 pdfBase64 字段"
            )
        import base64

        return base64.b64decode(content)


def _as_uuid_or_nil(value: str):
    """日志表的 org_id/site_id 是 NOT NULL；单测未提供时填全零 UUID。"""
    import uuid

    if value:
        try:
            return uuid.UUID(str(value))
        except ValueError:
            return uuid.UUID(int=0)
    return uuid.UUID(int=0)


def _internal_of(provider_code: str) -> str:
    try:
        return map_provider_error(provider_code).code.value
    except Exception:  # pragma: no cover - 兜底
        return InternalErrorCode.INVOICE_UNKNOWN.value


def _snapshot(request_no: str, body: dict[str, object]) -> InvoiceSnapshot:
    data = body.get("data") or {}
    if not isinstance(data, dict):
        data = {}
    return InvoiceSnapshot(
        request_no=request_no,
        status=str(data.get("status", "") or ""),
        invoice_no=(str(data["invoiceNo"]) if data.get("invoiceNo") else None),
        amount_cents=(int(data["amount"]) if data.get("amount") is not None else None),
        pdf_url=(str(data["pdfUrl"]) if data.get("pdfUrl") else None),
        provider_code=str(body.get("code", "") or ""),
        provider_message=str(body.get("message", "") or ""),
        raw=body,
    )
