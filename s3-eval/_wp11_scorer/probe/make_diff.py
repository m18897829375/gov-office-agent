# -*- coding: utf-8 -*-
"""生成 P1 补丁的 sha256 前后对照 + unified diff（项目非 git，用 difflib）。"""
from __future__ import annotations

import hashlib
import difflib
from pathlib import Path

S3 = Path(__file__).resolve().parents[2]
ORIG = S3 / "_wp11_scorer" / "backup" / "score_s1_eval_v2.py.orig"
CUR = S3 / "score_s1_eval_v2.py"
OUT_DIFF = S3 / "_wp11_scorer" / "backup" / "score_s1_eval_v2.diff"
OUT_SHA = S3 / "_wp11_scorer" / "backup" / "SHA256.txt"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    a = ORIG.read_text(encoding="utf-8").splitlines(keepends=True)
    b = CUR.read_text(encoding="utf-8").splitlines(keepends=True)
    diff = list(difflib.unified_diff(a, b, fromfile="_wp11_scorer/backup/score_s1_eval_v2.py.orig",
                                     tofile="score_s1_eval_v2.py（P1 补丁后）", n=3))
    OUT_DIFF.write_text("".join(diff), encoding="utf-8")
    added = sum(1 for l in diff if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in diff if l.startswith("-") and not l.startswith("---"))
    OUT_SHA.write_text(
        "# P1 补丁 sha256 前后对照（score_s1_eval_v2.py）\n"
        f"before  {sha(ORIG)}  _wp11_scorer/backup/score_s1_eval_v2.py.orig\n"
        f"after   {sha(CUR)}  score_s1_eval_v2.py\n"
        f"自检    {'一致（未改？）' if sha(ORIG) == sha(CUR) else '已变更（预期）'}\n"
        f"diff    行数 +{added} / -{removed}（unified, n=3）\n"
        f"备份时间 {__import__('time').strftime('%Y-%m-%dT%H:%M:%S')}\n"
        "\n# 未改动的只读输入（对照用）\n",
        encoding="utf-8")
    for p in (S3 / "_wp7_e198" / "run_s1_rag_eval_wp7.py", S3 / "run_s1_rag_eval.py",
              S3 / "score_agent_eval_v5.py", S3 / "s1-eval-set-v1.jsonl",
              S3 / "_wp10_refusal" / "run-set" / "eval-37-refusal.jsonl",
              S3 / "_wp10_refusal" / "agent-score-refusal-37.jsonl"):
        if p.exists():
            with OUT_SHA.open("a", encoding="utf-8") as f:
                f.write(f"{sha(p)}  {p.relative_to(S3)}\n")
    print(f"before {sha(ORIG)}\nafter  {sha(CUR)}\ndiff +{added}/-{removed} -> {OUT_DIFF}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
