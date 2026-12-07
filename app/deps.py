"""FastAPI 依赖：配置、服务商适配器。

适配器默认从环境变量构造；测试通过 app.dependency_overrides 注入桩实现，
或调用 set_provider() 替换进程级实例。
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends

from app.adapters.http_provider import HttpInvoiceProvider
from app.config import Settings, get_settings

_provider: HttpInvoiceProvider | None = None


def set_provider(provider: HttpInvoiceProvider | None) -> None:
    """测试/装配时替换进程级适配器；置 None 则回到默认构造。"""
    global _provider
    _provider = provider


def get_provider(settings: Annotated[Settings, Depends(get_settings)]) -> HttpInvoiceProvider:
    """返回进程级适配器；未预置时按当前配置构造。"""
    global _provider
    if _provider is None:
        _provider = HttpInvoiceProvider(settings)
    return _provider
