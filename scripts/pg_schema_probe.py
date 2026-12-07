"""Schema 自检（只读）：列出当前库里的 schema 与 alembic_version 状态。"""
from __future__ import annotations

import os

from sqlalchemy import create_engine, text


def main() -> int:
    url = os.environ["INVOICE_DATABASE_URL"]
    engine = create_engine(url)
    with engine.connect() as conn:
        rows = conn.execute(text("select nspname from pg_namespace where nspname not like 'pg_%' order by 1")).scalars().all()
        print("schemas:", rows)
        try:
            ver = conn.execute(text("select version_num from alembic_version")).scalars().all()
            print("alembic_version:", ver)
        except Exception as exc:
            print("alembic_version: none (", type(exc).__name__, ")")
        tables = conn.execute(text("select tablename from pg_tables where schemaname='public' order by 1")).scalars().all()
        print("public tables:", tables)
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
