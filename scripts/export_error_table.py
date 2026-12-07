"""把错误码映射表导出成 Markdown（README 与正文引用同一个来源）。"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app.errors import mapping_rows  # noqa: E402


def main() -> int:
    rows = mapping_rows()
    lines = [
        "# 服务商错误码映射表",
        "",
        "由 scripts/export_error_table.py 生成，数据源是 app/errors.py 的",
        "PROVIDER_ERROR_MAP；测试逐条断言，不允许手改本文。",
        "",
        f"共 {len(rows)} 条。",
        "",
        "| 服务商 code | 内部统一错误码 | HTTP | 可重试 | 说明 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            "| {provider_code} | {internal_code} | {http_status} | {retryable} | {message} |".format(**row)
        )
    lines.append("")
    out = pathlib.Path(__file__).resolve().parents[1] / "docs" / "error-codes.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out} rows={len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
