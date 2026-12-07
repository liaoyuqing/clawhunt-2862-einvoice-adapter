"""伴随能力：invoice_api_logs 脱敏 + 180 天到期清理（本单范围明确要求）。"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.adapters.base import IssueRequest
from app.masking import mask_tax_no, redact
from app.models import InvoiceApiLog
from app.tasks.cleanup import DEFAULT_RETENTION_DAYS, run_cleanup
from tests.support import build_harness



def test_mask_keeps_head_and_tail_only() -> None:
    assert mask_tax_no("91310000MA1FL8XY7K") == "9131**********XY7K"
    assert mask_tax_no("12345678") == "********"
    assert mask_tax_no("") == ""
    assert mask_tax_no(None) is None


def test_redact_nested_tax_numbers() -> None:
    payload = {
        "buyerTaxNo": "91310000MA1FL8XY7K",
        "items": [{"buyer_tax_no": "91310000MA1FL8XY7K", "amount": 100}],
        "appSecret": "should-not-leak",
        "sign": "deadbeef-sign-for-redaction-test",
    }
    out = redact(payload)
    assert out["buyerTaxNo"] == "9131**********XY7K"
    assert out["items"][0]["buyer_tax_no"] == "9131**********XY7K"
    assert out["appSecret"] == "***"
    assert out["sign"] != payload["sign"]
    # 入参不被就地修改
    assert payload["buyerTaxNo"] == "91310000MA1FL8XY7K"


async def test_api_log_expires_after_180_days() -> None:
    async with build_harness() as h:
        await h.provider.issue(
            IssueRequest(
                request_no="REQ-LOG-1",
                amount_cents=9900,
                buyer_name="示例会员企业甲",
                buyer_tax_no="91310000MA1FL8XY7K",
                seller_tax_no="91310000MA1AB6CD3E",
            ),
            session=h.session,
        )
        row = h.session.query(InvoiceApiLog).filter(InvoiceApiLog.request_no == "REQ-LOG-1").one()
        delta = row.expires_at - row.created_at
        assert delta.days == DEFAULT_RETENTION_DAYS == 180
        assert "91310000MA1FL8XY7K" not in (row.request_payload or "")
        assert "9131**********XY7K" in (row.request_payload or "")


async def test_cleanup_purges_only_expired() -> None:
    async with build_harness() as h:
        now = datetime(2026, 12, 7, tzinfo=timezone.utc)
        zero = uuid.UUID(int=0)
        fresh = InvoiceApiLog(
            org_id=zero,
            site_id=zero,
            request_no="REQ-FRESH",
            direction="outbound",
            endpoint="/api/v1/einvoice/query",
            expires_at=now + timedelta(days=179),
            created_at=now,
        )
        stale = InvoiceApiLog(
            org_id=zero,
            site_id=zero,
            request_no="REQ-STALE",
            direction="outbound",
            endpoint="/api/v1/einvoice/query",
            expires_at=now - timedelta(days=1),
            created_at=now - timedelta(days=181),
        )
        h.session.add_all([fresh, stale])
        h.session.commit()

        result = run_cleanup(h.session, now=now)
        assert result.purged == 1
        remaining = {r.request_no for r in h.session.query(InvoiceApiLog).all()}
        assert "REQ-FRESH" in remaining
        assert "REQ-STALE" not in remaining