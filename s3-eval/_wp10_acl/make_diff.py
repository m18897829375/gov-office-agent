# -*- coding: utf-8 -*-
"""生成「改前 / 改后」的 run_s1_rag_eval.py 统一 diff（WP10 交付物之一）。

    python _wp10_acl/make_diff.py

产物：`_wp10_acl/ACL-LOOP.diff`（unified，n=4，可直接 `git apply` 到备份副本上复核）
"""
from __future__ import annotations

import difflib
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
BAK = HERE / "backup" / "run_s1_rag_eval.py.bak"
CUR = S3 / "run_s1_rag_eval.py"
OUT = HERE / "ACL-LOOP.diff"


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    a = BAK.read_text(encoding="utf-8").splitlines(keepends=True)
    b = CUR.read_text(encoding="utf-8").splitlines(keepends=True)
    out = "".join(difflib.unified_diff(
        a, b, fromfile="run_s1_rag_eval.py.bak（改前，WP7 交付版）",
        tofile="run_s1_rag_eval.py（改后，WP10 接线版）", n=4))
    OUT.write_text(out, encoding="utf-8")
    added = sum(1 for x in out.splitlines() if x.startswith("+") and not x.startswith("+++"))
    removed = sum(1 for x in out.splitlines() if x.startswith("-") and not x.startswith("---"))
    print(f"diff: +{added} / -{removed} 行 -> {OUT}")
    print(f"改前 sha256: {sha256(BAK)}")
    print(f"改后 sha256: {sha256(CUR)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
