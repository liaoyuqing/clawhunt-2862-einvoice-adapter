"""逐条跑四条验收标准并输出机器可读证据。

用法（仓库根目录）：
    python scripts/run_acceptance.py

退出码 0 表示四条 AC 全部按预期；任何一条不符退出 1。
输出同时写入 docs/checks/ac-states.log（制表符分隔，便于 grep）。
"""
from __future__ import annotations

import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.domain import is_late_event  # noqa: E402
from app.errors import PROVIDER_ERROR_MAP, map_provider_error  # noqa: E402
from app.models import Invoice, InvoiceApiLog, InvoiceEvent  # noqa: E402
from app.services.callback import applied_event_count  # noqa: E402
from stub.app import STUB_PDF_BYTES  # noqa: E402
from tests.support import build_harness  # noqa: E402

ROWS: list[tuple[str, str, str, str, str]] = []


def record(ac: str, item: str, expected: str, actual: str, passed: bool) -> None:
    ROWS.append((ac, item, expected, actual, "PASS" if passed else "FAIL"))


def check(ac: str, item: str, expected, actual) -> None:
    record(ac, item, str(expected), str(actual), expected == actual)


async def ac1() -> None:
    async with build_harness() as h:
        request_no = h.new_invoice(amount_cents=123400)
        body = {
            "request_no": request_no,
            "amount_cents": 123400,
            "buyer_name": "示例会员企业甲",
            "buyer_tax_no": "91310000MA1FL8XY7K",
            "seller_tax_no": "91310000MA1AB6CD3E",
        }
        r1 = await h.client.post("/api/finance/invoices/issue", json=body)
        check("AC1", "issue_http", 200, r1.status_code)
        check("AC1", "issue_status", "processing", r1.json()["status"])
        check("AC1", "provider_issue_calls", 1, len(h.stub.calls_of("issue")))
        check("AC1", "sign_length", 64, len(str(h.stub.calls_of("issue")[0]["body"]["sign"])))
        check(
            "AC1",
            "secret_not_sent",
            True,
            h.settings.app_secret not in str(h.stub.calls_of("issue")[0]["body"]),
        )

        r2 = await h.client.post(
            "/api/finance/invoices/callback",
            json=h.stub.callback_payload(request_no, "issued"),
        )
        check("AC1", "callback_http", 200, r2.status_code)
        check("AC1", "callback_outcome", "applied", r2.json()["outcome"])
        check("AC1", "callback_status", "issued", r2.json()["status"])

        h.stub.invoices[request_no]["status"] = "issued"
        r3 = await h.client.post(f"/api/finance/invoices/{request_no}/query")
        check("AC1", "query_http", 200, r3.status_code)
        check("AC1", "query_status", "issued", r3.json()["status"])
        check("AC1", "provider_query_calls", 1, len(h.stub.calls_of("query")))

        r4 = await h.client.get(f"/api/finance/invoices/{request_no}/download")
        check("AC1", "download_http", 200, r4.status_code)
        check("AC1", "download_mime", True, r4.headers["content-type"].startswith("application/pdf"))
        check("AC1", "download_bytes", len(STUB_PDF_BYTES), len(r4.content))
        check("AC1", "download_equals_stub", True, r4.content == STUB_PDF_BYTES)

        logs = h.session.query(InvoiceApiLog).filter(InvoiceApiLog.request_no == request_no).all()
        endpoints = sorted({row.endpoint.rsplit("/", 1)[-1] for row in logs})
        check("AC1", "logged_endpoints", "download,issue,query", ",".join(endpoints))
        joined = " ".join(row.request_payload or "" for row in logs)
        check("AC1", "log_tax_masked", True, "91310000MA1FL8XY7K" not in joined)
        check("AC1", "log_tax_mask_form", True, "9131**********XY7K" in joined)
        invoice = h.session.query(Invoice).filter(Invoice.request_no == request_no).one()
        check("AC1", "final_status", "issued", invoice.status)


async def ac2() -> None:
    async with build_harness() as h:
        request_no = h.new_invoice()
        await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 88800,
                "buyer_name": "示例会员企业甲",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
            },
        )
        payload = h.stub.callback_payload(request_no, "issued", event_id="EVT-AC2")
        outcomes = []
        codes = []
        for _ in range(3):
            r = await h.client.post("/api/finance/invoices/callback", json=payload)
            codes.append(r.status_code)
            outcomes.append(r.json().get("outcome") or r.json().get("error_code"))
        check("AC2", "repeat_http_codes", "200,200,200", ",".join(map(str, codes)))
        check("AC2", "repeat_outcomes", "applied,duplicate,duplicate", ",".join(outcomes))
        check("AC2", "applied_event_count", 1, applied_event_count(h.session, request_no))
        events = (
            h.session.query(InvoiceEvent)
            .filter(InvoiceEvent.request_no == request_no, InvoiceEvent.dedup_key.like("%EVT-AC2%"))
            .all()
        )
        check("AC2", "event_rows", 1, len(events))

        bad = dict(payload)
        bad["amount"] = int(bad["amount"]) + 1
        bad["eventId"] = "EVT-AC2-TAMPER"
        r_bad = await h.client.post("/api/finance/invoices/callback", json=bad)
        check("AC2", "tampered_http", 401, r_bad.status_code)
        check("AC2", "tampered_code", "INVOICE_SIGN_INVALID", r_bad.json()["error_code"])

        nosign = h.stub.callback_payload(request_no, "processing", event_id="EVT-AC2-NOSIGN")
        nosign.pop("sign")
        r_nosign = await h.client.post("/api/finance/invoices/callback", json=nosign)
        check("AC2", "missing_sign_http", 401, r_nosign.status_code)
        check("AC2", "missing_sign_code", "INVOICE_SIGN_INVALID", r_nosign.json()["error_code"])

        inv = h.session.query(Invoice).filter(Invoice.request_no == request_no).one()
        check("AC2", "status_after_rejects", "issued", inv.status)
        check("AC2", "applied_after_rejects", 1, applied_event_count(h.session, request_no))


async def ac3() -> None:
    async with build_harness() as h:
        request_no = h.new_invoice()
        await h.client.post(
            "/api/finance/invoices/issue",
            json={
                "request_no": request_no,
                "amount_cents": 77700,
                "buyer_name": "示例会员企业甲",
                "buyer_tax_no": "91310000MA1FL8XY7K",
                "seller_tax_no": "91310000MA1AB6CD3E",
            },
        )
        r1 = await h.client.post(
            "/api/finance/invoices/callback",
            json=h.stub.callback_payload(request_no, "issued", event_id="EVT-AC3-ISSUED"),
        )
        check("AC3", "first_outcome", "applied", r1.json()["outcome"])
        check("AC3", "first_status", "issued", r1.json()["status"])

        r2 = await h.client.post(
            "/api/finance/invoices/callback",
            json=h.stub.callback_payload(request_no, "processing", event_id="EVT-AC3-LATE"),
        )
        check("AC3", "late_outcome", "ignored_stale", r2.json()["outcome"])
        check("AC3", "late_reported_status", "issued", r2.json()["status"])

        inv = h.session.query(Invoice).filter(Invoice.request_no == request_no).one()
        check("AC3", "final_db_status", "issued", inv.status)
        stale = (
            h.session.query(InvoiceEvent)
            .filter(InvoiceEvent.request_no == request_no, InvoiceEvent.dedup_key.like("%EVT-AC3-LATE%"))
            .one()
        )
        check("AC3", "stale_event_applied", False, stale.applied)
        check("AC3", "stale_event_audited", True, "迟到事件" in (stale.note or ""))
        check("AC3", "applied_events", 1, applied_event_count(h.session, request_no))

        h.stub.invoices[request_no]["status"] = "processing"
        r3 = await h.client.post(f"/api/finance/invoices/{request_no}/query")
        check("AC3", "query_no_regress", "issued", r3.json()["status"])
        check("AC3", "rank_guard", True, is_late_event("issued", "processing"))


async def ac4() -> None:
    codes = sorted(PROVIDER_ERROR_MAP)
    check("AC4", "mapping_size_ge_10", True, len(codes) >= 10)
    check("AC4", "mapping_size_value", len(codes), len(codes))
    check("AC4", "distinct_internal_codes_ge_10", True, len(set(PROVIDER_ERROR_MAP.values())) >= 10)
    for code in codes:
        err = map_provider_error(code, "服务商原文")
        record(
            "AC4",
            f"map_{code}",
            f"{PROVIDER_ERROR_MAP[code].value}/{err.http_status}",
            f"{err.code.value}/{err.http_status}",
            err.code is PROVIDER_ERROR_MAP[code],
        )

    async with build_harness() as h:
        from app.adapters.base import IssueRequest
        from app.errors import InvoiceAPIError

        for code in codes:
            try:
                await h.provider.issue(
                    IssueRequest(
                        request_no=f"ERR-{code}-DEMO",
                        amount_cents=100,
                        buyer_name="示例会员企业甲",
                        buyer_tax_no="91310000MA1FL8XY7K",
                        seller_tax_no="91310000MA1AB6CD3E",
                    ),
                    session=h.session,
                )
                record("AC4", f"e2e_{code}", PROVIDER_ERROR_MAP[code].value, "(no exception)", False)
            except InvoiceAPIError as exc:
                record(
                    "AC4",
                    f"e2e_{code}",
                    PROVIDER_ERROR_MAP[code].value,
                    exc.code.value,
                    exc.code is PROVIDER_ERROR_MAP[code],
                )


async def main() -> int:
    await ac1()
    await ac2()
    await ac3()
    await ac4()

    out = pathlib.Path(__file__).resolve().parents[1] / "docs" / "checks" / "ac-states.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = ["AC\tITEM\tEXPECTED\tACTUAL\tRESULT"]
    lines += ["\t".join(row) for row in ROWS]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    for row in ROWS:
        if row[4] != "PASS":
            print("FAIL\t" + "\t".join(row))
    passed = sum(1 for r in ROWS if r[4] == "PASS")
    print(f"checks={len(ROWS)} pass={passed} fail={len(ROWS) - passed}")
    print(f"evidence={out}")
    return 0 if passed == len(ROWS) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
