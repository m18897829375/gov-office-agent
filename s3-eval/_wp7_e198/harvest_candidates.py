# -*- coding: utf-8 -*-
"""WP7 / E198：S1 100 条候选的「缺口补齐」采集器（只读现有池 + 现网核验）。

只做三件事：
1. 从历史采集池 `_s1_candidates.json` / `_s1_topup_candidates.json`（只读）里
   取「未被 73 条评测集使用」的官方问答页；
2. 按站点配额、与现有 query 的字面重复度、答案长度筛出候选；
3. 对入选页**逐条现网重取**（不读缓存），核验 HTTP 200、标题一致、
   答案文本在页面中去空白后逐字出现（`verbatim_ok`）。

产物：`_wp7_e198/selected_pool.json`
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(S3))

from s1_util import body_text, fetch, norm_space  # noqa: E402

OUT = Path(__file__).resolve().parent
EVALSET = S3 / "s1-eval-set-v1.jsonl"
POOLS = [S3 / "_s1_candidates.json", S3 / "_s1_topup_candidates.json"]

# 站点配额：向现有 73 条里占比低的站倾斜，同时保留荆州/兰陵两个高产站
QUOTA = {
    "jingzhou-exwd": 5,
    "hefeng-zcwdk": 3,
    "kailu-zcwdk": 3,
    "mengyin-zcwdk": 3,
    "lanling-zcwd": 3,
    "heyuan-zrzyj": 3,
    "xianfeng-zcwdk": 2,
    "shanghe-zcwd": 2,
    "wuxi-ywyd": 1,
    "qingdao-zrzygh": 1,
}

JUNK_Q = re.compile(r"(点击|详情|更多|>>|首页|返回)")


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


def ans_of(p: dict) -> str:
    a = p.get("answer")
    if isinstance(a, str):
        return a
    return "\n".join(p.get("answer_lines") or [])


def qgrams(s: str, n: int = 3) -> set[str]:
    s = norm_space(re.sub(r"[《》（）()，。、？?！!“”\"'：:；;]", "", s))
    return {s[i:i + n] for i in range(max(0, len(s) - n + 1))}


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def main() -> int:
    rows = load_jsonl(EVALSET)
    used_urls = {r["provenance"]["question_url"] for r in rows}
    used_g = [qgrams(r["query"]) for r in rows]

    pool = []
    for f in POOLS:
        for p in json.loads(f.read_text("utf-8")):
            p["_ans"] = ans_of(p)
            p["_pool_file"] = f.name
            pool.append(p)
    seen, uniq = set(), []
    for p in pool:
        if p["url"] in used_urls or p["url"] in seen:
            continue
        seen.add(p["url"])
        uniq.append(p)

    cands = []
    for p in uniq:
        q, a = (p.get("question") or "").strip(), p["_ans"].strip()
        if len(a) < 120 or len(q) < 6 or len(q) > 45:
            continue
        if not re.search(r"[？?]$", q) or JUNK_Q.search(q):
            continue
        g = qgrams(q)
        dup = max((jaccard(g, ug) for ug in used_g), default=0.0)
        p["_dup"] = round(dup, 3)
        p["_qg"] = g
        if dup >= 0.55:  # 与现有 73 条问句字面过近 → 不选
            continue
        cands.append(p)

    byorigin = defaultdict(list)
    for p in cands:
        byorigin[p["origin"]].append(p)

    picked = []
    for o, quota in QUOTA.items():
        lst = sorted(byorigin.get(o, []), key=lambda p: (-len(p["_ans"]), p["_dup"]))
        chosen, taken = [], []
        for p in lst:
            if len(chosen) >= quota:
                break
            # 站内也不要互相重复
            if any(jaccard(p["_qg"], t) >= 0.5 for t in taken):
                continue
            taken.append(p["_qg"])
            chosen.append(p)
        print(f"  {o}: 池 {len(lst)} → 选 {len(chosen)}/{quota}")
        picked.extend(chosen)

    need = 27
    if len(picked) < need:  # 配额没凑满，用剩余池按答案长度补
        rest = [p for p in cands if p not in picked]
        rest.sort(key=lambda p: (-len(p["_ans"]), p["_dup"]))
        for p in rest:
            if len(picked) >= need:
                break
            if any(jaccard(p["_qg"], t["_qg"]) >= 0.5 for t in picked):
                continue
            picked.append(p)
            print(f"  [补齐] {p['origin']} {p['question'][:30]}")

    # 现网核验（不读缓存）
    ok = []
    for p in picked:
        rec = {"url": p["url"], "origin": p["origin"], "site": p["site"],
               "question": p["question"], "answer": p["_ans"],
               "list_url": p.get("list_url", ""), "org": p.get("org", ""),
               "pubdate": p.get("pubdate", ""), "dup": p["_dup"],
               "pool_file": p["_pool_file"]}
        try:
            raw, st = fetch(p["url"], refresh=True)
        except Exception as exc:  # noqa: BLE001
            rec.update(status=0, error=repr(exc)[:120], verbatim_ok=False)
            print(f"  [ERR] {p['url']} {exc!r}")
            ok.append(rec)
            continue
        page = norm_space(body_text(raw))
        title_norm = norm_space(p.get("title") or p["question"])
        rec.update(status=st,
                   title_in_page=title_norm[:20] in page if title_norm else False,
                   verbatim_ok=norm_space(p["_ans"]) in page,
                   page_chars=len(page),
                   fetched_at="2026-11-30",
                   error="")
        print(f"  [{st}] verbatim={rec['verbatim_ok']} {p['origin']:16s} {p['question'][:32]}")
        ok.append(rec)

    (OUT / "selected_pool.json").write_text(
        json.dumps(ok, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n写成", OUT / "selected_pool.json")
    print("站点分布:", dict(Counter(r["origin"] for r in ok)))
    print("HTTP200:", sum(1 for r in ok if r["status"] == 200),
          "逐字一致:", sum(1 for r in ok if r.get("verbatim_ok")),
          "总:", len(ok))
    (OUT / "selected_pool_summary.json").write_text(json.dumps({
        "n": len(ok),
        "http_200": sum(1 for r in ok if r["status"] == 200),
        "verbatim_ok": sum(1 for r in ok if r.get("verbatim_ok")),
        "by_origin": dict(Counter(r["origin"] for r in ok)),
        "failed": [{"url": r["url"], "status": r["status"], "error": r["error"]}
                   for r in ok if r["status"] != 200 or not r.get("verbatim_ok")],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
