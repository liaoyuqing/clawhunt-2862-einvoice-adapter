# 服务商错误码映射表

由 scripts/export_error_table.py 生成，数据源是 app/errors.py 的
PROVIDER_ERROR_MAP；测试逐条断言，不允许手改本文。

共 15 条。

| 服务商 code | 内部统一错误码 | HTTP | 可重试 | 说明 |
| --- | --- | --- | --- | --- |
| 1001 | INVOICE_SIGN_INVALID | 401 | False | 服务商签名校验失败 |
| 1002 | INVOICE_AUTH_FAILED | 401 | False | appKey 无效或已停用 |
| 1003 | INVOICE_TIMESTAMP_EXPIRED | 401 | False | 请求时间戳超出允许窗口 |
| 1004 | INVOICE_REPLAY_DETECTED | 409 | False | nonce 已使用过，判定为重放 |
| 2001 | INVOICE_PARAM_INVALID | 400 | False | 请求参数缺失或格式不合法 |
| 2002 | INVOICE_NOT_FOUND | 404 | False | 服务商侧不存在该发票或请求号 |
| 2003 | INVOICE_STATE_CONFLICT | 409 | False | 发票当前状态不允许该操作 |
| 2004 | INVOICE_AMOUNT_MISMATCH | 422 | False | 金额与订单不一致 |
| 2005 | INVOICE_TAX_NO_INVALID | 422 | False | 购方税号校验不通过 |
| 2006 | INVOICE_SELLER_NOT_REGISTERED | 422 | False | 销方未在服务商完成备案 |
| 3001 | INVOICE_QUOTA_EXCEEDED | 429 | True | 开票额度超限，可隔日重试 |
| 3002 | INVOICE_RED_FLUSH_FORBIDDEN | 409 | False | 该发票不允许红冲 |
| 4001 | INVOICE_DOWNLOAD_NOT_READY | 409 | True | 版式文件尚未生成，稍后重试 |
| 5001 | INVOICE_PROVIDER_BUSY | 503 | True | 服务商限流或繁忙 |
| 5002 | INVOICE_PROVIDER_UNAVAILABLE | 503 | True | 服务商不可用或超时 |
