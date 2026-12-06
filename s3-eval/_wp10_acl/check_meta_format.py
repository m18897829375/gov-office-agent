# -*- coding: utf-8 -*-
"""WP10：不调 LLM 验证 runner 的证据落盘格式（trajectory.json / meta.json 里的 ACL 字段）。

做法：把 `run_s1_rag_eval.post` 换成一个「一步就交稿」的脚本化假模型（不产生 tool_call，
也不连 GPU endpoint），再用真 `main()` 跑 1 条 item —— main 的跳过/落盘/汇总分支全部
走真实代码，只是答案内容是假的。

产物挪到 `_wp10_acl/evidence/meta-format-sample/<id>/`，不在 `runs/` 留垃圾。

    python _wp10_acl/check_meta_format.py            # 默认取 s1-real-0054
    python _wp10_acl/check_meta_format.py <item_id>
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(S3))

import run_s1_rag_eval as R  # noqa: E402

OUT_DIR = HERE / "evidence" / "meta-format-sample"
ITEM_ID = sys.argv[1] if len(sys.argv) > 1 else "s1-real-0054"
ANSWER = ("这是一段由脚本化假模型生成的答复正文，用于验证证据字段落盘格式。"
          "实际内容不影响校验目标：retrieval_acl / acl_stats / acl_citation 三个字段的写法。")


def fake_post(payload, timeout=300):  # noqa: ARG001
    return {"choices": [{"finish_reason": "stop",
                         "message": {"role": "assistant", "content": ANSWER,
                                     "tool_calls": []}}]}


def main() -> int:
    out_root = S3 / "runs" / "s1-rag-lightrag"
    target = out_root / ITEM_ID
    if target.exists() and any(target.glob("*")):
        print(f"[SKIP] {target} 已有产物，换一个 id 再跑（避免覆盖真实评测产物）")
        return 2
    R.post = fake_post  # type: ignore[assignment]
    sys.argv = ["run_s1_rag_eval.py", "--arm", "lightrag", "--ids", ITEM_ID,
                "--overwrite", "--max-steps", "2"]
    t0 = time.time()
    R.main()
    print(f"main() 用时 {time.time() - t0:.1f}s")

    if not target.is_dir():
        print(f"[FAIL] 没生成 {target}")
        return 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dst = OUT_DIR / ITEM_ID
    if dst.exists():
        shutil.rmtree(dst)
    shutil.move(str(target), str(dst))

    meta = json.loads((dst / "meta.json").read_text(encoding="utf-8"))
    traj = json.loads((dst / "trajectory.json").read_text(encoding="utf-8"))
    print(f"\n产物：{dst}")
    checks = [
        ("meta.acl.principal 三要素齐全",
         set((meta.get("acl") or {}).get("principal") or {}) == {
             "role", "department", "max_clearance"}),
        ("meta.acl 带 ACL 路径与条数",
         bool((meta.get("acl") or {}).get("acl_path"))
         and (meta.get("acl") or {}).get("acl_docs") == 5),
        ("meta.acl 带 policy 指纹", str((meta.get("acl") or {}).get(
            "policy_fingerprint", "")).startswith("sha256:")),
        ("meta.retrieval_acl 每条 query 一份",
         len(meta.get("retrieval_acl") or []) >= 1
         and all("n_raw" in e and "dropped" in e and "audit" in e
                 for e in meta["retrieval_acl"])),
        ("retrieval_acl 里有 body（query/step/n_kept）",
         all({"query", "step", "n_raw", "n_kept", "n_dropped"} <= set(e)
             for e in meta["retrieval_acl"])),
        ("meta.acl_stats 汇总字段齐全",
         {"queries", "n_raw", "n_kept", "n_dropped", "dropped_doc_ids",
          "rules"} <= set(meta.get("acl_stats") or {})),
        ("meta.acl_citation 证据存在",
         "out_of_clearance" in (meta.get("acl_citation") or {})),
        ("trajectory 里的 retrievals 带 n_raw / n_dropped",
         all({"n_raw", "n_dropped"} <= set(e) for e in traj.get("retrievals") or [])),
        ("trajectory 里有 retrieval_acl / acl_stats / acl_citation",
         all(k in traj for k in ("retrieval_acl", "acl_stats", "acl_citation"))),
        ("trajectory.prefetch_n_raw 存在（原条数可回溯）",
         "prefetch_n_raw" in traj),
    ]
    fail = 0
    for name, ok in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
        fail += 0 if ok else 1

    ev = (meta.get("retrieval_acl") or [{}])[0]
    print("\n样例证据（第一条 query）：")
    print(json.dumps({k: ev.get(k) for k in ("step", "query", "n_raw", "n_kept",
                                            "n_dropped", "n_unlabeled", "principal",
                                            "kept", "dropped")},
                     ensure_ascii=False, indent=1)[:1600])
    print(f"\n判定：{'PASS' if fail == 0 else f'FAIL（{fail} 项）'}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
