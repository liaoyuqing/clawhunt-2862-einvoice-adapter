"""数电发票服务商接口桩：按与 HttpInvoiceProvider 相同的协议实现四个调用。

用途：在没有真实服务商账号的前提下跑通全流程（开票 → 回调 → 查询 → 下载），
并可按需返回指定错误码，验证映射表。它不是生产实现，不落数据库。
"""
from stub.app import STUB_PDF_BYTES, StubState, create_stub_app, stub_asgi

__all__ = ["STUB_PDF_BYTES", "StubState", "create_stub_app", "stub_asgi"]
