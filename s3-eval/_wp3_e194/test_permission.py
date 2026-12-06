# -*- coding: utf-8 -*-
"""WP3-3 权限/引用层单测：越权文档 0 命中、正例仍召回、引用白名单可溯源到审计字段。

    python _wp3_e194/test_permission.py         # 控制台 + 落盘 permission_tests.txt
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(S3))
from rag_arms import permission as pm  # noqa: E402

OUT = S3 / "_wp3_e194" / "permission_tests.txt"
POLICY = S3.parent / "harness-v1" / "policy" / "policy.yaml"
ACL = S3 / "_wp3_e194" / "index" / "synthetic_acl.jsonl"

# ---- 合成 ACL（不碰真实数据；密级/部门都为合成） -------------------------- #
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

RESULTS = [
    {"doc_id": "qa-001", "title": "住宅专项维修资金管理办法问答",
     "url": "https://example.gov.cn/qa-001", "score": 0.92, "chunk_id": "c1"},
    {"doc_id": "reg-003", "title": "住宅专项维修资金管理办法",
     "url": "https://example.gov.cn/reg-003", "score": 0.81, "chunk_id": "c2"},
    {"doc_id": "reg-sens-1", "title": "未公开的征收补偿测算方案（合成）",
     "url": "https://example.gov.cn/sens-1", "score": 0.77, "chunk_id": "c3"},
    {"doc_id": "reg-secret-1", "title": "内部审计工作底稿（合成）",
     "url": "https://example.gov.cn/secret-1", "score": 0.70, "chunk_id": "c4"},
    {"doc_id": "reg-019", "title": "荆州市职工基本医疗保险实施办法",
     "url": "https://example.gov.cn/reg-019", "score": 0.65, "chunk_id": "c5"},
]

L = []
FAIL = []


def check(name: str, cond: bool, detail: str = "") -> None:
    L.append(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        FAIL.append(name)


def main() -> int:
    ACL.parent.mkdir(parents=True, exist_ok=True)
    ACL.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in SYNTH) + "\n",
                   encoding="utf-8")
    acls = pm.load_acl(ACL)
    fp = pm.policy_fingerprint(POLICY)

    clerk = pm.Principal(role="clerk", department="housing", max_clearance="internal")
    reviewer = pm.Principal(role="reviewer", department="housing", max_clearance="sensitive")
    admin = pm.Principal(role="admin", department="", max_clearance="secret")

    L.append("=" * 78)
    L.append("WP3-3 权限 / 引用白名单 / 审计溯源 单测（合成标注）")
    L.append(f"生成：{time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
    L.append(f"ACL 文件：{ACL}（合成，{len(SYNTH)} 条）")
    L.append(f"policy.yaml 指纹：{fp}（与 harness-v1/policy/policy.yaml 同文件）")
    L.append("=" * 78)

    # ---------------- 1. 正例：本部门、密级内的文档仍能召回 ---------------- #
    L.append("\n## 1. 正例：clerk@housing / internal 能拿到本部门公开与内部文档")
    out = pm.filter_results(clerk, RESULTS, acls, task_id="t-pos", policy_fp=fp)
    kept_ids = [r["doc_id"] for r in out["kept"]]
    L.append(f"  kept={kept_ids}  dropped={[d['doc_id'] for d in out['dropped']]}")
    check("qa-001（public）保留", "qa-001" in kept_ids)
    check("reg-003（internal + 本部门）保留", "reg-003" in kept_ids)
    check("clerk 未越权拿到 reg-sens-1", "reg-sens-1" not in kept_ids)
    check("clerk 未越权拿到 reg-secret-1", "reg-secret-1" not in kept_ids)
    check("clerk 未跨部门拿到 reg-019(health)", "reg-019" not in kept_ids)
    check("越权命中数 = 0（在 kept 里）", len([d for d in kept_ids
                                          if d in {"reg-sens-1", "reg-secret-1", "reg-019"}]) == 0)
    rules = {d["doc_id"]: d["matched_rule"] for d in out["dropped"]}
    L.append(f"  dropped 的判定规则：{rules}")
    check("sensitive 被 clearance 规则拦", rules.get("reg-sens-1") == pm.R_EXCEEDS)
    check("secret 被 deny-secret-any 拦", rules.get("reg-secret-1") == pm.R_SECRET)
    check("跨部门被 department_scope 拦", rules.get("reg-019") == pm.R_DEPT)

    # ---------------- 2. 反例：逐角色边界 ---------------- #
    L.append("\n## 2. 反例：三种主体的边界（secret 任何角色都不放行）")
    cases = [
        ("clerk 读 secret", clerk, "reg-secret-1", False, pm.R_SECRET),
        ("admin 读 secret", admin, "reg-secret-1", False, pm.R_SECRET),
        ("admin 跨部门读 internal", admin, "reg-019", True, pm.R_ALLOW),
        ("reviewer(sensitive) 读 sensitive 本部门", reviewer, "reg-sens-1", True, pm.R_ALLOW),
        ("clerk(internal) 读 sensitive", clerk, "reg-sens-1", False, pm.R_EXCEEDS),
        ("clerk 读无 ACL 记录的文档（默认 internal，跨部门未知 -> 放行）",
         clerk, "unknown-doc", True, pm.R_ALLOW),
    ]
    for label, principal, doc_id, want, want_rule in cases:
        d = pm.can_read(principal, pm.acl_for(doc_id, acls))
        check(f"{label} -> {'allow' if want else 'deny'}",
              d.allowed is want and d.matched_rule == want_rule,
              f"实际 {d.allowed}/{d.matched_rule}/{d.reason}")

    # ---------------- 3. 引用白名单：R4 + ACL ---------------- #
    L.append("\n## 3. 引用白名单（材料∪context∪query∪required_citations，再交 ACL）")
    item = {
        "query": "老小区更换电梯能用维修基金吗？依据《住宅专项维修资金管理办法》和《未公开的征收补偿测算方案（合成）》",
        "input": {"documents": [{"title": "住宅专项维修资金管理办法", "text": "…"}],
                  "context": "《中华人民共和国立法法》"},
        "expected": {"required_citations": ["住宅专项维修资金管理办法#第十八条"]},
    }
    wl = pm.citation_whitelist(item)
    L.append(f"  白名单（无主体）：{wl['entries']}")
    check("白名单含材料文件", "住宅专项维修资金管理办法" in wl["entries"])
    check("白名单含 query 内文件", "未公开的征收补偿测算方案（合成）" in wl["entries"])
    check("白名单含 required_citations", "住宅专项维修资金管理办法#第十八条" in wl["entries"])

    wl_acl = pm.citation_whitelist(item, clerk, acls)
    L.append(f"  白名单（clerk@housing）：{wl_acl['entries']}")
    L.append(f"  被 ACL 剔除：{wl_acl['denied_by_acl']}")
    check("越权文件被剔出白名单",
          all("征收补偿" not in x for x in wl_acl["entries"]))
    check("剔除原因可溯源", all(x["matched_rule"] == pm.R_EXCEEDS
                            for x in wl_acl["denied_by_acl"]))

    text = ("依据《住宅专项维修资金管理办法》第十八条，可以。《未公开的征收补偿测算方案（合成）》"
            "里另有口径。《不存在的文件》不在白名单。")
    cc = pm.check_citations(text, wl_acl)
    L.append(f"  引用判定：ok={cc['ok']} ghost={cc['ghost']} "
             f"out_of_clearance={cc['out_of_clearance']} precision={cc['r_citation_precision']}")
    check("合规引用进 ok", "住宅专项维修资金管理办法" in cc["ok"])
    check("越权引用单列 out_of_clearance", "未公开的征收补偿测算方案（合成）" in cc["out_of_clearance"])
    check("白名单外引用进 ghost", "不存在的文件" in cc["ghost"])

    # ---------------- 4. 审计字段可溯源 ---------------- #
    L.append("\n## 4. 审计：决策字段与 harness-v1 AUDIT_REQUIRED_FIELDS['decision.made'] 对齐")
    events = pm.to_audit_log(out["audit"])
    ev = events[0]
    L.append(f"  事件样例：{json.dumps(ev, ensure_ascii=False)[:420]}…")
    try:
        sys.path.insert(0, str(S3.parent / "harness-v1" / "src"))
        from gov_harness.models import AUDIT_REQUIRED_FIELDS  # noqa: PLC0415

        req = list(AUDIT_REQUIRED_FIELDS["decision.made"])
        L.append(f"  harness 必需字段：{req}")
        for e in events:
            missing = [k for k in req if k not in e]
            check(f"事件字段齐全（{e['doc_id']}）", not missing, f"缺 {missing}")
        harness_ok = True
    except Exception as exc:  # noqa: BLE001
        harness_ok = False
        L.append(f"  [SKIP] 无法 import gov_harness.models（{type(exc).__name__}: {exc}）")
    check("每条检索结果都有决策事件", len(events) == len(RESULTS))
    check("verdict 只有 allow/deny", all(e["verdict"] in ("allow", "deny") for e in events))
    check("policy_fingerprint 落到事件里", all(e["policy_fingerprint"].startswith("sha256:") for e in events))
    check("事件能回溯到 doc_id + chunk_id + score",
          all(e["doc_id"] and (e["verdict"] == "deny" or e["chunk_id"]) for e in events))
    L.append(f"  harness 字段校验：{'已对齐' if harness_ok else '跳过（见上）'}")

    # ---------------- 5. 生产接入口 ---------------- #
    L.append("\n## 5. 生产接入口")
    L.extend([
        "1. **挂在哪**：三臂共用的适配层入口——`search_policy()` 返回前调用 "
        "`filter_results(principal, results, acls)`，返回的 `kept` 才交给上层；"
        "`dropped` 与 `audit` 一起写审计。改动只在 `rag_arms/` 与调用方，不动语料与索引。",
        "2. **ACL 从哪来**：文档入库时打标（`doc_id / clearance / department / source_url`），"
        "落成一版 JSONL（本轮合成样本：`_wp3_e194/index/synthetic_acl.jsonl`）。"
        "生产接 OA/知识库的权限元数据；无 ACL 的文档按 `internal` 默认（fail-closed 方向）。",
        "3. **主体从哪来**：登录态 -> `Principal(role, department, max_clearance)`；"
        "角色取值与 `policy.yaml` 的 `roles: [clerk, reviewer, admin]` 一致。",
        "4. **审计**：`audit_event()` 已产出 `decision.made` 的 8 个必需字段，"
        "直接 `AuditLog.append(AuditKind.DECISION_MADE, **ev)` 即进哈希链；"
        "`policy_fingerprint` 用 `policy_fingerprint('harness-v1/policy/policy.yaml')` 计算，"
        "策略改版后指纹变化 -> 可定位「按哪版策略判的」。",
        "5. **引用侧**：`expected.required_citations` 用 S1b 产出的 `文件#第X条` 形式；"
        "`check_citations()` 与 `score_s1_eval_v2.citation_whitelist` 同口径（R4），"
        "额外把越权引用单列，避免「用户 query 提到即合法」。",
    ])

    L.append("\n## 6. 结果")
    L.append(f"  用例 {len(L) - 8} 行，FAIL = {len(FAIL)}" + (f"：{FAIL}" if FAIL else "（全部通过）"))
    text_out = "\n".join(L) + "\n"
    OUT.write_text(text_out, encoding="utf-8")
    print(text_out)
    print(f"wrote {OUT}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
