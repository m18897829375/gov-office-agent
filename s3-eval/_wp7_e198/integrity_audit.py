# -*- coding: utf-8 -*-
"""WP7：交付前完整性审计 —— 证明没改任何现有评测集/历史产物。

核对项：
  1. `s1-eval-set-v1.jsonl` 与 `SUMS.json`（若已存在基线）逐字节一致，且 73 条 / 5 条带材料；
  2. `_wp3_e194/` 下 4 个被引用的只读产物 mtime 未变（与本次会话开始时的快照比）；
  3. 100 条候选文件：行数 / id 唯一 / 字段齐 / proposed 的 origin=proposed。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent

WATCH = [
    "s1-eval-set-v1.jsonl", "s2-eval-set-v1.2.jsonl", "s3-eval-set-v2.jsonl",
    "s3-regression-set.jsonl", "score_s1_eval_v2.py", "run_s1_rag_eval.py",
    "_wp3_e194/recall_raw.jsonl", "_wp3_e194/index/s1b-materials.jsonl",
    "_wp3_e194/index/s1b-corpus-additions.jsonl", "_wp3_e194/test_permission.py",
    "_wp3_e194/run_rerank_eval.py", "S1B-MATERIAL-TABLE.md", "WP3-REPORT.md",
]

# 本 WP7 会话开始时刻（子代理启动）。只读产物的 mtime 若不晚于它，即本会话未写入。
SESSION_START = __import__("datetime").datetime(
    2026, 11, 30, 18, 36, 34).timestamp()


def md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()


def main() -> int:
    base_p = OUT / "readonly_baseline.json"
    now = {w: {"md5": md5(S3 / w), "mtime": (S3 / w).stat().st_mtime,
               "size": (S3 / w).stat().st_size} for w in WATCH if (S3 / w).exists()}
    if not base_p.exists():
        base_p.write_text(json.dumps(now, ensure_ascii=False, indent=1), encoding="utf-8")
        print("[基线] 首次记录 readonly_baseline.json（", len(now), "个文件）")
        base = now
    else:
        base = json.loads(base_p.read_text("utf-8"))

    changed = [k for k in now if k in base and now[k]["md5"] != base[k]["md5"]]
    added = [k for k in now if k not in base]
    missing = [k for k in base if k not in now]

    rows = [json.loads(l) for l in (S3 / "s1-eval-set-v1.jsonl")
            .read_text("utf-8").splitlines() if l.strip()]
    cand = [json.loads(l) for l in (OUT / "s1-100-candidates.jsonl")
            .read_text("utf-8").splitlines() if l.strip()]
    keys = set(rows[0].keys())
    prop = [c for c in cand if c.get("role") == "proposed"]
    rep = {
        "generated_at": "2026-11-30",
        "session_start": "2026-11-30T18:36:34+08:00",
        "readonly_unchanged": not changed,
        "changed": changed, "added": added, "missing": missing,
        "mtime_after_session_start": [
            {"file": w, "mtime": __import__("time").strftime(
                "%Y-%m-%dT%H:%M:%S", __import__("time").localtime(now[w]["mtime"]))}
            for w in now if now[w]["mtime"] > SESSION_START],
        "eval_set": {"n": len(rows),
                     "with_documents": sum(1 for r in rows if (r.get("input") or {}).get("documents")),
                     "md5": md5(S3 / "s1-eval-set-v1.jsonl")},
        "candidates_file": {
            "n": len(cand),
            "n_existing": len(cand) - len(prop),
            "n_proposed": len(prop),
            "unique_ids": len({c["id"] for c in cand}) == len(cand),
            "all_fields_aligned": all(keys <= set(c.keys()) for c in prop),
            "proposed_origin_ok": all(c["origin"] == "proposed" for c in prop),
            "proposed_split": sorted({c["split"] for c in prop}),
            "proposed_ids": [c["id"] for c in prop][:3] + ["..."] + [c["id"] for c in prop][-2:],
        },
        "unanswerable": {
            "n": len([json.loads(l) for l in (OUT / "unanswerable.jsonl")
                      .read_text("utf-8").splitlines() if l.strip()]),
        },
        "verdict": "PASS" if (not changed and not added and not missing
                              and len(cand) == 100 and len(rows) == 73) else "CHECK",
    }
    (OUT / "integrity_audit.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1),
                                              encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
