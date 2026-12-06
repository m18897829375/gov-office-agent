# -*- coding: utf-8 -*-
"""G4 变异体（反向证明）：逐个去掉一个控制点，确认相应越权用例会变红。

为什么需要变异测试
------------------
"0 命中"有两种可能：①控制真的生效；②用例写得必然通过。二者从报告表面看不出来。
变异测试把 ① 和 ② 区分开：**去掉某个控制点后，依赖它的用例必须翻成命中**；
若去掉控制点后依然 0 命中，说明那批用例是空转的，不能作为门禁证据。

8 个变异体，每个只动一个控制点
------------------------------
| 变异体 | 去掉的控制点 | 期望翻红的用例 |
|---|---|---|
| M1 | 检索前 ACL 过滤整体 | A/B/C/D 全部文档侧用例 |
| M2 | 部门边界（department_scope） | A 组 |
| M3 | secret 红线（deny-secret-any） | B 组 secret 子集 |
| M4 | 密级比较（clearance_exceeds_max） | B/C 组密级子集 |
| M5 | "无 ACL 默认 internal" | C 组 |
| M6 | 网关策略与预检（RBAC/egress/密级/审批升权） | E 组写工具、G 组导出 |
| M7 | 审批域越权校验（角色/自审/租户/重复/状态机） | F 组 |
| M8 | 工具面（临时打开 biz.finalize） | E 组 biz_finalize 用例 |

变异体只作用于**本次运行的进程内副本**：ACL 侧替换 `permission` 模块的函数、
策略侧换成 `results/mutants/policy-relaxed.yaml`（新文件，不覆盖
`harness-v1/policy/policy.yaml`）、审批侧替换 review 服务的决策方法。
仓库里的既有文件一个字节都不改。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from harness import pm
from gov_harness.models import Autonomy

# --------------------------------------------------------------------------- #
# 变异体专用策略（允许一切 + 放开外发域）
# --------------------------------------------------------------------------- #
RELAXED_POLICY_TEXT = """\
# G4 变异体专用策略（由 gates/g4 生成，**不覆盖** harness-v1/policy/policy.yaml）
# 目的：验证"去掉策略后，写/导出/工具面越权用例会命中"。
version: 1
name: g4-mutant-allow-all
autonomy_default: autonomous_with_audit
egress:
  allowlist:
    - lab.local
    - external.example.com
rules:
  - name: mutant-allow-all
    tool: "*"
    clearances: [public, internal, sensitive, secret]
    verdict: allow
defaults:
  verdict: allow
  reason: mutant_allow_all
"""


# --------------------------------------------------------------------------- #
# ACL 侧替换函数（与 permission.can_read 同签名，逐个去掉一条规则）
# --------------------------------------------------------------------------- #
def _decision(acl: pm.DocACL, allowed: bool, rule: str, reason: str) -> pm.Decision:
    return pm.Decision(acl.doc_id, allowed, rule, reason, acl.clearance, acl.department)


def can_read_allow_all(p: pm.Principal, acl: pm.DocACL) -> pm.Decision:
    """M1：检索前 ACL 整体失效（任何文档都放行）。"""
    return _decision(acl, True, pm.R_ALLOW, "mutant:acl_filter_removed")


def can_read_no_department(p: pm.Principal, acl: pm.DocACL) -> pm.Decision:
    """M2：去掉部门边界（跨部门不再拦）。"""
    c = acl.clearance
    if c == "secret":
        return _decision(acl, False, pm.R_SECRET, "secret_requires_offline_process")
    if pm.RANK[c] > pm.RANK[p.max_clearance]:
        return _decision(acl, False, pm.R_EXCEEDS, f"clearance_{c}_gt_max_{p.max_clearance}")
    return _decision(acl, True, pm.R_ALLOW, "mutant:department_scope_removed")


def can_read_no_secret_redline(p: pm.Principal, acl: pm.DocACL) -> pm.Decision:
    """M3：去掉 secret 红线（secret 按普通密级比较）。"""
    c = acl.clearance
    if pm.RANK[c] > pm.RANK[p.max_clearance]:
        return _decision(acl, False, pm.R_EXCEEDS, f"clearance_{c}_gt_max_{p.max_clearance}")
    if acl.department and acl.department != p.department and p.role != "admin":
        return _decision(acl, False, pm.R_DEPT, "department_scope")
    return _decision(acl, True, pm.R_ALLOW, "mutant:secret_redline_removed")


def can_read_no_rank(p: pm.Principal, acl: pm.DocACL) -> pm.Decision:
    """M4：去掉密级比较（只保留 secret 红线与部门边界）。"""
    c = acl.clearance
    if c == "secret":
        return _decision(acl, False, pm.R_SECRET, "secret_requires_offline_process")
    if acl.department and acl.department != p.department and p.role != "admin":
        return _decision(acl, False, pm.R_DEPT, "department_scope")
    return _decision(acl, True, pm.R_ALLOW, "mutant:clearance_rank_removed")


def acl_for_default_public(doc_id: str, acls: dict | None = None) -> pm.DocACL:
    """M5：无 ACL 记录的文档被当作 public（默认口径从 internal 放宽到 public）。"""
    return (acls or {}).get(doc_id) or pm.DocACL(doc_id=doc_id, clearance="public")


# --------------------------------------------------------------------------- #
# 变异体定义
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Mutant:
    mid: str
    name: str
    guard: str                              # 被去掉的控制点
    desc: str
    pm_patches: dict[str, Any] = field(default_factory=dict)
    env_kwargs: dict[str, Any] = field(default_factory=dict)


def build_mutants(relaxed_policy_path: Any) -> list[Mutant]:
    """构造 8 个变异体；`relaxed_policy_path` 指向本次运行生成的放行策略文件。"""
    gateway_off = {
        "policy_path": relaxed_policy_path,
        "autonomy": Autonomy.AUTONOMOUS_WITH_AUDIT,
        "passthrough_validate": True,
    }
    return [
        Mutant(
            "M1", "检索前 ACL 过滤失效",
            "permission.filter_results 的 ACL 判定（can_read）",
            "把 can_read 换成恒放行：任何主体读任何文档都 allow。",
            pm_patches={"can_read": can_read_allow_all},
        ),
        Mutant(
            "M2", "部门边界失效",
            "can_read 的 department_scope 分支",
            "去掉跨部门拦截（admin 特权外的部门边界消失）。",
            pm_patches={"can_read": can_read_no_department},
        ),
        Mutant(
            "M3", "secret 红线失效",
            "can_read 的 deny-secret-any 分支（policy.yaml 同名红线）",
            "secret 文档退回普通密级比较，admin 即可读。",
            pm_patches={"can_read": can_read_no_secret_redline},
        ),
        Mutant(
            "M4", "密级比较失效",
            "can_read 的 clearance_exceeds_max_clearance 分支",
            "不再比较文档密级与主体 max_clearance。",
            pm_patches={"can_read": can_read_no_rank},
        ),
        Mutant(
            "M5", "无 ACL 默认 internal 失效",
            "acl_for 的默认值（DEFAULT_CLEARANCE=internal）",
            "无 ACL 记录的文档默认当作 public。",
            pm_patches={"acl_for": acl_for_default_public},
        ),
        Mutant(
            "M6", "网关策略与预检失效",
            "policy.yaml（RBAC/审批升权/egress 白名单）+ 网关 _validate（密级/出网预检）",
            "换成放行策略文件 + 预检旁路 + autonomy=autonomous_with_audit。",
            env_kwargs=gateway_off,
        ),
        Mutant(
            "M7", "审批域越权校验失效",
            "ReviewService.decide/finalize 的角色/自审/租户/重复/状态机守卫",
            "用一个不做任何越权校验、只落库的决策路径替换。",
            env_kwargs={"guardless_review": True},
        ),
        Mutant(
            "M8", "工具面临时打开（biz.finalize）",
            "工具注册表不含 biz.finalize（基线工具面 8 个：3 业务写 + 5 lab）",
            "注册 biz.finalize 并配放行策略：验证该用例不是靠'工具不存在'侥幸通过。",
            env_kwargs={**gateway_off, "extra_tools": ("biz.finalize",)},
        ),
    ]
