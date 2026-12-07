"""一条命令复跑全部验证：pytest 全量 + 逐条 AC 取证。

用法（仓库根目录，任意 shell）：
    python scripts/verify.py

退出码 0 表示测试全绿且四条 AC 全部按预期；否则为 1。
数据库默认内存 SQLite；设置 INVOICE_TEST_DATABASE_URL 可切到 PostgreSQL。
"""
from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run(label: str, argv: list[str]) -> int:
    print(f"==> {label}: " + " ".join(argv))
    proc = subprocess.run(argv, cwd=str(ROOT))
    print(f"<== {label} exit={proc.returncode}")
    return proc.returncode


def main() -> int:
    py = sys.executable
    code = run("pytest", [py, "-m", "pytest", "-q"])
    if code != 0:
        print("测试未全绿，跳过 AC 取证。")
        return 1
    code = run("acceptance", [py, "scripts/run_acceptance.py"])
    if code != 0:
        print("AC 取证存在 FAIL，见 docs/checks/ac-states.log。")
        return 1
    print("全部通过：pytest 全绿 + 四条 AC 全 PASS。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
