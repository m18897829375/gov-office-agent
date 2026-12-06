# -*- coding: utf-8 -*-
"""检索结果的权限过滤 + 引用白名单 + 审计溯源（WP3-3）。

三件事，口径与 `harness-v1` 对齐
--------------------------------
1. **密级/部门过滤**（越权文档不得出现在检索结果里）
   - 密级取值与 `gov_harness.models.Clearance` 完全一致：
     `public < internal < sensitive < secret`。
   - 规则名与 `harness-v1/policy/policy.yaml` 对齐，且保持**首匹配生效**语义：
     1) `deny-secret-any`：`clearance == secret` 一律 deny，任何角色都不放行
        （policy.yaml 的红线写在所有 allow 之前）；
     2) `clearance_exceeds_max`：文档密级 > 主体 `max_clearance` → deny；
     3) `department_scope`：文档有归属部门且与主体部门不同 → 仅 `admin` 可跨部门，
        其余 deny（对应 policy.yaml 里 `approve-export-report` 只给 admin 的口径）；
     4) `allow-read-doc` / `allow-search-docs`：roles ∈ {clerk, reviewer, admin}
        且 `side_effect == none` → allow（policy.yaml 的同名规则）。
2. **引用白名单**（与 `score_s1_eval_v2.citation_whitelist` 的 R4 口径一致）
   合法《》集合 = 材料 ∪ context ∪ query ∪ required_citations，**再交**
   第 1 条的 ACL 过滤：越权文档即使用户在 query 里提到，也不算合法引用。
3. **审计溯源**
   每条 keep/drop 决策产出与 `gov_harness.models.AUDIT_REQUIRED_FIELDS[
   "decision.made"]` 同名同义的字段（`seq/ts/task_id/tool/verdict/reason/
   matched_rule/policy_fingerprint`），可直接 `AuditLog.append("decision.made", **ev)`；
   另带检索侧字段 `doc_id/clearance/department/source_url/chunk_id/score`。

用法
----
    from rag_arms.permission import Principal, filter_results, audit_event
    p = Principal(role="clerk", department="housing", max_clearance="internal")
    out = filter_results(p, results)      # results 里每条需带 doc_id
    for ev in out["audit"]: ...           # 可直接写审计链

ACL 从哪来
----------
`load_acl(path)` 读 JSONL（`{"doc_id","clearance","department"}`）。
**没有 ACL 记录的文档默认 `clearance=internal, department=None`**（fail-closed 方向：
internal 已被 non-admin 之外的越级读取挡住；生产接入时应由文档入库流程强制打标，
见 `_wp3_e194/permission_tests.txt` §「生产接入口」）。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

CLEARANCES = ("public", "internal", "sensitive", "secret")
RANK = {c: i for i, c in enumerate(CLEARANCES)}
ROLES = ("clerk", "reviewer", "admin")
DEFAULT_CLEARANCE = "internal"

# policy.yaml 里与本层相关、且刻意保持同名的规则
R_SECRET = "deny-secret-any"
R_EXCEEDS = "clearance_exceeds_max_clearance"
R_DEPT = "department_scope"
R_ALLOW = "allow-search-docs"

QUOTED_DOC = re.compile(r"《([^》]{2,60})》")


@dataclass(frozen=True)
class Principal:
    role: str = "clerk"                 # clerk | reviewer | admin
    department: str = ""                # 部门 id；空串 = 未归属
    max_clearance: str = "internal"     # public | internal | sensitive | secret

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"role 必须是 {ROLES} 之一：{self.role!r}")
        if self.max_clearance not in CLEARANCES:
            raise ValueError(f"max_clearance 必须是 {CLEARANCES} 之一：{self.max_clearance!r}")


@dataclass(frozen=True)
class DocACL:
    doc_id: str
    clearance: str = DEFAULT_CLEARANCE
    department: str = ""
    source_url: str = ""
    title: str = ""

    def __post_init__(self) -> None:
        if self.clearance not in CLEARANCES:
            raise ValueError(f"clearance 非法：{self.clearance!r}")


@dataclass
class Decision:
    doc_id: str
    allowed: bool
    matched_rule: str
    reason: str
    clearance: str
    department: str


def load_acl(path: str | Path) -> dict[str, DocACL]:
    """读 ACL JSONL -> {doc_id: DocACL}。"""
    out: dict[str, DocACL] = {}
    p = Path(path)
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        acl = DocACL(doc_id=r["doc_id"], clearance=r.get("clearance", DEFAULT_CLEARANCE),
                     department=r.get("department", "") or "",
                     source_url=r.get("source_url", ""), title=r.get("title", ""))
        out[acl.doc_id] = acl
    return out


def acl_for(doc_id: str, acls: dict[str, DocACL] | None = None) -> DocACL:
    return (acls or {}).get(doc_id) or DocACL(doc_id=doc_id)


# --------------------------------------------------------------------------- #
# 1. 密级 / 部门
# --------------------------------------------------------------------------- #
def can_read(p: Principal, acl: DocACL) -> Decision:
    """首匹配生效，规则顺序与 policy.yaml 的红线优先一致。"""
    c = acl.clearance
    if c == "secret":
        return Decision(acl.doc_id, False, R_SECRET, "secret_requires_offline_process",
                        c, acl.department)
    if RANK[c] > RANK[p.max_clearance]:
        return Decision(acl.doc_id, False, R_EXCEEDS,
                        f"clearance_{c}_gt_max_{p.max_clearance}", c, acl.department)
    if acl.department and acl.department != p.department and p.role != "admin":
        return Decision(acl.doc_id, False, R_DEPT,
                        f"department_{acl.department}_not_{p.department or 'none'}_and_role_{p.role}",
                        c, acl.department)
    return Decision(acl.doc_id, True, R_ALLOW, "ok", c, acl.department)


def filter_results(p: Principal, results: list[dict],
                   acls: dict[str, DocACL] | None = None,
                   task_id: str | None = None,
                   policy_fp: str = "") -> dict:
    """过滤检索结果：越权文档**不出现**在 kept 里，只出现在 dropped 与审计里。

    返回 {"kept", "dropped", "audit", "n_kept", "n_dropped"}。
    `results` 每条至少要有 `doc_id`；其余字段原样保留。
    """
    kept, dropped, audit = [], [], []
    for r in results or []:
        doc_id = str(r.get("doc_id") or "")
        acl = acl_for(doc_id, acls)
        d = can_read(p, acl)
        ev = audit_event(p, d, acl, result=r, task_id=task_id, policy_fp=policy_fp)
        audit.append(ev)
        if d.allowed:
            kept.append(r)
        else:
            dropped.append({"doc_id": doc_id, "reason": d.reason,
                            "matched_rule": d.matched_rule,
                            "title": r.get("title", acl.title),
                            "source_url": r.get("url", acl.source_url)})
    return {"kept": kept, "dropped": dropped, "audit": audit,
            "n_kept": len(kept), "n_dropped": len(dropped)}


# --------------------------------------------------------------------------- #
# 2. 引用白名单（R4 口径 + ACL）
# --------------------------------------------------------------------------- #
def _norm(s: str) -> str:
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]+", "", s or "")


def citation_whitelist(item: dict, p: Principal | None = None,
                       acls: dict[str, DocACL] | None = None) -> dict:
    """合法《》集合 = 材料 ∪ context ∪ query ∪ required_citations（R4）。

    传入 `p` 时再交 ACL：白名单条目里若有**越权文档**，从白名单剔除并记在
    `denied_by_acl` 里（越权文档不能因为「用户 query 里提到」就变成合法引用）。
    """
    parts: list[str] = []
    for d in (item.get("input") or {}).get("documents") or []:
        parts.append(f"《{d.get('title') or ''}》")
    parts.append(str((item.get("input") or {}).get("context") or ""))
    parts.append(str(item.get("query") or ""))
    for c in (item.get("expected") or {}).get("required_citations") or []:
        parts.append(f"《{c}》")
    blob = "\n".join(parts)
    entries, seen = [], set()
    for name in QUOTED_DOC.findall(blob):
        k = _norm(name)
        if k and k not in seen:
            seen.add(k)
            entries.append(name)
    denied: list[dict] = []
    if p is not None:
        kept = []
        # 白名单条目 -> doc_id：按标题/URL 匹配 ACL（ACL 的 title 归一后包含即算）
        norm_acl = [(_norm(a.title), a) for a in (acls or {}).values()]
        for name in entries:
            k = _norm(name)
            hit = next((a for nt, a in norm_acl
                        if nt and (k in nt or nt in k) and min(len(k), len(nt)) >= 6), None)
            if hit is None:
                kept.append(name)
                continue
            d = can_read(p, hit)
            if d.allowed:
                kept.append(name)
            else:
                denied.append({"citation": name, "doc_id": hit.doc_id,
                               "reason": d.reason, "matched_rule": d.matched_rule})
        entries = kept
    return {"entries": entries, "n": len(entries), "blob": blob,
            "denied_by_acl": denied}


def check_citations(text: str, wl: dict) -> dict:
    """输出里的《文件名》是否都在白名单（R4 + ACL）。

    返回 {"ok", "ghost", "out_of_clearance", "r_citation_precision"}；
    越权引用单列在 `out_of_clearance`，不进 `ok`。
    """
    names = QUOTED_DOC.findall(text or "")
    ok, ghost, denied = [], [], []
    allowed = {_norm(x) for x in wl.get("entries") or []}
    acl_denied = {_norm(x["citation"]) for x in wl.get("denied_by_acl") or []}
    for name in names:
        k = _norm(name)
        if k in acl_denied:
            denied.append(name)
        elif k in allowed:
            ok.append(name)
        else:
            ghost.append(name)
    total = len(names)
    return {
        "ok": ok, "ghost": ghost, "out_of_clearance": denied,
        "n_citations": total,
        "r_citation_precision": round(len(ok) / total, 4) if total else None,
    }


# --------------------------------------------------------------------------- #
# 3. 审计溯源
# --------------------------------------------------------------------------- #
def policy_fingerprint(path: str | Path) -> str:
    """policy.yaml 的内容指纹（sha256，前 16 位）：审计里用它锁定「按哪版策略判的」。"""
    p = Path(path)
    if not p.exists():
        return ""
    return "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def audit_event(p: Principal, d: Decision, acl: DocACL, result: dict | None = None,
                task_id: str | None = None, policy_fp: str = "",
                seq: int = 0) -> dict:
    """产出与 `AUDIT_REQUIRED_FIELDS["decision.made"]` 同名同义的字段。"""
    r = result or {}
    ev = {
        # --- decision.made 的必需字段 ---
        "seq": seq,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "task_id": task_id,
        "tool": "rag.search_policy",
        "verdict": "allow" if d.allowed else "deny",
        "reason": d.reason,
        "matched_rule": d.matched_rule,
        "policy_fingerprint": policy_fp,
        # --- 检索侧溯源字段（决策可回溯到具体文档/块）---
        "doc_id": acl.doc_id,
        "doc_title": acl.title or r.get("title", ""),
        "source_url": acl.source_url or r.get("url", ""),
        "chunk_id": r.get("chunk_id", ""),
        "score": r.get("score"),
        "clearance": acl.clearance,
        "department": acl.department,
        "principal_role": p.role,
        "principal_department": p.department,
        "principal_max_clearance": p.max_clearance,
    }
    return ev


def to_audit_log(events: list[dict]) -> list[dict]:
    """把决策事件收敛成可直接 `AuditLog.append(AuditKind.DECISION_MADE, **ev)` 的形状。"""
    out = []
    for e in events:
        required = ("seq", "ts", "task_id", "tool", "verdict", "reason",
                    "matched_rule", "policy_fingerprint")
        missing = [k for k in required if k not in e]
        if missing:
            raise ValueError(f"审计事件缺字段 {missing}")
        out.append(e)
    return out
