# clawhunt-2862 · 数电发票服务商 HTTP 适配器与异步回调

会员空间平台「回款与开票对接」模块的发票适配层：在统一适配协议下实现
`HttpInvoiceProvider`（国内数电发票开放平台通用模式），配套异步回调端点、
接口桩、错误码映射表、接口流水与到期清理。

本仓库是工单 **clawhunt-2862** 的交付物，全流程可在单机离线复跑：服务商由
`stub/` 的接口桩模拟，数据库默认内存 SQLite，也可切到 PostgreSQL 16。

## 一条命令复跑

```
python scripts/verify.py
```

预期输出：`54 passed`、`checks=72 pass=72 fail=0`、`全部通过：pytest 全绿 + 四条 AC 全 PASS。`，退出码 0。

（等价的两条独立命令是 `python -m pytest -q` 与 `python scripts/run_acceptance.py`；Windows PowerShell 5.1 不支持 `&&`，所以一条命令复跑走 `scripts/verify.py`。）

## 本机实测版本

`requirements.txt` 用区间约束（不死锁版本），本机实际跑通的组合是：

python 3.11.9 / fastapi 0.165.2 / httpx 0.29.0 / SQLAlchemy 2.1.10 / alembic 1.20.1 / psycopg 3.3.9 / pytest 8.4.2 / pytest-asyncio 1.5.0。

PostgreSQL 侧本机实测为 PostgreSQL 16.16。

## 目录

```
app/
  adapters/base.py            适配协议 IssueRequest / InvoiceSnapshot / InvoiceProvider
  adapters/http_provider.py   HttpInvoiceProvider：签名、四个调用、错误映射、流水落库
  api/routes_invoices.py      开票 / 查询 / 红冲 / 下载 / 详情
  api/routes_callback.py      POST /api/finance/invoices/callback
  services/callback.py        验签、幂等、乱序保护、事件落库
  services/invoice_service.py 业务编排（只依赖协议，换服务商不改）
  domain.py                   状态机与迟到判定
  errors.py                   服务商码 → 内部统一错误码（单一事实源）
  masking.py                  税号中间位脱敏、敏感键脱敏
  models.py                   invoices / invoice_events / invoice_api_logs
  tasks/cleanup.py            180 天到期清理
stub/app.py                   服务商接口桩（四调用 + 按码强制失败）
alembic/                      迁移（连接串只从环境变量读）
tests/                        AC1–AC4 与伴随能力测试
scripts/run_acceptance.py     逐条 AC 取证，输出 docs/checks/ac-states.log
scripts/export_error_table.py 导出 docs/error-codes.md
docs/checks/                  证据目录
```

## 环境变量

只从环境变量读，仓库内不含任何默认凭据。

| 变量 | 必需 | 说明 |
| --- | --- | --- |
| `INVOICE_APP_KEY` | 是 | 服务商分配的 appKey，走请求头 `X-Invoice-App-Key` |
| `INVOICE_APP_SECRET` | 是 | 服务商分配的 appSecret，只用于本地 HMAC-SHA256，不出站 |
| `INVOICE_PROVIDER_BASE_URL` | 是 | 服务商网关地址（接入真实服务商时改这里） |
| `INVOICE_DATABASE_URL` | 是 | SQLAlchemy 连接串（生产为 PostgreSQL 16） |
| `INVOICE_INTERNAL_SERVICE_TOKEN` | 否 | 平台内部调用方校验用，留空则不校验 |
| `INVOICE_CALLBACK_SKEW_SECONDS` | 否 | 回调时间戳允许偏差，默认 300 |
| `INVOICE_LOG_RETENTION_DAYS` | 否 | 接口流水保留天数，默认 180 |
| `INVOICE_NONCE_TTL_SECONDS` | 否 | nonce 去重窗口，默认 600 |
| `INVOICE_HTTP_TIMEOUT_SECONDS` | 否 | 出站超时，默认 10 |
| `INVOICE_TEST_DATABASE_URL` | 否 | 测试用库；不设则用内存 SQLite |

`.env.example` 只列键名不含值；本仓库不提交 `.env`。

## 签名算法

1. 取业务参数，丢弃空值与 `sign` 自身；
2. 追加 `timestamp`（秒级整数）与 `nonce`（32 位十六进制随机串）；
3. 参数名 ASCII 升序排序，`k=v` 用 URL 编码后以 `&` 连接，得到待签串；
4. `sign = hex(HMAC_SHA256(app_secret, 待签串))`，小写 64 位十六进制；
5. appKey 走请求头，不参与待签串；appSecret 从不出现在请求体、日志或响应里。

回调端点用同一规则验签；`timestamp` 超出 `INVOICE_CALLBACK_SKEW_SECONDS` 判
`INVOICE_TIMESTAMP_EXPIRED`（401）。己方重放由 `(request_no, dedup_key)` 唯一
约束与事件的 `dedup_key` 双重兜底。

## 四个调用与端点

| 动作 | 服务商路径 | 本系统端点 |
| --- | --- | --- |
| 开票 | `POST /api/v1/einvoice/issue` | `POST /api/finance/invoices/issue` |
| 查询 | `POST /api/v1/einvoice/query` | `POST /api/finance/invoices/{request_no}/query` |
| 红冲 | `POST /api/v1/einvoice/red-flush` | `POST /api/finance/invoices/{request_no}/red-flush` |
| 下载 | `POST /api/v1/einvoice/download` | `GET /api/finance/invoices/{request_no}/download` |
| 回调 | — | `POST /api/finance/invoices/callback` |

回调响应体：`{"success": true, "outcome": "applied|duplicate|ignored_stale",
"request_no": ..., "status": ..., "applied": bool}`；验签失败返回 401 与
`{"success": false, "error_code": "INVOICE_SIGN_INVALID"}`。

## 状态机与乱序保护

状态级别：`pending 10 < processing 20 < issued 30 < red_flushing 40 <
red_flushed 50 < failed 90`。规则：**只允许沿级别单调推进**，到达级别小于等于
当前级别的事件记 `applied=false` 并写入审计备注，业务字段不动。因此
`issued` 之后迟到的 `processing` 不会覆盖，`red_flushed` 之后迟到的 `issued`
同样不会回退，主动查询回填也走同一判定。

## 错误码映射

16 条服务商码映射到 15 个内部码（含 1 条兜底 `INVOICE_UNKNOWN`），表在
`app/errors.py` 的 `PROVIDER_ERROR_MAP`，导出见 `docs/error-codes.md`。每条都有
单元断言与端到端断言：`request_no` 命名成 `ERR-<服务商码>-*` 时接口桩强制返回该
码，适配器必须抛出对应内部码。

## 接口流水与保留

每次出站写一条 `invoice_api_logs`：请求/响应 JSON 经 `app/masking.py` 脱敏，
购方税号保留前 4 后 4（`9131**********XY7K`），`sign` 中段打码，`appSecret` 置 `***`。
`expires_at = created_at + 180 天`，`app/tasks/cleanup.py` 的 `run_cleanup()` 按该
字段分批物理删除；生产由平台调度按日调用，模块内不内嵌调度器。

## 测试

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_ac1_full_flow.py` | AC1 全链路与状态序列 |
| `tests/test_ac2_callback_verify_and_idempotency.py` | AC2 验签 401、重复 3 次只更新 1 次 |
| `tests/test_ac3_out_of_order.py` | AC3 乱序：issued 不被迟到 processing 覆盖 |
| `tests/test_ac4_error_mapping.py` | AC4 映射表 ≥10 条且逐条端到端 |
| `tests/test_logs_and_cleanup.py` | 脱敏形态、180 天过期、清理只删过期 |
| `tests/test_signature.py` | 签名顺序无关、篡改拒绝、配置缺失报错 |

跑真实 PostgreSQL 16：

```
set INVOICE_TEST_DATABASE_URL=<连接串>
python -m pytest -q
```

迁移：

```
python -m alembic upgrade head
```

`alembic/env.py` 只从 `INVOICE_DATABASE_URL` 取连接串，`alembic.ini` 里没有 URL。

## 对接点

1. **服务商网关**：`INVOICE_PROVIDER_BASE_URL`。四个路径按国内数电发票开放平台
   通用形态实现，换成具体服务商时只需改 `app/adapters/http_provider.py` 的
   `*_PATH` 常量与 `stub/app.py` 的字段名，业务层不动。
2. **回调地址**：把 `{本系统域名}/api/finance/invoices/callback` 报备给服务商；
   验签密钥即 `INVOICE_APP_SECRET`。
3. **上游开票申请**：`POST /api/finance/invoices/issue` 的入参由订单/回款工单
   提供（`request_no` 用业务单号，天然幂等）。
4. **Org/Site 上下文**：`org_id`、`site_id` 由调用方带入，用于多租户隔离与流水归档。
5. **未接入的真实依赖**：真实服务商账号与网关地址。本项目用 `stub/` 接口桩
   按同一协议验证，签名、幂等、乱序、错误码翻译在桩上都能被真实触发。

## 边界与失败用例

- 缺 `sign`、签名不匹配、`appKey` 无效、时间戳过期 → 401，且不写业务字段；
- 同一 `dedup_key` 重复投递 → 200 `duplicate`，业务字段不变；
- 迟到事件 → 200 `ignored_stale`，写审计事件但 `applied=false`；
- 服务商超时/连接失败 → `INVOICE_PROVIDER_UNAVAILABLE`（503，可重试）；
- 未登记服务商码 → `INVOICE_UNKNOWN`（502），保留原始 code 供排查；
- 红冲非 `issued` → `INVOICE_RED_FLUSH_FORBIDDEN`（409）；
- 非 `issued`/`red_flushed` 下载 → `INVOICE_DOWNLOAD_NOT_READY`（409，可重试）。

## 已知缺口

- 真实服务商未接入：字段名与错误码取自通用形态，接入时需按对方文档校正映射表；
- 回调端点未做 IP 白名单与限流，依赖网关侧策略（本单范围外）；
- `run_cleanup()` 需要外部调度触发，仓库不内嵌调度器。
