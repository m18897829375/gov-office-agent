# -*- coding: utf-8 -*-
"""盘点 S1 里「无材料」条目（48 条）：列出 required_citations、可对应语料里的哪部法规。"""
import json
import re
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
EVAL = S3 / "s1-eval-set-v1.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"


def load(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


items = load(EVAL)
corpus = load(CORPUS)
regs = [d for d in corpus if d.get("doc_type") == "regulation"]
qa = [d for d in corpus if d.get("doc_type") != "regulation"]


def norm(s):
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", s or "")


reg_by_norm = {}
for d in regs:
    reg_by_norm[norm(d["title"])] = d
    # 去掉书名号/文号再登记一次
    t = re.sub(r"〔\d{4}〕\d+号", "", d["title"])
    reg_by_norm.setdefault(norm(t), d)

no_docs = [it for it in items if not (it.get("input") or {}).get("documents")]
print(f"total={len(items)} no_docs={len(no_docs)}")
out = []
for it in no_docs:
    exp = it.get("expected") or {}
    req = [str(x) for x in (exp.get("required_citations") or [])]
    matched = []
    for r in req:
        n = norm(r)
        hit = reg_by_norm.get(n)
        if not hit:
            # 子串匹配
            for k, v in reg_by_norm.items():
                if n and (n in k or k in n) and abs(len(n) - len(k)) < 8:
                    hit = v
                    break
        matched.append({"citation": r, "corpus_doc": hit["doc_id"] if hit else "",
                        "corpus_title": hit["title"] if hit else ""})
    out.append({
        "id": it["id"], "query": it["query"], "sub_scenario": it.get("sub_scenario"),
        "provenance_url": (it.get("provenance") or {}).get("answer_url")
        or (it.get("provenance") or {}).get("question_url"),
        "required_citations": req,
        "corpus_match": matched,
    })

json.dump(out, open(S3 / "_wp3_e194" / "s1b_no_material.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)

n_with_reg = sum(1 for r in out if any(m["corpus_doc"] for m in r["corpus_match"]))
print(f"48 条里 required_citations 能对上语料中 26 部法规的：{n_with_reg} 条")
for r in out:
    got = [m["corpus_doc"] for m in r["corpus_match"] if m["corpus_doc"]]
    print(f"{r['id']} {r['query'][:30]:32s} req={len(r['required_citations'])} "
          f"corpus={got} cites={r['required_citations'][:3]}")
