# -*- coding: utf-8 -*-
"""WP7：补选失败/超时的候选（重试 → 仍失败则用池内替补），保持总数 27。"""
from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(S3))
from s1_util import body_text, fetch, norm_space  # noqa: E402

OUT = Path(__file__).resolve().parent
EVALSET = S3 / "s1-eval-set-v1.jsonl"
POOLS = [S3 / "_s1_candidates.json", S3 / "_s1_topup_candidates.json"]
TARGET = 27


def ans_of(p):
    a = p.get("answer")
    return a if isinstance(a, str) else "\n".join(p.get("answer_lines") or [])


def qgrams(s, n=3):
    s = norm_space(re.sub(r"[《》（）()，。、？?！!“”\"'：:；;]", "", s))
    return {s[i:i + n] for i in range(max(0, len(s) - n + 1))}


def jac(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def verify(rec, tries=3):
    for t in range(tries):
        try:
            raw, st = fetch(rec["url"], refresh=True)
        except Exception as exc:  # noqa: BLE001
            rec.update(status=0, error=repr(exc)[:100], verbatim_ok=False)
            time.sleep(3 + 3 * t)
            continue
        page = norm_space(body_text(raw))
        rec.update(status=st, verbatim_ok=norm_space(rec["answer"]) in page,
                   title_in_page=norm_space(rec["question"])[:20] in page,
                   page_chars=len(page), fetched_at="2026-11-30", error="")
        return rec
    return rec


def main() -> int:
    sel = json.loads((OUT / "selected_pool.json").read_text("utf-8"))
    rows = [json.loads(l) for l in EVALSET.read_text("utf-8").splitlines() if l.strip()]
    used = {r["provenance"]["question_url"] for r in rows}
    qg = [qgrams(r["query"]) for r in rows]

    # 1. 重试失败项
    for rec in sel:
        if rec.get("status") != 200 or not rec.get("verbatim_ok"):
            print("[retry]", rec["url"][:80])
            verify(rec)
            print("   →", rec["status"], rec.get("verbatim_ok"))

    bad = [r for r in sel if r.get("status") != 200 or not r.get("verbatim_ok")]
    if not bad:
        print("无需替补")
    else:
        # 2. 从池内找替补（不与已选/现有重复，答案 ≥120）
        pool = []
        for f in POOLS:
            for p in json.loads(f.read_text("utf-8")):
                p["_a"] = ans_of(p)
                p["_f"] = f.name
                pool.append(p)
        picked_urls = {r["url"] for r in sel}
        picked_qg = [qgrams(r["question"]) for r in sel]
        pool.sort(key=lambda p: (-len(p["_a"]), p["url"]))
        for b in bad:
            repl = None
            for p in pool:
                q, a = (p.get("question") or "").strip(), p["_a"].strip()
                if p["url"] in used or p["url"] in picked_urls or len(a) < 120:
                    continue
                if not re.search(r"[？?]$", q) or len(q) < 6 or len(q) > 45:
                    continue
                g = qgrams(q)
                if max((jac(g, t) for t in picked_qg), default=0) >= 0.5:
                    continue
                if max((jac(g, t) for t in qg), default=0) >= 0.55:
                    continue
                rec = {"url": p["url"], "origin": p["origin"], "site": p["site"],
                       "question": q, "answer": a, "list_url": p.get("list_url", ""),
                       "org": p.get("org", ""), "pubdate": p.get("pubdate", ""),
                       "dup": round(max((jac(g, t) for t in qg), default=0), 3),
                       "pool_file": p["_f"]}
                verify(rec)
                if rec.get("status") == 200 and rec.get("verbatim_ok"):
                    repl = rec
                    break
            if repl:
                print(f"[替换] {b['origin']} → {repl['origin']} {repl['question'][:34]}")
                sel[sel.index(b)] = repl
            else:
                print(f"[!!] {b['origin']} 无可用替补，保留原记录（标注 failed）")

    (OUT / "selected_pool.json").write_text(json.dumps(sel, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    ok = [r for r in sel if r.get("status") == 200 and r.get("verbatim_ok")]
    print("\n总", len(sel), "合格", len(ok), Counter(r["origin"] for r in ok))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
