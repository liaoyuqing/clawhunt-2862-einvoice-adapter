"""为本次交付创建独立 schema（不碰 public 下其它工单的表）。"""
from __future__ import annotations

import os

from sqlalchemy import create_engine, text

SCHEMA = os.environ.get("INVOICE_DB_SCHEMA", "fin2862")


def main() -> int:
    base = os.environ["INVOICE_DATABASE_URL"].split("?")[0]
    engine = create_engine(base)
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"'))
    engine.dispose()
    print(f"schema ready: {SCHEMA}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
