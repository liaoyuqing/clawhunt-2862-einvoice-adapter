"""测试与脚本共用的装配件：内存 SQLite + 桩 + 应用客户端。

刻意不依赖任何真实服务：数据库用内存 SQLite（生产用 PG16 + Alembic），
服务商走 stub 的 ASGI 应用，两者都在进程内，便于在任意 Windows 机器上复跑。
"""
from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.http_provider import HttpInvoiceProvider
from app.config import Settings, get_settings
from app.db import build_engine, create_schema, get_db
from app.deps import get_provider
from app.errors import InvoiceAPIError
from app.http_errors import invoice_error_handler
from app.models import Base
from app.services.invoice_service import CreateInvoiceInput, create_invoice
from stub.app import StubState, stub_asgi

APP_KEY = "test-app-key"
APP_SECRET = "test-app-secret-not-a-real-credential"

BUYER_TAX_NO = "91310000MA1FL8XY7K"
SELLER_TAX_NO = "91310000MA1AB6CD3E"


@dataclass
class Harness:
    """一套完整可用的被测系统。"""

    settings: Settings
    stub: StubState
    provider: HttpInvoiceProvider
    session: Session
    client: httpx.AsyncClient

    def new_invoice(self, request_no: str | None = None, amount_cents: int = 123400) -> str:
        request_no = request_no or f"REQ{uuid.uuid4().hex[:12].upper()}"
        create_invoice(
            self.session,
            CreateInvoiceInput(
                request_no=request_no,
                amount_cents=amount_cents,
                buyer_name="示例会员企业甲",
                buyer_tax_no=BUYER_TAX_NO,
                seller_tax_no=SELLER_TAX_NO,
                org_id="11111111-1111-1111-1111-111111111111",
                site_id="22222222-2222-2222-2222-222222222222",
            ),
        )
        self.session.commit()
        return request_no

    def make_settings(self) -> Settings:
        return self.settings

    def build_app(self) -> FastAPI:
        """独立应用（用于真实端口起服务，例如 run_demo 脚本）。"""
        app = FastAPI()
        app.add_exception_handler(InvoiceAPIError, invoice_error_handler)  # type: ignore[arg-type]
        from app.api.routes_callback import router as callback_router
        from app.api.routes_invoices import router as invoice_router

        app.include_router(callback_router)
        app.include_router(invoice_router)
        app.dependency_overrides[get_db] = lambda: self.session
        app.dependency_overrides[get_provider] = lambda: self.provider
        app.dependency_overrides[get_settings] = lambda: self.settings
        return app


def _test_database_url() -> str:
    """默认内存 SQLite；设置 INVOICE_TEST_DATABASE_URL 可切到真实 PostgreSQL。

    连接串只从环境变量读取，仓库里不保存任何数据库账号或口令。
    """
    return os.environ.get("INVOICE_TEST_DATABASE_URL", "").strip() or "sqlite://"


def _reset_tables(session: Session) -> None:
    """清空三张表，保证每次装配都是干净状态（只作用于测试库）。"""
    from app.models import InvoiceApiLog, InvoiceEvent, Invoice

    session.execute(delete(InvoiceApiLog))
    session.execute(delete(InvoiceEvent))
    session.execute(delete(Invoice))
    session.commit()


@asynccontextmanager
async def build_harness(database_url: str | None = None) -> AsyncIterator[Harness]:
    """构造一套被测系统，退出时关闭会话与客户端。"""
    url = database_url or _test_database_url()
    engine = build_engine(url)
    create_schema(engine)
    _reset_tables(sessionmaker(bind=engine, expire_on_commit=False, future=True)())
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    session = factory()

    stub_state = StubState(app_key=APP_KEY, app_secret=APP_SECRET)
    stub_app = stub_asgi(stub_state)
    settings = Settings(
        app_key=APP_KEY,
        app_secret=APP_SECRET,
        provider_base_url="http://stub",
        database_url=url,
        internal_service_token=None,
        callback_skew_seconds=300,
        log_retention_days=180,
        http_timeout_seconds=10.0,
        nonce_ttl_seconds=600,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=stub_app), base_url="http://stub"
    ) as stub_client:
        provider = HttpInvoiceProvider(settings, client=stub_client)
        app = FastAPI()
        app.add_exception_handler(InvoiceAPIError, invoice_error_handler)  # type: ignore[arg-type]
        from app.api.routes_callback import router as callback_router
        from app.api.routes_invoices import router as invoice_router

        app.include_router(callback_router)
        app.include_router(invoice_router)
        app.dependency_overrides[get_db] = lambda: session
        app.dependency_overrides[get_provider] = lambda: provider
        app.dependency_overrides[get_settings] = lambda: settings

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://app"
        ) as client:
            try:
                yield Harness(
                    settings=settings,
                    stub=stub_state,
                    provider=provider,
                    session=session,
                    client=client,
                )
            finally:
                session.close()
                engine.dispose()