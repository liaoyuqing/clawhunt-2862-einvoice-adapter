"""接口桩的 HTTP 实现。

协议要点（与适配器一一对应）：

* 请求体为 JSON，含业务字段 + timestamp + nonce + sign；appKey 在
  X-Invoice-App-Key 头里；
* 桩侧用同一 appSecret 重算签名，校验失败返回 code=1001；
* 成功返回 code="0"，data 里带 status / invoiceNo / amount / pdfUrl；
* 指定 requestNo 前缀 ERR-<code>- 可强制返回对应服务商错误码，用于验证映射表。

状态推进规则与生产一致：issued 之后收到 processing 回调，桩也按迟到处理
（桩只负责模拟服务商，真实乱序保护在适配层与回调端点）。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote_plus

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

#: 桩生成的版式文件内容（真实 PDF 的最小外壳，仅用于验证下载通路）。
STUB_PDF_BYTES = b"%PDF-1.7\n% stub invoice file for integration test\n%%EOF\n"

APP_KEY_HEADER = "X-Invoice-App-Key"


def canonical(params: dict[str, Any]) -> str:
    items = []
    for key, value in params.items():
        if key in {"sign", "appKey"} or value is None:
            continue
        text = str(value)
        if text == "":
            continue
        items.append((key, text))
    items.sort(key=lambda kv: kv[0])
    return "&".join(f"{quote_plus(k)}={quote_plus(v)}" for k, v in items)


def sign(params: dict[str, Any], secret: str) -> str:
    return hmac.new(secret.encode(), canonical(params).encode(), hashlib.sha256).hexdigest()


@dataclass
class StubState:
    """桩的内存状态：可在测试里直接断言服务商侧收到了什么。"""

    app_key: str
    app_secret: str
    invoices: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)
    #: 强制过期时间戳检查（用于构造 1003）。
    skew_seconds: int = 300

    def record(self, action: str, body: dict[str, Any], code: str) -> None:
        self.calls.append({"action": action, "body": dict(body), "code": code})

    def calls_of(self, action: str) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["action"] == action]

    def callback_payload(
        self,
        request_no: str,
        status: str,
        *,
        event_id: str | None = None,
        amount: int | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """按服务商风格生成一条已签名的回调。"""
        invoice = self.invoices.get(request_no, {})
        payload: dict[str, Any] = {
            "requestNo": request_no,
            "status": status,
            "invoiceNo": invoice.get("invoiceNo", ""),
            "amount": amount if amount is not None else invoice.get("amount", 0),
            "eventId": event_id or uuid.uuid4().hex,
            "eventTime": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now or time.time())) + "Z",
            "timestamp": str(int(now or time.time())),
            "nonce": uuid.uuid4().hex[:24],
        }
        payload["sign"] = sign(payload, self.app_secret)
        # 桩自身状态同步推进（真实服务商是在自己状态变化时才发回调）；
        # 不做回退，模拟「迟到的事件来自过去的时刻」。
        invoice = self.invoices.get(request_no)
        if invoice is not None:
            from app.domain import is_late_event

            if not is_late_event(invoice["status"], status):
                invoice["status"] = status
        return payload

    def tamper(self, payload: dict[str, Any], field_name: str = "amount") -> dict[str, Any]:
        """篡改字段但保留原签名，用于验证签名失败。"""
        broken = dict(payload)
        broken[field_name] = (int(broken.get(field_name) or 0) + 1)
        return broken


def _err(code: str, message: str, status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"code": code, "message": message, "data": None})


def _ok(data: dict[str, Any]) -> JSONResponse:
    return JSONResponse(status_code=200, content={"code": "0", "message": "ok", "data": data})


def create_stub_app(state: StubState) -> FastAPI:
    """构造桩应用；state 由调用方注入，便于测试直接读取。"""
    app = FastAPI(title="数电发票服务商接口桩", version="1.0.0")

    def verify(request: Request, body: dict[str, Any], app_key: str | None) -> JSONResponse | None:
        if app_key != state.app_key:
            state.record("verify", body, "1002")
            return _err("1002", "appKey 无效", 401)
        if not body.get("sign"):
            state.record("verify", body, "1001")
            return _err("1001", "缺少签名", 401)
        ts = body.get("timestamp")
        try:
            drift = abs(int(time.time()) - int(ts))
        except (TypeError, ValueError):
            state.record("verify", body, "1003")
            return _err("1003", "时间戳格式非法", 400)
        if drift > state.skew_seconds:
            state.record("verify", body, "1003")
            return _err("1003", "时间戳超出窗口", 400)
        expected = sign(body, state.app_secret)
        if not hmac.compare_digest(expected, str(body.get("sign")).lower()):
            state.record("verify", body, "1001")
            return _err("1001", "签名不匹配", 401)
        return None

    def forced_code(request_no: str) -> str | None:
        """requestNo 形如 ERR-2002-任意后缀 时强制返回该错误码。"""
        if request_no.startswith("ERR-"):
            parts = request_no.split("-")
            if len(parts) >= 3 and parts[1].isdigit():
                return parts[1]
        return None

    @app.post("/api/v1/einvoice/issue")
    async def issue(request: Request, x_invoice_app_key: str | None = Header(default=None)):
        body = await request.json()
        bad = verify(request, body, x_invoice_app_key)
        if bad is not None:
            return bad
        request_no = str(body.get("requestNo") or "")
        forced = forced_code(request_no)
        if forced:
            state.record("issue", body, forced)
            return _err(forced, f"强制错误 {forced}", 400)
        if request_no in state.invoices:
            state.record("issue", body, "0")
            return _ok(state.invoices[request_no])
        invoice = {
            "requestNo": request_no,
            "status": "processing",
            "invoiceNo": "STUB" + uuid.uuid4().hex[:12].upper(),
            "amount": int(body.get("amount") or 0),
            "pdfUrl": f"/files/{request_no}.pdf",
        }
        state.invoices[request_no] = invoice
        state.record("issue", body, "0")
        return _ok(dict(invoice))

    @app.post("/api/v1/einvoice/query")
    async def query(request: Request, x_invoice_app_key: str | None = Header(default=None)):
        body = await request.json()
        bad = verify(request, body, x_invoice_app_key)
        if bad is not None:
            return bad
        request_no = str(body.get("requestNo") or "")
        forced = forced_code(request_no)
        if forced:
            state.record("query", body, forced)
            return _err(forced, f"强制错误 {forced}", 400)
        invoice = state.invoices.get(request_no)
        if invoice is None:
            state.record("query", body, "2002")
            return _err("2002", "发票不存在", 404)
        state.record("query", body, "0")
        return _ok(dict(invoice))

    @app.post("/api/v1/einvoice/red-flush")
    async def red_flush(request: Request, x_invoice_app_key: str | None = Header(default=None)):
        body = await request.json()
        bad = verify(request, body, x_invoice_app_key)
        if bad is not None:
            return bad
        request_no = str(body.get("requestNo") or "")
        forced = forced_code(request_no)
        if forced:
            state.record("red-flush", body, forced)
            return _err(forced, f"强制错误 {forced}", 400)
        invoice = state.invoices.get(request_no)
        if invoice is None:
            state.record("red-flush", body, "2002")
            return _err("2002", "发票不存在", 404)
        if invoice["status"] != "issued":
            state.record("red-flush", body, "2003")
            return _err("2003", f"当前状态 {invoice['status']} 不允许红冲", 409)
        invoice["status"] = "red_flushed"
        state.record("red-flush", body, "0")
        return _ok(dict(invoice))

    @app.post("/api/v1/einvoice/download")
    async def download(request: Request, x_invoice_app_key: str | None = Header(default=None)):
        body = await request.json()
        bad = verify(request, body, x_invoice_app_key)
        if bad is not None:
            return bad
        request_no = str(body.get("requestNo") or "")
        forced = forced_code(request_no)
        if forced:
            state.record("download", body, forced)
            return _err(forced, f"强制错误 {forced}", 400)
        invoice = state.invoices.get(request_no)
        if invoice is None:
            state.record("download", body, "2002")
            return _err("2002", "发票不存在", 404)
        if invoice["status"] not in {"issued", "red_flushed"}:
            state.record("download", body, "4001")
            return _err("4001", "版式文件尚未生成", 409)
        state.record("download", body, "0")
        return _ok(
            {
                "requestNo": request_no,
                "pdfBase64": base64.b64encode(STUB_PDF_BYTES).decode(),
                "fileName": f"{request_no}.pdf",
            }
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def stub_asgi(state: StubState):
    """返回 ASGI 应用对象（httpx.ASGITransport 直接吃）。"""
    return create_stub_app(state)