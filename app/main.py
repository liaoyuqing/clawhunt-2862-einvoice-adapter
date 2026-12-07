"""FastAPI 应用装配。

启动只做两件事：读环境变量配置、连数据库（连接串来自 INVOICE_DATABASE_URL）。
不在此处建表：生产用 Alembic 迁移（见 alembic/ 与 README）。
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes_callback import router as callback_router
from app.api.routes_invoices import router as invoice_router
from app.config import get_settings
from app.db import configure
from app.errors import InvoiceAPIError
from app.http_errors import invoice_error_handler


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    if settings.database_url:
        configure(settings.database_url)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="会员空间平台 · 数电发票适配层",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.add_exception_handler(InvoiceAPIError, invoice_error_handler)  # type: ignore[arg-type]
    app.include_router(callback_router)
    app.include_router(invoice_router)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
