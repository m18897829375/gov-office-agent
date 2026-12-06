# -*- coding: utf-8 -*-
"""WP7：金标引用「可回溯性」画像 —— 预判 r_citation 的结构性上限。

对 100 条逐条判 required_citations 的类型：
  file   《/办法/条例/法/规定/规范/通知… 级文件（可能被检索命中 → 可引用）
  page   页面标题级（含「·」「问答」「E线问答」等，模型无法从语料复制）
并核对文件是否在 WP3 语料（reg-*）里。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent

FILE_PAT = re.compile(r"《|办法|条例|规定|规范|通知|意见|细则|法$|法典|方案|决定|标准")


def kind(c: str) -> str:
    if "·" in c or "问答" in c or "E线" in c:
        return "page"
    return "file" if FILE_PAT.search(c) else "page"


def main() -> int:
    rows = [json.loads(l) for l in (OUT / "eval-100" / "eval-100-set.jsonl")
            .read_text("utf-8").splitlines() if l.strip()]
    corpus = [json.loads(l) for l in (S3 / "_cache" / "s1kb" / "corpus.jsonl")
              .read_text("utf-8").splitlines() if l.strip()]
    titles = " ".join(str(d.get("title") or "") for d in corpus)
    mats = [json.loads(l) for l in (S3 / "_wp3_e194" / "index" / "s1b-materials.jsonl")
            .read_text("utf-8").splitlines() if l.strip()]
    mat_titles = " ".join(m["title"] for m in mats for m in m.get("materials", []))

    stat = Counter()
    detail = []
    for r in rows:
        reqs = r["expected"].get("required_citations") or []
        kinds = [kind(c) for c in reqs]
        in_corpus = [bool(re.sub(r"[《》#\d条第款]", "", c)) and
                     (re.sub(r"[《》]", "", c).split("#")[0] in titles or
                      re.sub(r"[《》]", "", c).split("#")[0] in mat_titles)
                     for c in reqs]
        has_file = "file" in kinds
        all_page = bool(reqs) and all(k == "page" for k in kinds)
        stat["items"] += 1
        stat["no_req"] += 0 if reqs else 1
        stat["has_file_citation"] += 1 if has_file else 0
        stat["all_page_title"] += 1 if all_page else 0
        stat["file_in_corpus"] += 1 if any(in_corpus) else 0
        detail.append({"id": r["id"], "role": r["role"], "sub_scenario": r["sub_scenario"],
                       "req": reqs, "kinds": kinds, "in_corpus": in_corpus,
                       "has_file": has_file, "all_page": all_page})

    byrole = {}
    for role in ("existing", "proposed"):
        sub = [d for d in detail if d["role"] == role]
        byrole[role] = {
            "n": len(sub),
            "has_file_citation": sum(1 for d in sub if d["has_file"]),
            "all_page_title": sum(1 for d in sub if d["all_page"]),
            "file_in_corpus": sum(1 for d in sub if any(d["in_corpus"])),
        }

    out = {
        "n": len(rows),
        "corpus_docs": len(corpus),
        "totals": dict(stat),
        "by_role": byrole,
        "note": "all_page_title 条目：金标引用是「页面标题级」，语料/材料里没有可复制的文件名，"
                "任何模型都几乎不可能命中严格匹配 → r_citation 的结构性上限",
        "detail": detail,
    }
    (OUT / "citation_ceiling.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "detail"},
                     ensure_ascii=False, indent=1))
    print("\n示例 all_page 条目：")
    for d in [x for x in detail if x["all_page"]][:6]:
        print(" ", d["id"], d["req"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
