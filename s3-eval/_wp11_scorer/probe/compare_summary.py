# -*- coding: utf-8 -*-
"""summary 对照：递归比较两个 summary.json，列出「值变了的键」与「新增/删除的键」。

用途（P1-1 证据）：证明修复只**新增** n/a 相关字段，没有改动任何既有指标值。
用法：
  python _wp11_scorer/probe/compare_summary.py A-summary.json B-summary.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def walk(a, b, path="$", out=None):
    if out is None:
        out = {"changed": [], "added": [], "removed": []}
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            p = f"{path}.{k}"
            if k not in a:
                out["added"].append(p)
            elif k not in b:
                out["removed"].append(p)
            else:
                walk(a[k], b[k], p, out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out["changed"].append((path, f"len {len(a)}→{len(b)}"))
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                walk(x, y, f"{path}[{i}]", out)
    else:
        if a != b:
            out["changed"].append((path, f"{a!r} → {b!r}"))
    return out


def main() -> int:
    a = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    b = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    d = walk(a, b)
    print(f"A={sys.argv[1]}\nB={sys.argv[2]}")
    print(f"值变更 {len(d['changed'])} 处；新增键 {len(d['added'])} 个；删除键 {len(d['removed'])} 个")
    for p, v in d["changed"][:40]:
        print(f"  CHANGED {p}: {v}")
    for p in d["added"][:60]:
        print(f"  ADDED   {p}")
    for p in d["removed"][:20]:
        print(f"  REMOVED {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
