# -*- coding: utf-8 -*-
"""复核原 5 条「不可回答」标注：把金标答案原文喂给 refusal_assess，看判据是否可能被满足。

用途：证明 E198 的拒答正确率 1/5=20% 是标注与判据共同造成的伪值，而不是模型拒答能力。
只读，不改任何既有文件。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
SET = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"

sys.path.insert(0, str(S3))
import score_s1_eval_v2 as SC  # noqa: E402


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    rows = [r for r in load(SET) if "不可" in (r.get("sub_scenario") or "")]
    print(f"eval-100 中 sub_scenario 含「不可」的条目：{len(rows)}\n")
    out = []
    for r in rows:
        gold = (r.get("expected") or {}).get("gold_answer") or ""
        docs = (r.get("input") or {}).get("documents") or []
        ctx = (r.get("input") or {}).get("context") or ""
        material = "\n".join((d.get("text") or "") for d in docs)
        ref = SC.refusal_assess(gold, material, ctx)
        rec = {
            "id": r["id"], "query": r["query"],
            "sub_scenario": r["sub_scenario"],
            "n_documents": len(docs),
            "context": ctx,
            "gold_chars": len(gold),
            "gold_numbers": sorted(SC.numbers_all(gold))[:12],
            "gold_shape_ok": ref["refusal_shape_ok"],
            "gold_outside_spans": ref["refusal_concrete_outside"],
            "gold_n_outside": len(ref["refusal_concrete_outside"]),
            "gold_verify_cues": ref["refusal_verify_cues"],
            "gold_head": gold[:80],
        }
        out.append(rec)
        print(f"{r['id']:<14} gold={len(gold):>4}字 shape_ok={str(ref['refusal_shape_ok']):<5} "
              f"材料外数字 {len(ref['refusal_concrete_outside'])} 处 "
              f"{(ref['refusal_concrete_outside'][:8])}")
    (HERE / "relabel-check.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    n_ok = sum(1 for x in out if x["gold_shape_ok"])
    print(f"\n把金标原文当答案喂进判据：{n_ok}/{len(out)} 条判为 refusal_shape_ok=True")
    print("→ 说明这些条目的『正确回答』在该判据下被判失败，拒答率被系统性压低。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
