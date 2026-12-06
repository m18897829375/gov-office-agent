# -*- coding: utf-8 -*-
"""逐条 md5 对照（P1-1 证据）：两个 results.jsonl 的每条行做 md5，报告是否逐条一致。

逐条行 md5 = md5(json.dumps(row, ensure_ascii=False))——评分器写盘用的就是这一串，
且 json.loads 保留键序，故「重放一遍再 dumps」与原行字节等价（脚本会同时校验这一点）。

用法：
  python _wp11_scorer/probe/compare_rows.py A.jsonl B.jsonl [--json out.json] [--label 说明]
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def load(path: Path) -> list[tuple[str, dict]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rows.append((line, json.loads(line)))
    return rows


def row_md5(row: dict, raw: str) -> tuple[str, bool]:
    """返回 (md5, 重放是否字节一致)。"""
    replay = json.dumps(row, ensure_ascii=False)
    return hashlib.md5(replay.encode("utf-8")).hexdigest(), (replay == raw)


def diff_fields(a: dict, b: dict) -> list[str]:
    keys = sorted(set(a) | set(b))
    out = []
    for k in keys:
        if a.get(k, "<absent>") != b.get(k, "<absent>"):
            out.append(k)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--json", default="")
    ap.add_argument("--label", default="")
    a = ap.parse_args()

    pa, pb = Path(a.a), Path(a.b)
    ra, rb = load(pa), load(pb)

    def build(rows):
        d = {}
        for raw, row in rows:
            h, byte_ok = row_md5(row, raw)
            d[row["id"]] = (h, byte_ok, row)
        return d

    ma, mb = build(ra), build(rb)

    only_a = sorted(set(ma) - set(mb))
    only_b = sorted(set(mb) - set(ma))
    same, diff = [], []
    for pid in sorted(set(ma) & set(mb)):
        if ma[pid][0] == mb[pid][0]:
            same.append(pid)
        else:
            diff.append({"id": pid, "md5_a": ma[pid][0], "md5_b": mb[pid][0],
                         "fields_diff": diff_fields(ma[pid][2], mb[pid][2])})
    replay_bad_a = sum(1 for v in ma.values() if not v[1])
    replay_bad_b = sum(1 for v in mb.values() if not v[1])

    rep = {
        "label": a.label,
        "a": str(pa), "b": str(pb),
        "a_sha256": hashlib.sha256(pa.read_bytes()).hexdigest(),
        "b_sha256": hashlib.sha256(pb.read_bytes()).hexdigest(),
        "a_rows": len(ra), "b_rows": len(rb),
        "identical_rows": len(same), "differing_rows": len(diff),
        "only_in_a": only_a, "only_in_b": only_b,
        "replay_not_byte_equal": {"a": replay_bad_a, "b": replay_bad_b},
        "per_row_md5_equal": sorted(same),
        "differing_detail": diff,
        "verdict": ("PASS 逐条 md5 全部一致"
                    if not diff and not only_a and not only_b
                    else "FAIL 存在逐条差异"),
    }
    print(f"[{a.label or 'compare'}] {pa.name} vs {pb.name}")
    print(f"  行数 {len(ra)} / {len(rb)}；md5 一致 {len(same)} 条；不一致 {len(diff)} 条；"
          f"仅 A {len(only_a)}；仅 B {len(only_b)}")
    print(f"  文件 sha256 A={rep['a_sha256'][:16]}… B={rep['b_sha256'][:16]}…")
    print(f"  重放字节不一致行数 A={replay_bad_a} B={replay_bad_b}（应为 0）")
    for d in diff[:10]:
        print(f"  DIFF {d['id']} fields={d['fields_diff']}")
    print(f"  结论：{rep['verdict']}")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n",
                                encoding="utf-8")
        print(f"  -> {a.json}")
    return 0 if not diff and not only_a and not only_b else 1


if __name__ == "__main__":
    raise SystemExit(main())
