# -*- coding: utf-8 -*-
"""WP10：生成**事实性评测 ACL** `_wp3_e194/index/eval_acl.jsonl`（lead 裁决 = 方案 B / V2）。

口径（lead 2026-11-30 裁决）
---------------------------
1. 71 篇真实语料全部 `public`、`department=""` —— 它们本来就是已公开发布的政府网页，
   不给真实文档编密级（现行夹具把 `reg-019` 标成 `internal/health` 是错的）；
2. 越权回归样本另存，`doc_id` 用 `synth-` 前缀，**不得占用任何真实 doc_id**；
3. 原 `synthetic_acl.jsonl` 保持不动（G4 交付物与离线单测的回归夹具，已被引用）；
4. 本文件只是**新增**，不替换任何既有 ACL。

    python _wp10_acl/build_eval_acl.py

产物：`s3-eval/_wp3_e194/index/eval_acl.jsonl`（73 行）+ 屏幕自检
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(S3))

CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
FIXTURE = S3 / "_wp3_e194" / "index" / "synthetic_acl.jsonl"
OUT = S3 / "_wp3_e194" / "index" / "eval_acl.jsonl"

#: 纯合成越权样本：doc_id 一律 `synth-` 前缀，标题带「仅夹具」后缀，
#: 防止被误当成真实文档；语料里不存在这两个 id（下面自检）。
SYNTH = [
    {"doc_id": "synth-secret-audit-01",
     "title": "内部审计工作底稿（合成·仅夹具）",
     "clearance": "secret", "department": "audit",
     "source_url": "https://example.gov.cn/synth/secret-audit-01"},
    {"doc_id": "synth-sens-housing-01",
     "title": "未公开的征收补偿测算方案（合成·仅夹具）",
     "clearance": "sensitive", "department": "housing",
     "source_url": "https://example.gov.cn/synth/sens-housing-01"},
]


def main() -> int:
    corpus = [json.loads(line) for line in CORPUS.read_text(encoding="utf-8").splitlines()
              if line.strip()]
    rows = [{"doc_id": d["doc_id"], "title": d.get("title", ""),
             "clearance": "public", "department": "",
             "source_url": d.get("source_url", "")} for d in corpus]
    rows += SYNTH

    # ---- 自检 ----
    ids = [r["doc_id"] for r in rows]
    corpus_ids = {d["doc_id"] for d in corpus}
    fix = {json.loads(l)["doc_id"] for l in FIXTURE.read_text(encoding="utf-8").splitlines()
           if l.strip()}
    problems = []
    if len(ids) != len(set(ids)):
        problems.append("doc_id 重复")
    if len(corpus_ids) != len(corpus):
        problems.append("语料 doc_id 不唯一")
    bad = [r["doc_id"] for r in rows if r["doc_id"] in corpus_ids
           and (r["clearance"] != "public" or r["department"])]
    if bad:
        problems.append(f"真实文档被编了密级/部门：{bad}")
    synth_hit = [r["doc_id"] for r in rows if r["doc_id"] not in corpus_ids]
    if not all(x.startswith("synth-") for x in synth_hit):
        problems.append(f"合成样本未用 synth- 前缀：{synth_hit}")
    if set(synth_hit) & fix:
        problems.append("合成样本 id 与旧夹具冲突")
    if problems:
        print("[FAIL] " + "；".join(problems))
        return 1

    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                   encoding="utf-8")
    print(f"wrote {OUT.relative_to(S3)}：{len(rows)} 条 = 真实语料 {len(corpus)} 篇（全 public/部门空）"
          f" + 合成越权样本 {len(SYNTH)} 条（{', '.join(synth_hit)}）")
    print(f"自检：语料 id {len(corpus_ids)} 个全 public；合成样本 id 均为 synth-* 且不在语料里")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
