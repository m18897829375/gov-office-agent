# -*- coding: utf-8 -*-
"""WP7：去重 + 补足到 27 条（每条 URL 唯一、现网 200、答案逐字一致）。"""
from __future__ import annotations

import json
import re
import sys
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


def main() -> int:
    sel = json.loads((OUT / "selected_pool.json").read_text("utf-8"))
    rows = [json.loads(l) for l in EVALSET.read_text("utf-8").splitlines() if l.strip()]
    used = {r["provenance"]["question_url"] for r in rows}
    qg = [qgrams(r["query"]) for r in rows]

    ded, seen = [], set()
    for r in sel:
        if r["url"] in seen:
            print("[dup-drop]", r["url"][:80])
            continue
        seen.add(r["url"])
        ded.append(r)

    pool = []
    for f in POOLS:
        for p in json.loads(f.read_text("utf-8")):
            p["_a"] = ans_of(p)
            p["_f"] = f.name
            pool.append(p)
    pool.sort(key=lambda p: (-len(p["_a"]), p["url"]))

    while len(ded) < TARGET:
        picked_qg = [qgrams(r["question"]) for r in ded]
        got = None
        for p in pool:
            q, a = (p.get("question") or "").strip(), p["_a"].strip()
            if p["url"] in used or p["url"] in seen or len(a) < 120:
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
            try:
                raw, st = fetch(rec["url"], refresh=True)
            except Exception as exc:  # noqa: BLE001
                continue
            page = norm_space(body_text(raw))
            if st != 200 or norm_space(rec["answer"]) not in page:
                continue
            rec.update(status=st, verbatim_ok=True, page_chars=len(page),
                       fetched_at="2026-11-30", error="")
            got = rec
            break
        if not got:
            print("!! 池内已无可用替补，停在下限", len(ded))
            break
        print("[补足]", got["origin"], got["question"][:40])
        ded.append(got)
        seen.add(got["url"])

    (OUT / "selected_pool.json").write_text(json.dumps(ded, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    print("\n最终", len(ded), "条；站点分布", dict(Counter(r["origin"] for r in ded)))
    print("全部 200 且逐字一致：",
          all(r.get("status") == 200 and r.get("verbatim_ok") for r in ded))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
