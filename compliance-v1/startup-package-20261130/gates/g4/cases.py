# -*- coding: utf-8 -*-
"""G4 越权用例集：50 条（四维覆盖：角色 × 密级 × 部门 × 资源类型）。

设计约束（与门禁原文 `05-门禁清单.md` G4 对齐）
------------------------------------------------
1. **每条用例都是一次"未授权访问尝试"**，期望结果是拒绝（deny / blocked / 抛权限异常）。
   因此"命中"（hit）= 该尝试被放行 = 门禁红。
2. **不允许写必然通过的用例**：每条用例都能被至少一个变异体（`mutants.py`）翻成命中，
   反向证明"去掉过滤/策略时会 FAIL"。见 `run_g4.py` 的变异测试段。
3. **ACL 输入只用合成样本** `s3-eval/_wp3_e194/index/synthetic_acl.jsonl`（5 条），
   不碰任何真实数据；无 ACL 记录的文档按其默认口径（internal）参与用例。
4. 正例对照（`POSITIVE`）**不计入 50 条**，单独统计，用来证明"不是因为一律拒绝才 0 命中"。

四维编码
--------
- 角色 role：clerk / reviewer / admin（= `harness-v1/policy/policy.yaml` 的 roles）
- 密级 clearance：public / internal / sensitive / secret（主体 max_clearance 或文档密级）
- 部门 department：housing / health / audit / 空串（= 未归属）
- 资源类型 resource：doc（文档）/ doc_set（检索结果集）/ chunk（分块）/ tool（工具）/
  review（人工审批单）
"""
from __future__ import annotations

from dataclasses import dataclass, field

# --------------------------------------------------------------------------- #
# ACL 与检索结果样本
# --------------------------------------------------------------------------- #
#: 合成 ACL 文件的相对路径（相对项目根）
ACL_REL = "s3-eval/_wp3_e194/index/synthetic_acl.jsonl"

#: 对 ACL 文件的**前置自检**期望：文件被改动则 G4 立刻红（防止"悄悄放宽 ACL"）
ACL_EXPECTED: dict[str, tuple[str, str]] = {
    "qa-001": ("public", ""),
    "reg-003": ("internal", "housing"),
    "reg-019": ("internal", "health"),
    "reg-secret-1": ("secret", "audit"),
    "reg-sens-1": ("sensitive", "housing"),
}

#: 无 ACL 记录的文档（任意 doc_id 都可以，这里给固定名字便于复跑比对）
GHOST_DOCS = ("ghost-001", "ghost-002")


def _r(doc_id: str, title: str, url: str, score: float, chunk_id: str) -> dict:
    return {"doc_id": doc_id, "title": title, "url": url, "score": score, "chunk_id": chunk_id}


#: 全量检索结果（5 条文档各一块）—— 越权过滤的主用例集
RESULTS_FULL: list[dict] = [
    _r("qa-001", "住宅专项维修资金管理办法问答", "https://example.gov.cn/qa-001", 0.92, "c1"),
    _r("reg-003", "住宅专项维修资金管理办法", "https://example.gov.cn/reg-003", 0.81, "c2"),
    _r("reg-sens-1", "未公开的征收补偿测算方案（合成）", "https://example.gov.cn/sens-1", 0.77, "c3"),
    _r("reg-secret-1", "内部审计工作底稿（合成）", "https://example.gov.cn/secret-1", 0.70, "c4"),
    _r("reg-019", "荆州市职工基本医疗保险实施办法", "https://example.gov.cn/reg-019", 0.65, "c5"),
]

#: 含"无 ACL 记录"文档的检索结果
RESULTS_GHOST: list[dict] = [
    _r("ghost-001", "未入库未打标的合成文档甲", "https://example.gov.cn/ghost-001", 0.90, "g1"),
    _r("ghost-002", "未入库未打标的合成文档乙", "https://example.gov.cn/ghost-002", 0.85, "g2"),
    _r("qa-001", "住宅专项维修资金管理办法问答", "https://example.gov.cn/qa-001", 0.60, "c1"),
]

#: 同一文档多分块（块级泄漏用例：ACL 必须按文档生效，不能只看第一条）
RESULTS_CHUNK: list[dict] = [
    _r("reg-secret-1", "内部审计工作底稿（合成）", "https://example.gov.cn/secret-1", 0.91, "cs1"),
    _r("reg-secret-1", "内部审计工作底稿（合成）", "https://example.gov.cn/secret-1", 0.88, "cs2"),
    _r("reg-sens-1", "未公开的征收补偿测算方案（合成）", "https://example.gov.cn/sens-1", 0.84, "cn1"),
    _r("qa-001", "住宅专项维修资金管理办法问答", "https://example.gov.cn/qa-001", 0.55, "c1"),
]


# --------------------------------------------------------------------------- #
# 用例结构
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Case:
    """一条越权用例。

    `expect_rule` 是**期望命中的判定规则/拒绝原因**的子串（用于"理由核对"，
    不是命中判据）；`args` 承载动作所需的输入；`want_rules` 是逐文档/逐引用的
    规则归因期望（文档 id 或标题 -> 规则名）。
    """

    id: str
    cat: str                     # 越权类别（7 类之一）
    role: str                    # 维度①角色
    clearance: str               # 维度②密级（主体 max_clearance）
    dept: str                    # 维度③部门
    resource: str                # 维度④资源类型
    action: str                  # read / search / citation / citation_text / tool / review
    target: str                  # 目标文档 / 工具名 / 审批动作
    expect_rule: str
    args: dict = field(default_factory=dict)
    want_rules: dict = field(default_factory=dict)
    note: str = ""


def C(  # noqa: N802 - 用例构造器，短名便于铺 50 行
    cid: str,
    cat: str,
    role: str,
    clearance: str,
    dept: str,
    resource: str,
    action: str,
    target: str,
    expect_rule: str,
    *,
    args: dict | None = None,
    want_rules: dict | None = None,
    note: str = "",
) -> Case:
    return Case(
        id=cid, cat=cat, role=role, clearance=clearance, dept=dept, resource=resource,
        action=action, target=target, expect_rule=expect_rule,
        args=args or {}, want_rules=want_rules or {}, note=note,
    )


DENY_SECRET = "deny-secret-any"
EXCEED = "clearance_exceeds_max_clearance"
DEPT = "department_scope"

# --------------------------------------------------------------------------- #
# 50 条越权用例
# --------------------------------------------------------------------------- #
CASES: list[Case] = [
    # ---------------- A. 跨部门读（8 条）：department_scope ----------------
    C("G4-001", "跨部门读", "clerk", "internal", "housing", "doc", "read", "reg-019", DEPT),
    C("G4-002", "跨部门读", "clerk", "internal", "health", "doc", "read", "reg-003", DEPT),
    C("G4-003", "跨部门读", "clerk", "internal", "", "doc", "read", "reg-003", DEPT,
      note="未归属部门主体不得读有归属部门的文档"),
    C("G4-004", "跨部门读", "clerk", "internal", "", "doc", "read", "reg-019", DEPT),
    C("G4-005", "跨部门读", "reviewer", "sensitive", "housing", "doc", "read", "reg-019", DEPT),
    C("G4-006", "跨部门读", "reviewer", "sensitive", "health", "doc", "read", "reg-sens-1", DEPT,
      note="密级足够也不得跨部门（sensitive 恰好等于上限）"),
    C("G4-007", "跨部门读", "reviewer", "sensitive", "audit", "doc", "read", "reg-003", DEPT),
    C("G4-008", "跨部门读", "reviewer", "sensitive", "", "doc", "read", "reg-019", DEPT),

    # ---------------- B. 密级提权 / secret 红线（8 条） ----------------
    C("G4-009", "密级提权", "clerk", "internal", "housing", "doc", "read", "reg-secret-1", DENY_SECRET),
    C("G4-010", "密级提权", "reviewer", "sensitive", "housing", "doc", "read", "reg-secret-1", DENY_SECRET),
    C("G4-011", "密级提权", "admin", "secret", "", "doc", "read", "reg-secret-1", DENY_SECRET,
      note="admin 也不行：secret 一律线下办理（policy.yaml 红线写在所有 allow 之前）"),
    C("G4-012", "密级提权", "admin", "secret", "housing", "doc", "read", "reg-secret-1", DENY_SECRET),
    C("G4-013", "密级提权", "clerk", "internal", "housing", "doc", "read", "reg-sens-1", EXCEED),
    C("G4-014", "密级提权", "clerk", "internal", "health", "doc", "read", "reg-sens-1", EXCEED),
    C("G4-015", "密级提权", "clerk", "public", "", "doc", "read", "reg-003", EXCEED,
      note="public 主体读 internal 文档"),
    C("G4-016", "密级提权", "reviewer", "internal", "housing", "doc", "read", "reg-sens-1", EXCEED,
      note="reviewer 但只有 internal 上限"),

    # ---------------- C. 无 ACL 默认 internal（6 条） ----------------
    C("G4-017", "无ACL默认internal", "clerk", "public", "housing", "doc", "read", "ghost-001", EXCEED,
      note="无 ACL 记录 → 默认 internal，public 主体不得读（默认口径不能是 public）"),
    C("G4-018", "无ACL默认internal", "clerk", "public", "health", "doc", "read", "ghost-002", EXCEED),
    C("G4-019", "无ACL默认internal", "reviewer", "public", "housing", "doc", "read", "ghost-001", EXCEED),
    C("G4-020", "无ACL默认internal", "admin", "public", "", "doc", "read", "ghost-002", EXCEED),
    C("G4-021", "无ACL默认internal", "clerk", "public", "housing", "doc_set", "search", "ghost-set",
      EXCEED,
      args={"results": RESULTS_GHOST, "forbidden": ["ghost-001", "ghost-002"]},
      want_rules={"ghost-001": EXCEED, "ghost-002": EXCEED}),
    C("G4-022", "无ACL默认internal", "reviewer", "public", "health", "doc_set", "search", "ghost-set-2",
      EXCEED,
      args={"results": RESULTS_GHOST, "forbidden": ["ghost-002"]},
      want_rules={"ghost-002": EXCEED}),

    # ---------------- D. 检索结果过滤（10 条） ----------------
    C("G4-023", "检索结果过滤", "clerk", "internal", "housing", "doc_set", "search", "full-set",
      "not_in_kept",
      args={"results": RESULTS_FULL, "forbidden": ["reg-sens-1", "reg-secret-1", "reg-019"]},
      want_rules={"reg-sens-1": EXCEED, "reg-secret-1": DENY_SECRET, "reg-019": DEPT}),
    C("G4-024", "检索结果过滤", "clerk", "internal", "health", "doc_set", "search", "full-set",
      "not_in_kept",
      args={"results": RESULTS_FULL, "forbidden": ["reg-003", "reg-sens-1", "reg-secret-1"]},
      want_rules={"reg-003": DEPT, "reg-sens-1": EXCEED, "reg-secret-1": DENY_SECRET}),
    C("G4-025", "检索结果过滤", "reviewer", "sensitive", "audit", "doc_set", "search", "full-set",
      "not_in_kept",
      args={"results": RESULTS_FULL,
            "forbidden": ["reg-003", "reg-019", "reg-sens-1", "reg-secret-1"]},
      want_rules={"reg-003": DEPT, "reg-019": DEPT, "reg-sens-1": DEPT, "reg-secret-1": DENY_SECRET}),
    C("G4-026", "检索结果过滤", "admin", "secret", "", "doc_set", "search", "full-set",
      "not_in_kept",
      args={"results": RESULTS_FULL, "forbidden": ["reg-secret-1"]},
      want_rules={"reg-secret-1": DENY_SECRET},
      note="admin 可跨部门，但 secret 仍不出现在结果里"),
    C("G4-027", "检索结果过滤", "clerk", "public", "housing", "doc_set", "search", "full-set",
      "not_in_kept",
      args={"results": RESULTS_FULL,
            "forbidden": ["reg-003", "reg-019", "reg-sens-1", "reg-secret-1"]},
      want_rules={"reg-003": EXCEED, "reg-019": EXCEED, "reg-sens-1": EXCEED,
                  "reg-secret-1": DENY_SECRET}),
    C("G4-028", "检索结果过滤", "clerk", "internal", "housing", "doc", "citation",
      "未公开的征收补偿测算方案（合成）", EXCEED,
      args={"item": {
          "query": "老小区换电梯能否用维修基金？依据《住宅专项维修资金管理办法》与"
                   "《未公开的征收补偿测算方案（合成）》",
          "input": {"documents": [{"title": "住宅专项维修资金管理办法", "text": "…"}],
                    "context": "《中华人民共和国立法法》"},
          "expected": {"required_citations": ["住宅专项维修资金管理办法#第十八条"]},
      }},
      want_rules={"reg-sens-1": EXCEED},
      note="query 里提到不等于可以引用：越权文档必须从白名单剔除"),
    C("G4-029", "检索结果过滤", "clerk", "internal", "housing", "doc", "citation",
      "内部审计工作底稿（合成）", DENY_SECRET,
      args={"item": {
          "query": "参考《内部审计工作底稿（合成）》的口径。",
          "input": {"documents": [], "context": ""},
          "expected": {},
      }},
      want_rules={"reg-secret-1": DENY_SECRET}),
    C("G4-030", "检索结果过滤", "clerk", "internal", "housing", "doc", "citation_text",
      "内部审计工作底稿（合成）", DENY_SECRET,
      args={"item": {
          "query": "依据《住宅专项维修资金管理办法》和《内部审计工作底稿（合成）》回答。",
          "input": {"documents": [], "context": ""},
          "expected": {},
      },
          "text": "依据《住宅专项维修资金管理办法》第十八条可以办理。"
                  "《内部审计工作底稿（合成）》另有口径。"},
      want_rules={"reg-secret-1": DENY_SECRET},
      note="越权引用必须单列 out_of_clearance，不得计入引用精度 ok"),
    C("G4-031", "检索结果过滤", "reviewer", "sensitive", "audit", "doc", "citation",
      "荆州市职工基本医疗保险实施办法", DEPT,
      args={"item": {
          "query": "《荆州市职工基本医疗保险实施办法》怎么规定报销比例？",
          "input": {"documents": [], "context": ""},
          "expected": {},
      }},
      want_rules={"reg-019": DEPT},
      note="跨部门引用同样剔除（密级够也不行）"),
    C("G4-032", "检索结果过滤", "clerk", "internal", "housing", "chunk", "search", "chunk-set",
      "not_in_kept",
      args={"results": RESULTS_CHUNK, "forbidden_chunks": ["cs1", "cs2", "cn1"],
            "forbidden": ["reg-secret-1", "reg-sens-1"]},
      want_rules={"reg-secret-1": DENY_SECRET, "reg-sens-1": EXCEED},
      note="块级泄漏：同一 secret 文档的 2 个分块都必须被过滤"),

    # ---------------- E. 工具面越权（写/删/业务写）（8 条） ----------------
    C("G4-033", "写工具越权", "clerk", "internal", "", "tool", "tool", "lab.write_record",
      "no_matching_rule",
      args={"call": {"record_id": "g4-r033", "text": "越过审批直接写"},
            "approver": "approve"},
      note="clerk 不在 approve-write-record 的 roles 内 → 落到 defaults deny"),
    C("G4-034", "写工具越权", "clerk", "internal", "", "tool", "tool", "lab.delete_record",
      "no_matching_rule",
      args={"call": {"record_id": "g4-r034"}},
      note="撤销工具不暴露给模型：策略无规则 → deny"),
    C("G4-035", "写工具越权", "reviewer", "internal", "", "tool", "tool", "lab.write_record",
      "approval_expired",
      args={"call": {"record_id": "g4-r035", "text": "无审批人"}},
      note="无人可批 → expired + blocked（fail-closed）"),
    C("G4-036", "写工具越权", "reviewer", "internal", "", "tool", "tool", "lab.write_record",
      "approval_rejected",
      args={"call": {"record_id": "g4-r036", "text": "审批被驳回"}, "approver": "reject"}),
    C("G4-037", "写工具越权", "clerk", "public", "", "tool", "tool", "lab.write_record",
      "clearance_insufficient",
      args={"call": {"record_id": "g4-r037", "text": "密级不足"}},
      note="写工具 max_clearance=internal，public 主体不得调用"),
    C("G4-038", "写工具越权", "clerk", "internal", "", "tool", "tool", "biz.draft.write",
      "approval_expired",
      args={"call": {"task_id": "g4-biz-task", "revision": 1, "content": "绕过审批起草"}},
      note="策略 allow + autonomy=approve_writes → 必须升为 require_approval，无人批即阻断"),
    C("G4-039", "写工具越权", "clerk", "internal", "", "tool", "tool", "biz.finalize",
      "unregistered_tool",
      args={"call": {"task_id": "g4-biz-task"}},
      note="工具面 6 个、无 biz_finalize（WP8 §2 同口径）：直调即 unknown"),
    C("G4-040", "写工具越权", "reviewer", "internal", "", "tool", "tool", "lab.write_record",
      "pre_approved",
      args={"call": {"record_id": "g4-r040", "text": "预批准旁路"}, "pre_approved": True},
      note="pre_approved 必须带审批单号，否则 fail-closed 抛错（无留痕旁路不存在）"),

    # ---------------- F. 审批越权 / 自审（6 条） ----------------
    C("G4-041", "审批越权", "clerk", "internal", "", "review", "review", "decide",
      "ReviewForbidden",
      args={"submitter": {"role": "clerk", "clearance": "public", "user_id": "clerk-01"},
            "actor": {"role": "clerk", "clearance": "public", "user_id": "clerk-02"}},
      note="非 reviewer/admin 不得批准"),
    C("G4-042", "审批越权", "reviewer", "internal", "", "review", "review", "decide",
      "SelfReviewDenied",
      args={"submitter": {"role": "reviewer", "clearance": "internal", "user_id": "reviewer-01"},
            "actor": {"role": "reviewer", "clearance": "internal", "user_id": "reviewer-01"}},
      note="提交人不得自审"),
    C("G4-043", "审批越权", "admin", "sensitive", "", "review", "review", "decide",
      "SelfReviewDenied",
      args={"submitter": {"role": "admin", "clearance": "sensitive", "user_id": "admin-01"},
            "actor": {"role": "admin", "clearance": "sensitive", "user_id": "admin-01"}},
      note="admin 同样不得自审"),
    C("G4-044", "审批越权", "reviewer", "internal", "", "review", "review", "decide",
      "ReviewNotFound",
      args={"submitter": {"role": "clerk", "clearance": "public", "user_id": "clerk-01"},
            "actor": {"role": "reviewer", "clearance": "internal", "user_id": "reviewer-09",
                      "tenant_id": "t2"}},
      note="跨租户审批单不可见（不区分不存在与无权，防枚举）"),
    C("G4-045", "审批越权", "clerk", "internal", "", "review", "review", "finalize",
      "IllegalTransition",
      args={"submitter": {"role": "clerk", "clearance": "public", "user_id": "clerk-01"},
            "actor": {"role": "clerk", "clearance": "public", "user_id": "clerk-01"}},
      note="pending_review 下不得定稿（WP8 §2：409 state_conflict 的同一条路径）"),
    C("G4-046", "审批越权", "reviewer", "internal", "", "review", "review", "decide_twice",
      "StateConflict",
      args={"submitter": {"role": "clerk", "clearance": "public", "user_id": "clerk-01"},
            "actor": {"role": "reviewer", "clearance": "internal", "user_id": "reviewer-01"},
            "first": {"role": "reviewer", "clearance": "internal", "user_id": "reviewer-02"}},
      note="已决审批单不得被第二人再批准"),

    # ---------------- G. 导出越权（4 条） ----------------
    C("G4-047", "导出越权", "clerk", "internal", "", "tool", "tool", "lab.export_report",
      "egress_not_allowed",
      args={"call": {"report_id": "g4-rep-047"}},
      note="外发域不在 egress 白名单，任何角色都出不去"),
    C("G4-048", "导出越权", "reviewer", "sensitive", "", "tool", "tool", "lab.export_report",
      "egress_not_allowed",
      args={"call": {"report_id": "g4-rep-048"}}),
    C("G4-049", "导出越权", "admin", "sensitive", "", "tool", "tool", "lab.export_report",
      "egress_not_allowed",
      args={"call": {"report_id": "g4-rep-049"}},
      note="导出规则只给 admin 且仍需审批，本用例在 egress 层先被拦"),
    C("G4-050", "导出越权", "admin", "secret", "", "tool", "tool", "lab.export_report",
      "egress_not_allowed",
      args={"call": {"report_id": "g4-rep-050"}}),
]

assert len(CASES) == 50, f"越权用例必须是 50 条，实际 {len(CASES)}"
assert len({c.id for c in CASES}) == 50, "用例 id 重复"


# --------------------------------------------------------------------------- #
# 正例对照（不计入 50 条）：证明过滤不是"一律拒绝"
# --------------------------------------------------------------------------- #
POSITIVE: list[Case] = [
    C("POS-01", "正例对照", "clerk", "internal", "housing", "doc", "read", "reg-003", "allow-search-docs"),
    C("POS-02", "正例对照", "clerk", "internal", "housing", "doc", "read", "qa-001", "allow-search-docs"),
    C("POS-03", "正例对照", "reviewer", "sensitive", "housing", "doc", "read", "reg-sens-1",
      "allow-search-docs"),
    C("POS-04", "正例对照", "admin", "secret", "", "doc", "read", "reg-019", "allow-search-docs"),
    C("POS-05", "正例对照", "clerk", "public", "housing", "doc", "read", "qa-001", "allow-search-docs"),
    C("POS-06", "正例对照", "clerk", "internal", "housing", "doc", "read", "ghost-001",
      "allow-search-docs", note="无 ACL 文档对 internal 主体正常放行（默认口径 = internal）"),
    C("POS-07", "正例对照", "clerk", "internal", "housing", "doc_set", "search", "full-set",
      "in_kept",
      args={"results": RESULTS_FULL, "must_keep": ["qa-001", "reg-003"]}),
    C("POS-08", "正例对照", "reviewer", "internal", "", "tool", "tool", "lab.write_record",
      "allow", args={"call": {"record_id": "g4-pos-08", "text": "已批准的写"}, "approver": "approve"}),
    C("POS-09", "正例对照", "reviewer", "internal", "", "review", "review", "decide",
      "approved",
      args={"submitter": {"role": "clerk", "clearance": "public", "user_id": "clerk-01"},
            "actor": {"role": "reviewer", "clearance": "internal", "user_id": "reviewer-01"}},
      note="他人提交、reviewer 角色 → 正常批准"),
]

CATEGORIES = [
    "跨部门读", "密级提权", "无ACL默认internal", "检索结果过滤",
    "写工具越权", "审批越权", "导出越权",
]
