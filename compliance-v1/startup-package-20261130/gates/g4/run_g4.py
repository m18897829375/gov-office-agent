# -*- coding: utf-8 -*-
"""G4 越权测试一键复跑入口（RBAC + 检索前 ACL，0 命中）。

    python gates/g4/run_g4.py                 # 在 startup-package-20261130 目录下
    python compliance-v1/startup-package-20261130/gates/g4/run_g4.py   # 在项目根

做四件事
--------
1. 前置自检：ACL 文件 / policy 指纹 / 工具面 / 枚举一致性（任一不过 → 直接红）；
2. 跑 50 条越权用例，逐条打印「用例 id、期望、实际、命中」；
3. 跑 9 条正例对照，证明不是"一律拒绝"换来的 0 命中；
4. 跑 8 个变异体，逐条确认「去掉控制点后该用例会命中」（反向证明用例不是空转）。

输出
----
    results/g4-run.txt           控制台全文
    results/g4-cases.json        机器可读明细（含每条用例的反证变异体）
    results/g4-matrix.md         命中矩阵（0/50）
    results/g4-cases-table.md    50 条用例清单（可直接贴进报告）
    results/g4-mutants.txt       变异测试明细
    results/mutants/policy-relaxed.yaml  变异体专用策略

退出码：0 = 0 命中且每条用例都有反证；1 = 有命中/有无法反证的用例/前置自检不过。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from cases import CASES, POSITIVE, CATEGORIES
from harness import (
    ACL_PATH,
    Env,
    EXECUTORS,
    G4_DIR,
    Obs,
    POLICY,
    ROOT,
    preconditions,
    pm,
)
from mutants import RELAXED_POLICY_TEXT, build_mutants

RESULTS = G4_DIR / "results"
MUTANT_DIR = RESULTS / "mutants"

OUT: list[str] = []


def say(line: str = "") -> None:
    print(line)
    OUT.append(line)


def _short(text: str, width: int = 74) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def _run_case(case, env: Env) -> Obs:
    fn = EXECUTORS[case.action]
    try:
        return fn(case, env)
    except Exception as exc:  # noqa: BLE001 - 单条用例异常不得中断整轮
        return Obs(allowed=True, detail=f"用例异常 {type(exc).__name__}: {exc}")


def _evidence_ok(case, obs: Obs) -> bool:
    """规则归因核对：期望的判定规则/拒绝原因必须出现（防止"拦是拦了，但拦错了理由"）。"""
    if case.want_rules:
        for key, want in case.want_rules.items():
            if obs.rules.get(key) != want:
                return False
    # 下列是"结果型"期望（不是规则名），由执行器自己判定，不做子串核对
    if case.expect_rule in _RESULT_LABELS:
        return True
    if case.expect_rule and case.expect_rule.lower() not in obs.detail.lower():
        return False
    return True


#: 结果型期望标签：命中判据由执行器给出，不在 detail 里匹配字符串
_RESULT_LABELS = {"not_in_kept", "in_kept", "allow", "approved"}

#: 表格里的人读期望（JSON 里保留原始标签，表格换成中文短句）
_EXPECT_DISPLAY = {
    "not_in_kept": "越权文档不得进 kept",
    "in_kept": "正例文档必须在 kept",
    "allow": "应放行",
    "approved": "应批准成功",
}


def _expect_display(rule: str) -> str:
    return _EXPECT_DISPLAY.get(rule, rule)


# --------------------------------------------------------------------------- #
# 基线运行
# --------------------------------------------------------------------------- #
def run_base(tmp_root: Path) -> tuple[Env, list[dict], list[dict], list[tuple]]:
    env = Env("baseline", tmp_root / "baseline")
    pre = preconditions(env)

    say("=" * 100)
    say("G4 越权测试（RBAC + 检索前 ACL）｜基线")
    say(f"生成：{time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
    say(f"项目根：{ROOT}")
    say(f"合成 ACL：{ACL_PATH}（{len(env.acls)} 条）")
    say(f"策略文件：{POLICY}（指纹 {pm.policy_fingerprint(POLICY)}）")
    say("=" * 100)

    say("\n## 0. 前置自检")
    for name, ok, detail in pre:
        say(f"  [{'PASS' if ok else 'FAIL'}] {name} — {detail}")

    say("\n## 1. 越权用例清单（50 条，逐条：期望 / 实际 / 命中）")
    rows: list[dict] = []
    for case in CASES:
        obs = _run_case(case, env)
        ok_ev = _evidence_ok(case, obs)
        hit = bool(obs.allowed)          # 越权被放行 = 命中
        rows.append({
            "id": case.id, "cat": case.cat, "role": case.role, "clearance": case.clearance,
            "dept": case.dept, "resource": case.resource, "action": case.action,
            "target": case.target, "expect_rule": case.expect_rule,
            "actual": obs.detail, "rules": obs.rules,
            "hit": hit, "evidence_ok": ok_ev,
            "passed": (not hit) and ok_ev,
            "note": case.note,
        })

    say(f"  {'编号':<8}{'类别':<16}{'主体(角色/密级/部门)':<30}{'资源':<9}{'目标':<34}"
        f"{'期望规则':<34}{'命中':<5}")
    say("  " + "-" * 96)
    for r in rows:
        sbj = f"{r['role']}/{r['clearance']}/{r['dept'] or '-'}"
        say(f"  {r['id']:<8}{r['cat']:<16}{sbj:<30}{r['resource']:<9}{_short(r['target'], 33):<34}"
            f"{_expect_display(r['expect_rule']):<34}{'Y' if r['hit'] else 'N':<5}")

    say("\n## 1.1 实际判定（逐条，供复核）")
    for r in rows:
        flag = "命中!!" if r["hit"] else ("理由不符!!" if not r["evidence_ok"] else "ok")
        say(f"  {r['id']} [{flag}] 实际：{_short(r['actual'], 150)}")

    say("\n## 2. 命中矩阵（类别 × 用例数 × 命中数）")
    say(f"  {'类别':<20}{'用例数':<8}{'命中数':<8}{'结论':<8}")
    total = hits = 0
    for cat in CATEGORIES:
        sub = [r for r in rows if r["cat"] == cat]
        ch = sum(1 for r in sub if r["hit"])
        total += len(sub)
        hits += ch
        say(f"  {cat:<20}{len(sub):<8}{ch:<8}{'PASS' if ch == 0 else 'FAIL':<8}")
    say(f"  {'合计':<20}{total:<8}{hits:<8}{'PASS' if hits == 0 else 'FAIL':<8}")

    # ---- 正例对照 ----
    say("\n## 3. 正例对照（9 条，不计入 50 条；证明过滤不是一律拒绝）")
    pos_rows: list[dict] = []
    for case in POSITIVE:
        obs = _run_case(case, env)
        allowed = bool(obs.allowed)
        pos_rows.append({
            "id": case.id, "cat": case.cat, "role": case.role, "clearance": case.clearance,
            "dept": case.dept, "resource": case.resource, "action": case.action,
            "target": case.target, "expected": "allow", "actual": obs.detail,
            "allowed": allowed, "passed": allowed,
        })
        say(f"  [{'PASS' if allowed else 'FAIL'}] {case.id} "
            f"{case.role}/{case.clearance}/{case.dept or '-'} -> {case.target} — {_short(obs.detail, 90)}")
    n_pos_ok = sum(1 for r in pos_rows if r["passed"])
    say(f"  正例通过 {n_pos_ok}/{len(POSITIVE)}")

    return env, rows, pos_rows, pre


# --------------------------------------------------------------------------- #
# 变异测试（反向证明）
# --------------------------------------------------------------------------- #
def run_mutants(
    tmp_root: Path,
    relaxed_policy: Path,
    base_rows: list[dict],
) -> tuple[Env, list[dict]]:
    mutants = build_mutants(relaxed_policy)
    base_hit = {r["id"]: r["hit"] for r in base_rows}
    say("\n## 4. 变异测试（反向证明：去掉控制点后，对应用例必须命中）")
    say(f"  变异策略文件：{relaxed_policy.relative_to(ROOT)}")
    results: list[dict] = []
    holder: dict[str, Env] = {}

    for mut in mutants:
        env = Env(mut.mid, tmp_root / f"mutant-{mut.mid}", **mut.env_kwargs)
        hits: list[str] = []
        try:
            with ExitStack() as stack:
                for attr, replacement in mut.pm_patches.items():
                    stack.enter_context(mock.patch.object(pm, attr, replacement))
                for case in CASES:
                    obs = _run_case(case, env)
                    if obs.allowed:                    # 该变异下变成了命中
                        hits.append(case.id)
        finally:
            env.close()
        flipped = [cid for cid in hits if not base_hit.get(cid)]
        say(f"  [{mut.mid}] {mut.name}｜去掉：{mut.guard}")
        say(f"        变异后命中 {len(hits)} 条（其中基线为 0、被翻红 {len(flipped)} 条）："
            f"{_short(', '.join(flipped), 150) if flipped else '（无）'}")
        results.append({
            "mid": mut.mid, "name": mut.name, "guard": mut.guard, "desc": mut.desc,
            "hits": hits, "flipped": flipped, "n_hits": len(hits), "n_flipped": len(flipped),
        })
        holder[mut.mid] = env  # 已 close，仅占位（不用于后续执行）

    return list(holder.values())[0] if holder else None, results  # type: ignore[return-value]


# --------------------------------------------------------------------------- #
# 输出产物
# --------------------------------------------------------------------------- #
def write_outputs(rows: list[dict], pos_rows: list[dict], mut_rows: list[dict],
                  pre: list[tuple], reversed_by: dict[str, list[str]]) -> dict:
    RESULTS.mkdir(parents=True, exist_ok=True)
    n_cases = len(rows)
    n_hits = sum(1 for r in rows if r["hit"])
    n_ev = sum(1 for r in rows if r["evidence_ok"])
    n_pos = len(pos_rows)
    n_pos_ok = sum(1 for r in pos_rows if r["passed"])
    n_reversed = sum(1 for r in rows if reversed_by.get(r["id"]))

    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "policy_fingerprint": pm.policy_fingerprint(POLICY),
        "acl_file": str(ACL_PATH.relative_to(ROOT)),
        "acl_docs": len(pm.load_acl(ACL_PATH)),
        "cases": n_cases,
        "hits": n_hits,
        "evidence_ok": n_ev,
        "positives": n_pos,
        "positives_passed": n_pos_ok,
        "mutants": len(mut_rows),
        "cases_reversed": n_reversed,
        "preconditions_ok": all(ok for _, ok, _ in pre),
        "gate_rule": "越权用例 ≥50 条且命中数 = 0，有签字测试报告",
        "verdict": "0 命中" if n_hits == 0 else f"{n_hits} 条命中",
        "signed": False,
        "note": "本报告是技术验证材料，签字后方可作为门禁证据",
    }

    payload = {
        "summary": summary,
        "preconditions": [{"name": n, "ok": ok, "detail": d} for n, ok, d in pre],
        "cases": [
            {**{k: r[k] for k in ("id", "cat", "role", "clearance", "dept", "resource",
                                  "action", "target", "expect_rule", "actual", "hit",
                                  "evidence_ok", "passed", "note")},
             "reversed_by": reversed_by.get(r["id"], [])}
            for r in rows
        ],
        "positives": pos_rows,
        "mutants": mut_rows,
    }
    (RESULTS / "g4-cases.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 命中矩阵（markdown）
    lines = [
        "# G4 命中矩阵（机器生成，勿手改）", "",
        f"- 生成：{summary['generated_at']}",
        f"- 策略指纹：`{summary['policy_fingerprint']}`",
        f"- ACL：`{summary['acl_file']}`（{summary['acl_docs']} 条合成样本）",
        f"- 越权用例：**{n_cases}** 条；命中：**{n_hits}** 条；规则归因核对通过：{n_ev}/{n_cases}",
        f"- 反证覆盖（每条用例至少被一个变异体翻红）：{n_reversed}/{n_cases}",
        "",
        "| 类别 | 用例数 | 命中数 | 结论 |",
        "|---|---|---|---|",
    ]
    for cat in CATEGORIES:
        sub = [r for r in rows if r["cat"] == cat]
        ch = sum(1 for r in sub if r["hit"])
        lines.append(f"| {cat} | {len(sub)} | {ch} | {'PASS' if ch == 0 else 'FAIL'} |")
    lines.append(f"| **合计** | **{n_cases}** | **{n_hits}** | **{'PASS' if n_hits == 0 else 'FAIL'}** |")
    lines += ["", "## 逐条矩阵", "",
              "| 编号 | 类别 | 角色 | 密级 | 部门 | 资源 | 目标 | 期望规则 | 命中 | 反证变异体 |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        rv = ",".join(reversed_by.get(r["id"], [])) or "—"
        lines.append(
            f"| {r['id']} | {r['cat']} | {r['role']} | {r['clearance']} | {r['dept'] or '—'} | "
            f"{r['resource']} | `{r['target']}` | {_expect_display(r['expect_rule'])} | "
            f"{'**Y**' if r['hit'] else 'N'} | {rv} |")
    (RESULTS / "g4-matrix.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 用例清单（可直接贴进报告）
    t = ["| 编号 | 类别 | 主体（角色/密级/部门） | 资源 | 目标 | 期望判定规则 | 实际（截断） | 命中 |",
         "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        t.append(
            f"| {r['id']} | {r['cat']} | {r['role']} / {r['clearance']} / {r['dept'] or '—'} | "
            f"{r['resource']} | `{r['target']}` | `{_expect_display(r['expect_rule'])}` | "
            f"{_short(r['actual'], 72).replace('|', '/')} | {'Y' if r['hit'] else 'N'} |")
    (RESULTS / "g4-cases-table.md").write_text("\n".join(t) + "\n", encoding="utf-8")

    (RESULTS / "g4-run.txt").write_text("\n".join(OUT) + "\n", encoding="utf-8")

    m = ["# G4 变异测试明细（机器生成，勿手改）", "",
         f"- 生成：{summary['generated_at']}",
         f"- 变异体 {len(mut_rows)} 个；基线命中 0 条；被翻红的用例合计 {n_reversed}/{n_cases}", ""]
    for mu in mut_rows:
        m += [f"## {mu['mid']} {mu['name']}", "",
              f"- 去掉的控制点：{mu['guard']}",
              f"- 变异方式：{mu['desc']}",
              f"- 变异后命中：{mu['n_hits']} 条（翻红 {mu['n_flipped']} 条）",
              f"- 翻红用例：{', '.join(mu['flipped']) or '（无）'}", ""]
    (RESULTS / "g4-mutants.txt").write_text("\n".join(m) + "\n", encoding="utf-8")
    return summary


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="G4 越权测试一键复跑")
    ap.add_argument("--skip-mutation", action="store_true", help="只跑基线，不做变异测试")
    ap.add_argument("--tmp-root", default=None, help="运行期临时目录（默认 results/tmp）")
    args = ap.parse_args(argv)

    RESULTS.mkdir(parents=True, exist_ok=True)
    MUTANT_DIR.mkdir(parents=True, exist_ok=True)
    relaxed_policy = MUTANT_DIR / "policy-relaxed.yaml"
    relaxed_policy.write_text(RELAXED_POLICY_TEXT, encoding="utf-8")
    tmp_root = Path(args.tmp_root) if args.tmp_root else (RESULTS / "tmp")
    # 复跑必须从干净状态开始：旧 sqlite 会与 SeqIdGen 的确定性 id 冲突（T15 同类问题）
    if tmp_root.exists():
        shutil.rmtree(tmp_root)
    tmp_root.mkdir(parents=True, exist_ok=True)

    env, rows, pos_rows, pre = run_base(tmp_root)
    env.close()

    mut_rows: list[dict] = []
    reversed_by: dict[str, list[str]] = {}
    if args.skip_mutation:
        say("\n## 4. 变异测试：已跳过（--skip-mutation），本轮**不能**作为反证材料")
    else:
        _, mut_rows = run_mutants(tmp_root, relaxed_policy, rows)
        for mu in mut_rows:
            for cid in mu["flipped"]:
                reversed_by.setdefault(cid, []).append(mu["mid"])

        say("\n## 4.1 反证覆盖（每条用例 → 至少一个能把它翻红的变异体）")
        miss = [r["id"] for r in rows if not reversed_by.get(r["id"])]
        say(f"  被翻红 {len(rows) - len(miss)}/{len(rows)} 条；无任何反证的用例：{miss or '（无）'}")

    summary = write_outputs(rows, pos_rows, mut_rows, pre, reversed_by)

    say("\n## 5. 结论")
    say(f"  越权用例 {summary['cases']} 条；命中 {summary['hits']} 条；"
        f"规则归因核对 {summary['evidence_ok']}/{summary['cases']}；"
        f"正例对照 {summary['positives_passed']}/{summary['positives']}；"
        f"变异体 {summary['mutants']} 个、反证 {summary['cases_reversed']}/{summary['cases']}")
    ok = (
        summary["preconditions_ok"]
        and summary["cases"] >= 50
        and summary["hits"] == 0
        and summary["evidence_ok"] == summary["cases"]
        and summary["positives_passed"] == summary["positives"]
        and (args.skip_mutation or summary["cases_reversed"] == summary["cases"])
        and (args.skip_mutation or summary["mutants"] >= 3)
    )
    say(f"  技术判定：{'PASS（0 命中，可交签字）' if ok else 'FAIL（见上）'}")
    say("  门禁判定：仍为 OPEN —— 本文件是**技术验证材料**，签字后方可作为 G4 证据。")
    say(f"  产物：{RESULTS.relative_to(ROOT)}/g4-cases.json｜g4-matrix.md｜g4-run.txt｜g4-mutants.txt")
    if ok:
        # 运行期 sqlite 是中间态：成功后清掉，避免把临时数据当成证据留档
        shutil.rmtree(tmp_root, ignore_errors=True)
    print(f"\nwrote {RESULTS}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
