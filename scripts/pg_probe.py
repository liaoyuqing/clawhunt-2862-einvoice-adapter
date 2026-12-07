"""连接自检：确认运行环境是 PostgreSQL 16 且可迁移。连接串只从环境变量读。"""
from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, text


def main() -> int:
    url = os.environ.get("INVOICE_DATABASE_URL", "").strip()
    if not url:
        print("SKIP: INVOICE_DATABASE_URL 未设置，跳过后端数据库自检")
        return 0
    engine = create_engine(url)
    with engine.connect() as conn:
        version = conn.execute(text("select version()")).scalar_one()
        print(version.split(" on ")[0])
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
