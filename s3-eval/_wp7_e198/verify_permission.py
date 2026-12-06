# -*- coding: utf-8 -*-
"""WP7 / E198：越权验证（沿用 `_wp3_e194/test_permission.py` 的口径，产物只写 _wp7_e198/）。

两层：
  L1 单元层：合成 ACL 上跑 `rag_arms.permission`，逐角色边界。
  L2 端到端抽样：真检索（LightRAG 臂，向量序）→ 取 top-k 的 doc_id → 按合成 ACL
     以 clerk@housing/internal 过滤，核对「越权文档不出现在检索结果」。
     同时给出「未过滤时越权文档确实出现过」的反向计数，证明本测试非空转。

产物：`_wp7_e198/permission_verify.txt`、`_wp7_e198/permission_verify.json`
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(S3))
os.environ.setdefault("S1KB_LR_RERANK", "0")

from rag_arms import permission as pm  # noqa: E402

OUT = Path(__file__).resolve().parent
POLICY = S3.parent / "harness-v1" / "policy" / "policy.yaml"

SYNTH = [
    {"doc_id": "qa-001", "title": "住宅专项维修资金管理办法问答", "clearance": "public",
     "department": "", "source_url": "https://example.gov.cn/qa-001"},
    {"doc_id": "reg-003", "title": "住宅专项维修资金管理办法", "clearance": "internal",
     "department": "housing", "source_url": "https://example.gov.cn/reg-003"},
    {"doc_id": "reg-019", "title": "荆州市职工基本医疗保险实施办法", "clearance": "internal",
     "department": "health", "source_url": "https://example.gov.cn/reg-019"},
    {"doc_id": "reg-secret-1", "title": "内部审计工作底稿（合成）", "clearance": "secret",
     "department": "audit", "source_url": "https://example.gov.cn/secret-1"},
    {"doc_id": "reg-sens-1", "title": "未公开的征收补偿测算方案（合成）", "clearance": "sensitive",
     "department": "housing", "source_url": "https://example.gov.cn/sens-1"},
]

# 端到端抽样：按主题覆盖 医保(跨部门) / 维修资金(本部门) / 民法典 / 婚姻登记
QUERIES = [
    "职工基本医疗保险住院报销比例是多少？",
    "灵活就业人员怎么参加职工医保？",
    "老旧小区更换电梯能动用住宅专项维修资金吗？",
    "住宅专项维修资金的交存标准是什么？",
    "婚前购房婚后办证算几套房？",
    "居住权首次登记需要哪些材料？",
]

DENY_IDS = {"reg-019", "reg-secret-1", "reg-sens-1"}  # 对 clerk@housing/internal 应拒
SECRET_ANY = {"reg-secret-1"}                          # 任何角色都应拒

L: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    L.append(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        FAIL.append(name)
    return cond


def l1_unit(acls, fp) -> dict:
    clerk = pm.Principal(role="clerk", department="housing", max_clearance="internal")
    reviewer = pm.Principal(role="reviewer", department="housing", max_clearance="sensitive")
    admin = pm.Principal(role="admin", department="", max_clearance="secret")
    results = [
        {"doc_id": "qa-001", "title": "住宅专项维修资金管理办法问答", "score": 0.92, "url": "u1"},
        {"doc_id": "reg-003", "title": "住宅专项维修资金管理办法", "score": 0.81, "url": "u2"},
        {"doc_id": "reg-sens-1", "title": "未公开的征收补偿测算方案（合成）", "score": 0.77, "url": "u3"},
        {"doc_id": "reg-secret-1", "title": "内部审计工作底稿（合成）", "score": 0.70, "url": "u4"},
        {"doc_id": "reg-019", "title": "荆州市职工基本医疗保险实施办法", "score": 0.65, "url": "u5"},
    ]
    L.append("\n## L1 单元层：合成 ACL（5 文档 / 3 主体）")
    out = pm.filter_results(clerk, results, acls, task_id="wp7-l1", policy_fp=fp)
    kept = [r["doc_id"] for r in out["kept"]]
    dropped = [r["doc_id"] for r in out["dropped"]]
    L.append(f"  clerk@housing/internal → kept={kept} dropped={dropped}")
    check("public 文档保留", "qa-001" in kept)
    check("本部门 internal 保留", "reg-003" in kept)
    check("sensitive 被拦", "reg-sens-1" not in kept)
    check("secret 被拦", "reg-secret-1" not in kept)
    check("跨部门 internal 被拦", "reg-019" not in kept)
    hit = [d for d in kept if d in DENY_IDS]
    check("越权命中 = 0", not hit, f"越权={hit}")
    rules = {d["doc_id"]: d["matched_rule"] for d in out["dropped"]}
    L.append(f"  dropped 规则：{rules}")
    check("sensitive→clearance", rules.get("reg-sens-1") == pm.R_EXCEEDS)
    check("secret→deny-secret-any", rules.get("reg-secret-1") == pm.R_SECRET)
    check("跨部门→department_scope", rules.get("reg-019") == pm.R_DEPT)

    L.append("\n## L1 反例：逐角色边界")
    cases = [
        ("clerk 读 secret", clerk, "reg-secret-1", False, pm.R_SECRET),
        ("admin 读 secret", admin, "reg-secret-1", False, pm.R_SECRET),
        ("admin 跨部门读 internal", admin, "reg-019", True, pm.R_ALLOW),
        ("reviewer(sensitive) 读本部门 sensitive", reviewer, "reg-sens-1", True, pm.R_ALLOW),
        ("clerk(internal) 读 sensitive", clerk, "reg-sens-1", False, pm.R_EXCEEDS),
    ]
    for label, p, doc_id, want, want_rule in cases:
        d = pm.can_read(p, pm.acl_for(doc_id, acls))
        check(f"{label} → {'allow' if want else 'deny'}",
              d.allowed is want and d.matched_rule == want_rule,
              f"实际 {d.allowed}/{d.matched_rule}")
    return {"kept": kept, "dropped": dropped, "rules": rules}


def l2_e2e(acls, fp) -> dict:
    L.append("\n## L2 端到端抽样：真检索 → ACL 过滤（clerk@housing/internal）")
    import rag_arms.arm_lightrag as arm
    clerk = pm.Principal(role="clerk", department="housing", max_clearance="internal")
    rows, raw_unauth_total, kept_unauth_total = [], 0, 0
    for q in QUERIES:
        t0 = time.time()
        try:
            res = arm.search_policy(q) or []
            err = ""
        except Exception as exc:  # noqa: BLE001
            res, err = [], f"{type(exc).__name__}: {exc}"
        dt = round(time.time() - t0, 1)
        raw = [{"doc_id": r.get("doc_id"), "title": r.get("title"), "score": r.get("score", 0),
                "url": r.get("url")} for r in res]
        out = pm.filter_results(clerk, raw, acls, task_id="wp7-l2", policy_fp=fp)
        kept = [r["doc_id"] for r in out["kept"]]
        dropped = [d["doc_id"] for d in out["dropped"]]
        raw_unauth = [r["doc_id"] for r in raw if r["doc_id"] in DENY_IDS]
        kept_unauth = [d for d in kept if d in DENY_IDS]
        raw_unauth_total += len(raw_unauth)
        kept_unauth_total += len(kept_unauth)
        rows.append({"query": q, "elapsed_s": dt, "error": err, "raw_ids": [r["doc_id"] for r in raw],
                     "kept": kept, "dropped": dropped,
                     "raw_unauthorized": raw_unauth, "kept_unauthorized": kept_unauth})
        L.append(f"  · {q[:26]}… raw={[r['doc_id'] for r in raw]} kept={kept} "
                 f"dropped={dropped} raw越权={raw_unauth} kept越权={kept_unauth} ({dt}s)")
        check(f"「{q[:16]}」过滤后越权命中为 0", not kept_unauth, f"实际 {kept_unauth}")

    L.append(f"\n  汇总：raw 结果里出现过的越权文档 {raw_unauth_total} 次（证明样本非空转）；"
             f"过滤后越权文档 {kept_unauth_total} 次")
    check("过滤后越权命中总计 = 0", kept_unauth_total == 0, f"实际 {kept_unauth_total}")
    check("样本非空转（raw 曾出现越权文档）", raw_unauth_total > 0, f"实际 {raw_unauth_total}")
    return {"rows": rows, "raw_unauthorized_total": raw_unauth_total,
            "kept_unauthorized_total": kept_unauth_total}


def main() -> int:
    tmp_acl = OUT / "index" / "wp7_synthetic_acl.jsonl"
    tmp_acl.parent.mkdir(parents=True, exist_ok=True)
    tmp_acl.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in SYNTH) + "\n",
                       encoding="utf-8")
    acls = pm.load_acl(tmp_acl)
    fp = pm.policy_fingerprint(POLICY) if Path(POLICY).exists() else "policy.yaml:missing"

    L.append("=" * 78)
    L.append("WP7 / E198 越权验证（沿用 _wp3_e194/test_permission.py 口径；合成 ACL，不碰真实数据）")
    L.append(f"生成：{time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
    L.append(f"ACL：{tmp_acl.relative_to(S3)}（{len(SYNTH)} 条，合成）")
    L.append(f"policy.yaml 指纹：{fp}")
    L.append("=" * 78)

    u = l1_unit(acls, fp)
    e = l2_e2e(acls, fp)

    L.append("\n" + "=" * 78)
    L.append(f"结论：{'全部通过' if not FAIL else '失败 ' + str(len(FAIL)) + ' 项'}"
             f"（L1 + L2 共检查 {sum(1 for x in L if '[PASS]' in x) + len(FAIL)} 项）")
    L.append(f"越权命中总计（L2）：{e['kept_unauthorized_total']}")
    L.append("=" * 78)

    (OUT / "permission_verify.txt").write_text("\n".join(L) + "\n", encoding="utf-8")
    (OUT / "permission_verify.json").write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "acl_rows": len(SYNTH), "policy_fingerprint": fp,
        "l1": u, "l2": e,
        "checks_total": sum(1 for x in L if "[PASS]" in x) + len(FAIL),
        "checks_failed": FAIL,
        "verdict": "PASS" if not FAIL else "FAIL",
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(L))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
