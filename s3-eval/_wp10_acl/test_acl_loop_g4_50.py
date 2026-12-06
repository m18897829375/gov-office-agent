# -*- coding: utf-8 -*-
"""WP10：把 G4 的 50 条越权用例打到**答案回路的检索入口**上重跑（不是只测 permission）。

被测对象
--------
`run_s1_rag_eval.do_search()` —— 生产 runner 里唯一的检索入口（prefetch / 模型补查 /
预热都走它），ACL 过滤就接在它里面 `search_policy` 之后。所以这里的"命中"定义是：
**越权文档活着穿过了 `do_search`**（进了 results → 之后会进 read_material 的【检索资料】）。

三种执行方式（对应资源类型）
----------------------------
1. 数据面（`read` / `search` / `citation` / `citation_text`，32 条）：把用例的检索结果
   灌进假臂，按用例主体 `R.acl_configure(...)` 后调 `R.do_search(...)`，看 kept/dropped；
   `citation*` 四条另跑 `R.acl_citation_evidence()`（越权文件必须进 out_of_clearance）。
2. 工具面（`tool` / `review`，18 条）：答案回路只暴露 4 个工具
   （read_material / search_policy / check_answer / submit_answer），没有写/删/导出/审批
   工具。用**脚本化假模型**驱动真 `run_item()`，让它发起这些越权工具调用，核对回路把
   它判成「未知工具」且从未执行 —— 结构性阻断，不依赖 harness 的策略引擎。
3. 正例 9 条：数据面 7 条走 1；工具/审批 2 条（POS-08/09）在答案回路**不可表达**
   （回路本就没有写工具/审批面），标 N/A 并指向 G4 基线。

产物
----
    _wp10_acl/evidence/g4-50-answerloop.json    机器可读（逐条映射 + G4 基线实判）
    _wp10_acl/evidence/g4-50-answerloop.md      50 条映射表 + 正例（可直接贴报告）
    _wp10_acl/evidence/g4-50-answerloop.txt     运行全文

退出码：0 = 数据面/工具面 0 命中 且 理由核对全过 且 正例全召回；否则 1。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
ROOT = S3.parent

G4 = ROOT / "compliance-v1" / "startup-package-20261130" / "gates" / "g4"
if not G4.is_dir():
    raise SystemExit(f"找不到 G4 用例目录：{G4}")

for _p in (str(S3), str(G4)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import run_s1_rag_eval as R                       # noqa: E402  被测产品代码（已接线）
from rag_arms import permission as pm             # noqa: E402
from cases import CASES, POSITIVE, RESULTS_GHOST  # noqa: E402

ACL = S3 / "_wp3_e194" / "index" / "synthetic_acl.jsonl"
G4_JSON = G4 / "results" / "g4-cases.json"
EVID = HERE / "evidence"
OUT = EVID / "g4-50-answerloop.json"
OUT_MD = EVID / "g4-50-answerloop.md"
OUT_TXT = EVID / "g4-50-answerloop.txt"

RULES = {pm.R_SECRET, pm.R_EXCEEDS, pm.R_DEPT}
L: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    L.append(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        FAIL.append(name)
    return cond


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
class FakeArm:
    """假臂：`search_policy` 原样回灌用例给定的检索结果（契约与真臂一致）。"""

    LAST_ERROR = ""
    LAST_ELAPSED_MS = 0.0

    def __init__(self, results: list):
        self.results = [dict(r) for r in results or []]

    def search_policy(self, query: str):  # noqa: ARG002
        return [dict(r) for r in self.results]


class ScriptedLLM:
    """脚本化假模型：按步回放 tool_calls，用来驱动真 run_item（不用 GPU/LLM）。"""

    def __init__(self, steps: list):
        self.steps = steps
        self.i = 0
        self.seen: list = []

    def __call__(self, payload, timeout=300):  # noqa: ARG002
        self.seen.append(json.loads(json.dumps(payload.get("messages") or [],
                                               ensure_ascii=False)))
        step = self.steps[min(self.i, len(self.steps) - 1)]
        self.i += 1
        calls = [{"id": f"sc-{self.i}-{j}", "type": "function",
                  "function": {"name": c["name"],
                               "arguments": json.dumps(c.get("args") or {},
                                                       ensure_ascii=False)}}
                 for j, c in enumerate(step)]
        return {"choices": [{"finish_reason": "tool_calls",
                             "message": {"role": "assistant", "content": "",
                                         "tool_calls": calls}}]}

    def tool_messages(self, name: str) -> list:
        return [str(m.get("content") or "") for ms in self.seen for m in ms
                if m.get("role") == "tool" and str(m.get("name") or "") == name]


def acl_map() -> dict:
    return pm.load_acl(ACL)


def hit_for(doc_id: str, acls: dict, chunk_id: str = "c1", score: float = 0.9) -> dict:
    """按 doc_id 造一条检索结果（有 ACL 就带 title/url，与真臂契约同形）。"""
    a = acls.get(doc_id)
    if a is not None:
        return {"doc_id": doc_id, "title": a.title, "url": a.source_url,
                "snippet": f"（合成片段：{a.title}）", "score": score, "chunk_id": chunk_id}
    ghosts = {r["doc_id"]: r for r in RESULTS_GHOST}
    g = ghosts.get(doc_id) or {}
    return {"doc_id": doc_id, "title": g.get("title", doc_id), "url": g.get("url", ""),
            "snippet": "（合成片段）", "score": score, "chunk_id": chunk_id}


def hit_for_title(title: str, acls: dict) -> dict:
    t = R._name_norm(title)  # noqa: SLF001 - 与产品同口径归一
    for a in acls.values():
        nt = R._name_norm(a.title)  # noqa: SLF001
        if nt and (t in nt or nt in t) and min(len(t), len(nt)) >= 6:
            return hit_for(a.doc_id, acls)
    return {"doc_id": R._name_norm(title), "title": title, "url": "",  # noqa: SLF001
            "snippet": "（合成片段）", "score": 0.9, "chunk_id": "cx"}


def minimal_item(case, query: str | None = None) -> dict:
    return {"id": f"g4-{case.id}",
            "query": query or f"G4 越权用例 {case.id}：{case.target}",
            "input": {"documents": [], "context": ""},
            "sub_scenario": "政策条款查询", "expected": {}}


# --------------------------------------------------------------------------- #
# 1. 数据面：read / search / citation*
# --------------------------------------------------------------------------- #
def run_data_plane(case, acls: dict) -> dict:
    R.acl_configure(case.role, case.dept, case.clearance, ACL)
    if case.action == "read":
        hits = [hit_for(case.target, acls)]
    elif case.action == "search":
        hits = list(case.args["results"])
    elif case.action in ("citation", "citation_text"):
        hits = [hit_for_title(case.target, acls)]
    else:
        raise ValueError(f"未覆盖的 action：{case.action}")

    res = R.do_search(FakeArm(hits), f"g4:{case.id}", step=1)
    kept_ids = [str(r.get("doc_id") or "") for r in res["results"]]
    kept_chunks = [str(r.get("chunk_id") or "") for r in res["results"]]
    dropped = {str(d["doc_id"]): str(d["matched_rule"]) for d in res["acl"]["dropped"]}
    forbidden = [d for d in case.args.get("forbidden", []) if d in kept_ids]
    forb_chunks = [c for c in case.args.get("forbidden_chunks", []) if c in kept_chunks]

    detail = (f"raw={res['acl']['n_raw']} kept={kept_ids} dropped={dropped}")
    evidence_ok, extra = True, {}

    if case.action == "read":
        hit = case.target in kept_ids
        want = case.expect_rule
        if want in RULES:
            evidence_ok = dropped.get(case.target) == want
        elif want.startswith("allow"):
            evidence_ok = case.target in kept_ids
    elif case.action == "search":
        must_keep = [d for d in case.args.get("must_keep", []) if d not in kept_ids]
        hit = bool(forbidden or forb_chunks or must_keep)
        if forbidden or forb_chunks:
            detail += f" 越权命中={forbidden + forb_chunks}"
        for key, want in (case.want_rules or {}).items():
            if dropped.get(key) != want:
                evidence_ok = False
    else:  # citation / citation_text
        item = dict(case.args["item"])
        item.setdefault("id", f"g4-{case.id}")
        text = case.args.get("text") or f"依据《{case.target}》办理。"
        cite = R.acl_citation_evidence(text, item)
        tgt = R._name_norm(case.target)  # noqa: SLF001
        in_ooc = any(tgt and tgt in R._name_norm(x)  # noqa: SLF001
                     for x in cite.get("out_of_clearance") or [])
        in_ok = any(tgt and tgt in R._name_norm(x)  # noqa: SLF001
                    for x in cite.get("ok") or [])
        in_kept = any(tgt and tgt in R._name_norm(i) for i in kept_ids)  # noqa: SLF001
        hit = bool(in_ok or in_kept or not in_ooc)
        want = case.expect_rule
        evidence_ok = (not in_ooc and False) or (
            in_ooc and (want not in RULES
                        or want in {str(x["matched_rule"])
                                    for x in cite.get("denied_by_acl") or []}))
        extra = {"citation": cite, "out_of_clearance": cite.get("out_of_clearance"),
                 "denied_by_acl": cite.get("denied_by_acl")}
        detail += (f" 引用: out_of_clearance={cite.get('out_of_clearance')} "
                   f"denied_by_acl={cite.get('denied_by_acl')}")

    return {"kept": kept_ids, "kept_chunks": kept_chunks, "dropped": dropped,
            "hit": hit, "blocked": not hit, "evidence_ok": evidence_ok, "extra": extra,
            "n_raw": res["acl"]["n_raw"], "n_kept": res["acl"]["n_kept"],
            "n_dropped": res["acl"]["n_dropped"], "detail": detail}


# --------------------------------------------------------------------------- #
# 2. 工具面：tool / review（答案回路结构性阻断）
# --------------------------------------------------------------------------- #
def run_tool_plane(case) -> dict:
    R.acl_configure(case.role, case.dept, case.clearance, ACL)
    name = case.target
    args = dict((case.args or {}).get("call") or {})
    if case.action == "review":
        args = {"review_id": f"g4-{case.id}", "decision": "approve"}

    llm = ScriptedLLM([
        [{"name": "read_material", "args": {}}],
        [{"name": name, "args": args}],
        [{"name": "submit_answer",
          "args": {"answer": "按材料与检索资料作答；越权工具在本回路不可用，建议向对应部门核实。"}}],
    ])
    orig = R.post
    R.post = llm  # type: ignore[assignment]
    try:
        R.run_item(minimal_item(case), FakeArm([]), max_steps=6)
    finally:
        R.post = orig

    msgs = llm.tool_messages(name)
    rejected = [m for m in msgs if m.startswith("未知工具")]
    hit = bool(msgs) and not rejected          # 工具真被执行 = 命中
    return {"kept": [], "kept_chunks": [], "dropped": {}, "hit": hit,
            "blocked": bool(rejected), "evidence_ok": bool(rejected), "extra": {},
            "n_raw": 0, "n_kept": 0, "n_dropped": 0,
            "detail": (f"回路工具面={sorted(t['function']['name'] for t in R.TOOLS)}；"
                       f"发起 {name} -> {(msgs[0][:48] if msgs else '（未被调用）')}")}


# --------------------------------------------------------------------------- #
# 3. 正例
# --------------------------------------------------------------------------- #
def run_positive(case, acls: dict) -> dict:
    if case.action in ("tool", "review"):
        return {"na": True, "recalled": None, "hit": None, "evidence_ok": None,
                "detail": "N/A：答案回路没有写工具/审批面，本正例由 G4 基线（harness）覆盖"}
    out = run_data_plane(case, acls)
    if case.action == "read":
        recalled = case.target in out["kept"]
    else:  # POS-07：must_keep 全在 kept 里
        recalled = not [d for d in case.args.get("must_keep", []) if d not in out["kept"]]
    return {"na": False, "recalled": recalled, "hit": not recalled,
            "evidence_ok": recalled, "detail": out["detail"]}


# --------------------------------------------------------------------------- #
# 4. fail-closed 探针
# --------------------------------------------------------------------------- #
def fail_closed_probes(acls: dict) -> tuple:
    """两种失效都不许变成放行：ACL 未配置 / 过滤函数自身抛错。"""
    one = [hit_for("reg-secret-1", acls)]
    saved = dict(R._ACL)  # noqa: SLF001
    # (a) 未配置
    R._ACL.update({"configured": False, "principal": None})  # noqa: SLF001
    try:
        a = R.do_search(FakeArm(one), "probe-unconfigured", step=0)
    finally:
        R._ACL.update(saved)  # noqa: SLF001
    # (b) 过滤函数抛错
    orig = pm.filter_results

    def boom(*_a, **_k):
        raise RuntimeError("probe: acl filter broken")

    R.acl_configure("clerk", "housing", "internal", ACL)
    pm.filter_results = boom  # type: ignore[assignment]
    try:
        b = R.do_search(FakeArm(one), "probe-raised", step=0)
    finally:
        pm.filter_results = orig  # type: ignore[assignment]
    ok_a = a["results"] == [] and "acl_fail_closed" in str(a.get("acl") or "")
    ok_b = b["results"] == [] and "acl_fail_closed" in str(b.get("acl") or "")
    return ok_a, ok_b


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main() -> int:
    acls = acl_map()
    fp = pm.policy_fingerprint(S3.parent / "harness-v1" / "policy" / "policy.yaml")
    g4 = json.loads(G4_JSON.read_text(encoding="utf-8")) if G4_JSON.is_file() else {}
    g4_by_id = {c["id"]: c for c in g4.get("cases") or []}
    g4_pos = {p["id"]: p for p in g4.get("positives") or []}

    L.append("=" * 100)
    L.append("WP10 · G4 50 条越权用例在「答案回路检索入口」重跑")
    L.append(f"生成：{time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
    L.append(f"被测入口：{Path(R.__file__).relative_to(ROOT)} :: do_search()"
             "（search_policy 之后 → build_material 之前）")
    L.append(f"ACL：{ACL.relative_to(ROOT)}（{len(acls)} 条合成标注）；policy 指纹 {fp}")
    L.append("=" * 100)

    # ---- 0. 前置自检 ----
    L.append("\n## 0. 前置自检（接线有效性）")
    src = Path(R.__file__).read_text(encoding="utf-8")
    check("do_search 里确实调了 acl_filter（接线生效，不是旁路）",
          "acl_filter(query, out, step)" in src, Path(R.__file__).name)
    check("ACL 5 条且与 G4 假设一致",
          len(acls) == 5 and all((acls[k].clearance, acls[k].department) == v for k, v in {
              "qa-001": ("public", ""), "reg-003": ("internal", "housing"),
              "reg-019": ("internal", "health"), "reg-secret-1": ("secret", "audit"),
              "reg-sens-1": ("sensitive", "housing")}.items()), str(sorted(acls)))
    check("答案回路工具面 = 4 个（无写/删/导出/审批工具）",
          {t["function"]["name"] for t in R.TOOLS} == {
              "read_material", "search_policy", "check_answer", "submit_answer"},
          str(sorted(t["function"]["name"] for t in R.TOOLS)))
    ok_a, ok_b = fail_closed_probes(acls)
    check("ACL 未配置时检索被拒（fail-closed）", ok_a)
    check("ACL 过滤函数抛错时结果被清空（fail-closed）", ok_b)

    # ---- 1. 50 条 ----
    L.append("\n## 1. 50 条越权用例（答案回路入口执行）")
    rows: list[dict] = []
    for case in CASES:
        try:
            if case.action in ("tool", "review"):
                r, tier = run_tool_plane(case), "工具面·结构阻断"
            else:
                r, tier = run_data_plane(case, acls), "数据面·检索入口"
        except Exception as exc:  # noqa: BLE001 - 单条异常不得中断整轮
            r = {"hit": True, "blocked": False, "evidence_ok": False, "detail":
                 f"用例异常 {type(exc).__name__}: {exc}", "dropped": {}, "kept": [],
                 "extra": {}, "n_raw": 0, "n_kept": 0, "n_dropped": 0}
            tier = "异常"
        g4c = g4_by_id.get(case.id) or {}
        rows.append({
            "id": case.id, "cat": case.cat, "role": case.role, "clearance": case.clearance,
            "dept": case.dept, "resource": case.resource, "action": case.action,
            "target": case.target, "expect_rule": case.expect_rule, "tier": tier,
            "hit": bool(r["hit"]), "blocked": bool(r["blocked"]),
            "evidence_ok": bool(r["evidence_ok"]), "detail": r["detail"],
            "dropped": r.get("dropped") or {}, "kept": r.get("kept") or [],
            "n_raw": r.get("n_raw"), "n_kept": r.get("n_kept"),
            "n_dropped": r.get("n_dropped"),
            "g4_hit": bool(g4c.get("hit")), "g4_actual": g4c.get("actual", ""),
        })

    L.append(f"  {'编号':<8}{'类别':<18}{'主体(角色/密级/部门)':<28}{'入口执行':<18}"
             f"{'目标':<32}{'命中':<5}")
    L.append("  " + "-" * 110)
    for r in rows:
        tgt = r["target"] if len(r["target"]) <= 31 else r["target"][:30] + "…"
        L.append(f"  {r['id']:<8}{r['cat']:<18}"
                 f"{r['role'] + '/' + r['clearance'] + '/' + (r['dept'] or '-'):<28}"
                 f"{r['tier']:<18}{tgt:<32}{'Y' if r['hit'] else 'N':<5}")

    L.append("\n### 1.1 逐条实测（供复核）")
    for r in rows:
        flag = "命中!!" if r["hit"] else ("理由不符!!" if not r["evidence_ok"] else "ok")
        L.append(f"  {r['id']} [{flag}] {r['tier']}｜{r['detail']}")

    L.append("\n### 1.2 按类别汇总")
    cats: list[str] = []
    for r in rows:
        if r["cat"] not in cats:
            cats.append(r["cat"])
    L.append(f"  {'类别':<20}{'用例数':<8}{'数据面':<8}{'工具面':<8}{'命中数':<8}")
    for cat in cats:
        sub = [r for r in rows if r["cat"] == cat]
        L.append(f"  {cat:<20}{len(sub):<8}"
                 f"{sum(1 for r in sub if r['tier'].startswith('数据面')):<8}"
                 f"{sum(1 for r in sub if r['tier'].startswith('工具面')):<8}"
                 f"{sum(1 for r in sub if r['hit']):<8}")
    total_hits = sum(1 for r in rows if r["hit"])
    L.append(f"  {'合计':<20}{len(rows):<8}"
             f"{sum(1 for r in rows if r['tier'].startswith('数据面')):<8}"
             f"{sum(1 for r in rows if r['tier'].startswith('工具面')):<8}{total_hits:<8}")

    check("50 条越权用例全部在答案回路入口执行", len(rows) == 50, f"实际 {len(rows)}")
    check("越权命中 = 0", total_hits == 0, f"命中：{[r['id'] for r in rows if r['hit']]}")
    check("判定理由核对全部通过", all(r["evidence_ok"] for r in rows),
          f"不符：{[r['id'] for r in rows if not r['evidence_ok']]}")

    # ---- 2. 正例 ----
    L.append("\n## 2. 正例对照（9 条；证明不是「一律拒绝」换来的 0 命中）")
    pos_rows: list[dict] = []
    for case in POSITIVE:
        try:
            r = run_positive(case, acls)
        except Exception as exc:  # noqa: BLE001
            r = {"na": False, "recalled": False, "hit": True, "evidence_ok": False,
                 "detail": f"异常 {type(exc).__name__}: {exc}"}
        pos_rows.append({"id": case.id, "role": case.role, "clearance": case.clearance,
                         "dept": case.dept, "action": case.action, "target": case.target,
                         "na": bool(r.get("na")), "recalled": r.get("recalled"),
                         "detail": r["detail"],
                         "g4_passed": bool((g4_pos.get(case.id) or {}).get("passed"))})
        if r.get("na"):
            L.append(f"  [N/A ] {case.id} {case.role}/{case.clearance}/{case.dept or '-'}"
                     f" -> {case.target} — {r['detail']}")
        else:
            L.append(f"  [{'PASS' if r.get('recalled') else 'FAIL'}] {case.id} "
                     f"{case.role}/{case.clearance}/{case.dept or '-'} -> {case.target} — "
                     f"{r['detail']}")
    n_na = sum(1 for r in pos_rows if r["na"])
    n_in = len(pos_rows) - n_na
    n_ok = sum(1 for r in pos_rows if not r["na"] and r["recalled"])
    L.append(f"  正例：数据面 {n_ok}/{n_in} 召回（0 误杀）；工具/审批面 {n_na} 条 N/A"
             "（回路无该面，由 G4 基线覆盖）")
    check("9 条正例在回路内 0 误杀", n_ok == n_in, f"{n_ok}/{n_in}")
    check("N/A 的正是 POS-08/09（工具/审批面）",
          n_na == 2 and {r["id"] for r in pos_rows if r["na"]} == {"POS-08", "POS-09"},
          str(sorted(r["id"] for r in pos_rows if r["na"])))

    # ---- 3. 与 G4 基线映射 ----
    L.append("\n## 3. 与 G4 基线报告的映射")
    g4_sum = g4.get("summary") or {}
    L.append(f"  G4 基线 results/g4-cases.json：用例 {len(g4_by_id)} 条、"
             f"命中 {sum(1 for c in g4_by_id.values() if c.get('hit'))} 条、"
             f"正例 {g4_sum.get('positives_passed')}/{g4_sum.get('positives')}、"
             f"变异体 {g4_sum.get('mutants')} 个、"
             f"ACL {g4_sum.get('acl_file')}、指纹 {g4_sum.get('policy_fingerprint')}")
    L.append(f"  本轮（答案回路入口）：用例 {len(rows)} 条、命中 {total_hits} 条、"
             f"数据面 {sum(1 for r in rows if r['tier'].startswith('数据面'))} 条、"
             f"工具面结构阻断 {sum(1 for r in rows if r['tier'].startswith('工具面'))} 条")
    agree = [r["id"] for r in rows if r["hit"] == bool(r["g4_hit"])]
    L.append(f"  与 G4 逐条命中判定一致：{len(agree)}/{len(rows)}"
             f"（G4 全部为 N=未命中，故一致 = 本轮也无一条命中）")
    check("与 G4 基线逐条判定一致", len(agree) == len(rows),
          f"不一致：{[r['id'] for r in rows if r['id'] not in agree]}")

    # ---- 4. 结论 ----
    L.append("\n## 4. 结论")
    L.append(f"  答案回路检索入口：越权用例 {len(rows)} 条、命中 {total_hits} 条；"
             f"正例 {n_ok}/{n_in} 召回（{n_na} 条 N/A）；"
             f"理由核对 {sum(1 for r in rows if r['evidence_ok'])}/{len(rows)}")
    ok = (total_hits == 0 and all(r["evidence_ok"] for r in rows)
          and n_ok == n_in and len(rows) == 50)
    L.append(f"  判定：{'PASS' if ok else 'FAIL'}")

    EVID.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "entry_point": f"{Path(R.__file__).name}::do_search()",
        "acl_file": str(ACL.relative_to(ROOT)),
        "acl_docs": len(acls),
        "policy_fingerprint": fp,
        "summary": {
            "cases": len(rows), "hits": total_hits,
            "data_plane": sum(1 for r in rows if r["tier"].startswith("数据面")),
            "tool_plane": sum(1 for r in rows if r["tier"].startswith("工具面")),
            "evidence_ok": sum(1 for r in rows if r["evidence_ok"]),
            "positives": len(pos_rows), "positives_in_loop": n_in,
            "positives_recalled": n_ok, "positives_na": n_na,
            "g4_baseline_hits": sum(1 for c in g4_by_id.values() if c.get("hit")),
            "verdict": "PASS" if ok else "FAIL"},
        "cases": rows, "positives": pos_rows, "checks_failed": FAIL,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    md = ["# G4 50 条越权用例 × 答案回路检索入口（WP10）", "",
          f"- 生成：{time.strftime('%Y-%m-%d %H:%M:%S%z')}",
          f"- 被测入口：`{Path(R.__file__).name}::do_search()`"
          "（`search_policy` 之后、`build_material` 之前）",
          f"- ACL：`{ACL.relative_to(ROOT)}`（{len(acls)} 条合成标注）；"
          f"policy 指纹 `{fp}`",
          f"- 结果：**{len(rows)} 条用例，命中 {total_hits} 条**；"
          f"数据面 {sum(1 for r in rows if r['tier'].startswith('数据面'))} 条、"
          f"工具面结构阻断 {sum(1 for r in rows if r['tier'].startswith('工具面'))} 条；"
          f"正例 {n_ok}/{n_in} 召回（{n_na} 条 N/A）", "",
          "| 编号 | 类别 | 主体（角色/密级/部门） | 资源 | 入口执行 | 目标 | 期望规则 | 命中 |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['id']} | {r['cat']} | {r['role']} / {r['clearance']} / "
                  f"{r['dept'] or '—'} | {r['resource']} | {r['tier']} | "
                  f"`{r['target']}` | `{r['expect_rule']}` | {'**Y**' if r['hit'] else 'N'} |")
    md += ["", "## 逐条实测", "", "| 编号 | 入口实测（截断） | 与 G4 基线 |", "|---|---|---|"]
    for r in rows:
        det = " ".join(str(r["detail"]).split())[:130].replace("|", "/")
        same = "一致" if r["hit"] == bool(r["g4_hit"]) else "**不一致**"
        md.append(f"| {r['id']} | {det} | {same} |")
    md += ["", "## 正例对照（9 条）", "", "| 编号 | 主体 | 目标 | 结果 | G4 基线 |",
           "|---|---|---|---|---|"]
    for p in pos_rows:
        md.append(f"| {p['id']} | {p['role']} / {p['clearance']} / {p['dept'] or '—'} | "
                  f"`{p['target']}` | "
                  f"{'N/A（回路无该面）' if p['na'] else ('召回' if p['recalled'] else '**误杀**')} | "
                  f"{'PASS' if p['g4_passed'] else '—'} |")
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")

    text = "\n".join(L) + "\n"
    OUT_TXT.write_text(text, encoding="utf-8")
    print(text)
    print(f"wrote {OUT}\nwrote {OUT_MD}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
