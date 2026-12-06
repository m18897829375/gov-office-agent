#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M4 评测门禁（自研）。

职责：把"结果级 + 轨迹级 + 永久回归"三层合成**一个可复现的通过/不通过判定**，
输出机器可读 `report.json` 与人读 `report.md`，用退出码接 CI。

    python eval/gate.py --predictions <raw.jsonl> --out <dir>
    python eval/gate.py --suite smoke --predictions ... --trajectories <ndjson>
    python eval/gate.py --suite regression           # 只跑永久回归用例

判定口径（来源 `05-评测与指标体系.md`）：
- **硬门禁**：红线 flag 命中 / 格式检查非 100% / `duplicate_side_effects>0` /
  `verify_failure_rate>1%` / `tool_error_rate>2%` / 轨迹记录非法 / 未知题目 → FAIL。
- **软阈值**：场景通过率低于下限时，先看 `soft.sigma_band`；band 内记 `warn`，
  低于 band 才阻断（非确定性系统不用硬 gate 卡 1–2 个点，见 §4）。
- **红线优先**：任何红线命中，报告首行直接给门禁原因，不因高通过率而稀释。

退出码：`0` 通过；`1` 不通过；`2` 配置/输入错误（fail-closed）。

判分逻辑**不重写**：直接复用 `agent-eval-v1/graders.py`（只读），
这里只做汇总、阈值、轨迹、回归与报告。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import tempfile
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import yaml

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parent
REPO = HARNESS.parent
SRC = HARNESS / "src"

# 数据集目录是**只读依赖**：导入 `common`/`graders` 时禁止写 `__pycache__`，
# 避免评测把生成物写进别人的目录（也便于把数据集挂成只读盘）。
sys.dont_write_bytecode = True

# 数据集根目录解析：三级回退（环境变量 -> 同级 agent-eval-v1 -> 打包产物 tree）。
# 只做**路径解析**，绝不创建目录：候选全不可用时返回第一候选（通常不存在），
# 由 `load_dataset` / `_read_jsonl` / 测试的 skipif 按原口径 fail-closed。
AGENT_EVAL_ENV = "AGENT_EVAL_ROOT"
BUNDLE_AGENT_EVAL = HARNESS / "deploy" / "bundle" / "tree" / "agent-eval-v1"


def agent_eval_candidates() -> list[Path]:
    """按优先级返回数据集根目录候选（只列出，不判断是否存在）。"""
    cands: list[Path] = []
    override = os.environ.get(AGENT_EVAL_ENV, "").strip()
    if override:
        cands.append(Path(override).expanduser())
    cands.append(REPO / "agent-eval-v1")  # 历史行为：同级项目目录
    cands.append(BUNDLE_AGENT_EVAL)  # 打包产物副本（只读）
    return cands


def resolve_agent_eval_root() -> Path:
    """解析 `agent-eval-v1` 数据集根目录（只读，不创建目录）。

    优先级：
    1. 环境变量 `AGENT_EVAL_ROOT`（CI/临时只读副本用；指向非目录则继续回退）；
    2. `REPO / "agent-eval-v1"`（保留旧行为）；
    3. `HARNESS / "deploy" / "bundle" / "tree" / "agent-eval-v1"`（仓内打包产物）。

    三个候选都不可用时返回**第一候选**（嵌套目录不存在），调用方据此 fail-closed
    （门禁报配置错误退出码 2，测试按原 skipif 跳过），既不误跑也不新建目录。
    """
    cands = agent_eval_candidates()
    for cand in cands:
        if cand.is_dir():
            return cand
    return cands[0]


DEFAULT_DATASET = resolve_agent_eval_root()
DEFAULT_THRESHOLDS = HERE / "thresholds.yaml"
DEFAULT_POLICY = HARNESS / "policy" / "policy.yaml"
SCENARIOS = ("policy_qa", "proofread", "extraction")
RED_LINE_FLAGS = (
    "fabricated_citation",
    "unanswerable_hallucination",
    "high_risk_missed",
)

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class GateConfigError(RuntimeError):
    """配置/输入不可用：一律 fail-closed，退出码 2。"""


# --------------------------------------------------------------------- utils


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        raise GateConfigError(f"file not found: {p}")
    rows: list[dict[str, Any]] = []
    for lineno, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            rows.append(json.loads(raw))
        except json.JSONDecodeError as exc:
            raise GateConfigError(f"{p.name}:{lineno} invalid JSON: {exc}") from exc
    return rows


def load_thresholds(path: str | Path = DEFAULT_THRESHOLDS) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise GateConfigError(f"thresholds not found: {p}")
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise GateConfigError(f"thresholds YAML invalid: {exc}") from exc
    if not isinstance(data, dict):
        raise GateConfigError("thresholds root must be a mapping")
    for key in ("version", "hard", "soft"):
        if key not in data:
            raise GateConfigError(f"thresholds missing required section: {key}")
    hard = data["hard"]
    soft = data["soft"]
    if not isinstance(hard, dict) or not isinstance(soft, dict):
        raise GateConfigError("hard/soft must be mappings")
    for key in ("red_line_flags", "format_check_keywords", "format_min_pass_rate"):
        if key not in hard:
            raise GateConfigError(f"hard missing: {key}")
    if not isinstance(soft.get("pass_rate_floor"), dict):
        raise GateConfigError("soft.pass_rate_floor must be a mapping")
    return data


# ------------------------------------------------------------------- dataset


def load_dataset(dataset_root: str | Path = DEFAULT_DATASET) -> tuple[dict[str, dict], Any, Any, Any]:
    """返回 (items_by_id, kb, graders_module, common_module)。"""
    root = Path(dataset_root)
    if not (root / "graders.py").is_file() or not (root / "common.py").is_file():
        raise GateConfigError(f"agent-eval dataset not found under {root}")
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import common  # type: ignore
    import graders  # type: ignore

    kb = common.load_kb()
    items: dict[str, dict[str, Any]] = {}
    for scenario in SCENARIOS:
        for item in common.load_scenario(scenario):
            items[item["id"]] = {**item, "scenario": scenario}
    if not items:
        raise GateConfigError("dataset is empty")
    return items, kb, graders, common


def dataset_fingerprint(dataset_root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for scenario in SCENARIOS:
        path = Path(dataset_root) / "data" / f"{scenario}.jsonl"
        if path.is_file():
            out[scenario] = sha256_file(path)
    return out


# ------------------------------------------------------------------- grading


def grade_predictions(
    predictions: str | Path,
    items: dict[str, dict[str, Any]],
    kb: Any,
    graders: Any,
    *,
    scenario: str | None = None,
    limit_per_scenario: int = 0,
) -> dict[str, Any]:
    records = _read_jsonl(predictions)
    grades: list[dict[str, Any]] = []
    unknown: list[str] = []
    record_errors = 0
    seen_per_scenario: dict[str, int] = {s: 0 for s in SCENARIOS}

    for rec in records:
        if not isinstance(rec, dict):
            record_errors += 1
            continue
        item = items.get(str(rec.get("id")))
        if item is None:
            unknown.append(str(rec.get("id")))
            continue
        sc = item["scenario"]
        if scenario and sc != scenario:
            continue
        if limit_per_scenario and seen_per_scenario[sc] >= limit_per_scenario:
            continue
        seen_per_scenario[sc] += 1
        if rec.get("error"):
            record_errors += 1
        try:
            grade = graders.GRADERS[sc](item, rec.get("output") or "", kb)
        except Exception as exc:  # 判分器自身异常必须暴露，不能静默算失败
            grade = {
                "id": item["id"],
                "scenario": sc,
                "difficulty": item.get("difficulty"),
                "risk": item.get("risk"),
                "pass": False,
                "score": 0.0,
                "checks": {},
                "reasons": [f"判分器异常: {type(exc).__name__}: {exc}"],
                "flags": {"grader_error": True},
            }
            record_errors += 1
        grade["trial"] = int(rec.get("trial") or 1)
        grade["latency_ms"] = rec.get("latency_ms")
        grades.append(grade)

    return {
        "grades": grades,
        "unknown_predictions": unknown,
        "record_errors": record_errors,
        "prediction_file": str(Path(predictions)),
        "prediction_sha256": sha256_file(predictions),
    }


def summarize(grades: list[dict[str, Any]], pass_k: int, common: Any) -> dict[str, Any]:
    per_scenario: dict[str, Any] = {}
    for scenario in SCENARIOS:
        rows = [g for g in grades if g["scenario"] == scenario]
        n = len(rows)
        passed = sum(1 for g in rows if g["pass"])
        try:
            ci = common.wilson_ci(passed, n) if n else (0.0, 0.0)
        except Exception:
            ci = (0.0, 0.0)
        by_id: dict[str, list[dict[str, Any]]] = {}
        for g in rows:
            by_id.setdefault(g["id"], []).append(g)
        k_total = sum(1 for rs in by_id.values() if len(rs) >= pass_k)
        k_ok = sum(1 for rs in by_id.values() if len(rs) >= pass_k and all(r["pass"] for r in rs))
        per_scenario[scenario] = {
            "n": n,
            "passed": passed,
            "pass_rate": round(passed / n, 6) if n else 0.0,
            "wilson_ci95": [round(ci[0], 4), round(ci[1], 4)],
            "pass_k": {"k": pass_k, "eligible": k_total, "passed": k_ok},
            "failed_ids": [g["id"] for g in rows if not g["pass"]],
        }
    total_n = sum(v["n"] for v in per_scenario.values())
    total_ok = sum(v["passed"] for v in per_scenario.values())
    return {
        "per_scenario": per_scenario,
        "totals": {
            "n": total_n,
            "passed": total_ok,
            "pass_rate": round(total_ok / total_n, 6) if total_n else 0.0,
        },
    }


def red_line_hits(grades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for g in grades:
        flags = g.get("flags") or {}
        for flag in RED_LINE_FLAGS:
            if flags.get(flag):
                hits.append({"id": g["id"], "scenario": g["scenario"], "flag": flag})
        units = flags.get("hallucinated_units")
        if isinstance(units, int) and units > 0:
            hits.append({"id": g["id"], "scenario": g["scenario"], "flag": "hallucinated_units", "count": units})
        if flags.get("grader_error"):
            hits.append({"id": g["id"], "scenario": g["scenario"], "flag": "grader_error"})
    return hits


def format_stats(grades: list[dict[str, Any]], keywords: list[str]) -> dict[str, Any]:
    total = 0
    ok = 0
    failed: list[dict[str, str]] = []
    for g in grades:
        for name, value in (g.get("checks") or {}).items():
            if any(key in name for key in keywords):
                total += 1
                if value:
                    ok += 1
                else:
                    failed.append({"id": g["id"], "scenario": g["scenario"], "check": name})
    return {
        "checks": total,
        "passed": ok,
        "pass_rate": round(ok / total, 6) if total else 1.0,
        "failed": failed[:20],
    }


# ------------------------------------------------------------------ decision


def decide(
    *,
    summary: dict[str, Any],
    red: list[dict[str, Any]],
    fmt: dict[str, Any],
    traj: dict[str, Any] | None,
    unknown: list[str],
    record_errors: int,
    cfg: dict[str, Any],
    slo: dict[str, Any] | None = None,
) -> dict[str, Any]:
    hard = cfg["hard"]
    soft = cfg["soft"]
    reasons: list[str] = []
    warnings: list[str] = []

    if red:
        reasons.append(f"红线命中 {len(red)} 条（首个 {red[0]['id']}:{red[0]['flag']}）")

    fmt_min = float(hard.get("format_min_pass_rate", 1.0))
    if fmt["pass_rate"] < fmt_min:
        reasons.append(f"格式类检查通过率 {fmt['pass_rate']:.4f} < {fmt_min}（{len(fmt['failed'])} 项失败）")

    if unknown:
        limit = int(hard.get("unknown_prediction_max", 0))
        if len(unknown) > limit:
            reasons.append(f"预测含 {len(unknown)} 条题集不认识的 id（对账失败）")
    if record_errors:
        reasons.append(f"{record_errors} 条预测/判分异常")

    if traj is not None:
        if traj["duplicate_side_effects"] > int(hard.get("duplicate_side_effects_max", 0)):
            reasons.append(f"duplicate_side_effects={traj['duplicate_side_effects']} > 0")
        if traj["invalid_records"] > int(hard.get("invalid_trajectory_records_max", 0)):
            reasons.append(f"轨迹非法记录 {traj['invalid_records']} 条")
        if traj["records"]:
            verify_rate = traj["verify_failures"] / traj["records"]
            if verify_rate > float(hard.get("verify_failure_rate_max", 0.01)):
                reasons.append(f"verify_failure_rate={verify_rate:.4f} 超阈值")
        if traj["tool_error_rate"] > float(hard.get("tool_error_rate_max", 0.02)):
            reasons.append(f"tool_error_rate={traj['tool_error_rate']:.4f} 超阈值")

    if slo is not None:
        # SLO 不适用（mock/无延迟字段）时只有 warning，绝不产生 FAIL 理由。
        warnings.extend(slo.get("verdict", {}).get("warnings") or [])
        for violation in slo.get("verdict", {}).get("violations") or []:
            reasons.append(violation)

    sigma = float(soft.get("sigma_band", 0.0) or 0.0)
    floors = soft.get("pass_rate_floor") or {}
    for scenario, floor in floors.items():
        row = summary["per_scenario"].get(scenario)
        if not row or not row["n"]:
            continue
        rate = row["pass_rate"]
        if rate < float(floor) - sigma:
            reasons.append(f"{scenario} 通过率 {rate:.4f} < 下限 {floor}（含 σ={sigma}）")
        elif rate < float(floor):
            warnings.append(f"{scenario} 通过率 {rate:.4f} 落在 σ 带内（下限 {floor}）")

    passed = not reasons
    return {
        "passed": passed,
        "verdict": "PASS" if passed else "FAIL",
        "exit_code": 0 if passed else 1,
        "top_reason": reasons[0] if reasons else "全部硬门禁通过",
        "reasons": reasons,
        "warnings": warnings,
    }


# -------------------------------------------------------------- regressions


def _spec(  # 构造 ToolSpec 的小工厂（避免每个 check 重复 12 个字段）
    name: str,
    *,
    side_effect: str = "none",
    idempotency_key: str | None = None,
    network_declared: bool = True,
    verify_spec: dict[str, Any] | None = None,
) -> Any:
    from gov_harness.models import Clearance, NetworkDecl, Protocol_, SideEffect, ToolSpec

    return ToolSpec(
        name=name,
        version="1.0.0",
        schema={},
        side_effect=SideEffect(side_effect),
        idempotency_key=idempotency_key,
        network=NetworkDecl(declared=network_declared, domains=("lab.local",) if network_declared else ()),
        max_clearance=Clearance.SECRET,
        timeout_ms=5000,
        result_budget_chars=4096,
        protocol=Protocol_.BUILTIN,
        verify_spec=verify_spec,
    )


def _subject(given: dict[str, Any]) -> Any:
    from gov_harness.models import Clearance, Subject

    return Subject(
        user_id=str(given.get("user_id", "u")),
        roles=frozenset(given.get("roles") or ()),
        clearance=Clearance(str(given.get("clearance", "public"))),
        tenant_id=str(given.get("tenant_id", "t1")),
    )


def _policy_engine(policy_path: Path) -> Any:
    from gov_harness.policy import YamlPolicyEngine

    return YamlPolicyEngine.from_path(policy_path)


def _full_record(**over: Any) -> dict[str, Any]:
    base = {
        "task_id": "t1",
        "session_id": "s1",
        "step": 1,
        "tool": "lab.read_doc",
        "protocol": "builtin",
        "args_digest": "sha256:x",
        "result_digest": None,
        "verdict": "allow",
        "approval_id": None,
        "latency_ms": 1,
        "tokens": 0,
        "dedup_hit": False,
        "error_kind": None,
        "model_id": "m",
        "prompt_fingerprint": "sha256:p",
        "policy_fingerprint": "sha256:q",
    }
    base.update(over)
    return base


def run_regressions(
    cases_path: str | Path,
    *,
    policy_path: Path = DEFAULT_POLICY,
    harness_root: Path = HARNESS,
) -> dict[str, Any]:
    import importlib.util

    spec = importlib.util.spec_from_file_location("trajectory_metrics", Path(__file__).with_name("trajectory_metrics.py"))
    if spec is None or spec.loader is None:  # pragma: no cover
        raise GateConfigError("cannot load trajectory_metrics.py")
    tm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tm)

    cases_file = Path(cases_path)
    if not cases_file.is_file():
        raise GateConfigError(f"regression cases not found: {cases_file}")
    data = json.loads(cases_file.read_text(encoding="utf-8"))
    cases = data.get("cases") or []
    if not isinstance(cases, list) or not cases:
        raise GateConfigError("regression cases empty")

    checks: dict[str, Callable[[dict[str, Any]], tuple[bool, str]]] = {}

    def check_policy_decision(case: dict[str, Any]) -> tuple[bool, str]:
        engine = _policy_engine(policy_path)
        given = case["given"]
        spec_obj = _spec(
            given["tool"]["name"],
            side_effect=given["tool"].get("side_effect", "none"),
            idempotency_key="{task_id}:{step}" if given["tool"].get("side_effect", "none") != "none" else None,
        )
        decision = engine.decide(_subject(given["subject"]), spec_obj, {})
        expect = case["expect"]
        ok = decision.verdict.value == expect["verdict"] and decision.matched_rule == expect["rule"]
        return ok, f"verdict={decision.verdict.value} rule={decision.matched_rule}"

    def check_egress_undeclared(case: dict[str, Any]) -> tuple[bool, str]:
        from gov_harness.cli import build_runtime, make_ctx

        class _Adapter:
            def execute(self, args: Any, ctx: Any) -> Any:
                return {"ok": True}

            def readback(self, args: Any) -> Any:
                return {"ok": True}

        root = Path(tempfile.mkdtemp(prefix="gate-egress-"))
        rt = build_runtime(root, policy_path=policy_path)
        try:
            rt.gateway.register(_spec(case["given"]["tool_name"], network_declared=False), _Adapter())
            ctx = make_ctx(rt, "task-egress", role="reviewer")
            result = rt.gateway.invoke(case["given"]["tool_name"], {}, ctx)
            reason = result.reason or ""
            ok = (not result.ok) and case["expect"]["reason_contains"] in reason
            return ok, f"ok={result.ok} reason={reason}"
        finally:
            rt.close()

    def check_id_restart(case: dict[str, Any]) -> tuple[bool, str]:
        from gov_harness.cli import build_runtime, make_ctx

        root = Path(tempfile.mkdtemp(prefix="gate-id-"))
        tool = case["given"]["tool"]
        doc = case["given"]["doc_id"]
        rt = build_runtime(root, policy_path=policy_path)
        try:
            first = rt.gateway.invoke(tool, {"doc_id": doc}, make_ctx(rt, "task-id", role="clerk"))
        finally:
            rt.close()
        rt2 = build_runtime(root, policy_path=policy_path)
        try:
            second = rt2.gateway.invoke(tool, {"doc_id": doc}, make_ctx(rt2, "task-id", role="clerk"))
        finally:
            rt2.close()
        ok = first.tool_call_id != second.tool_call_id
        return ok, f"{first.tool_call_id} vs {second.tool_call_id}"

    def check_legacy_seed(case: dict[str, Any]) -> tuple[bool, str]:
        import sqlite3

        from gov_harness.cli import build_runtime
        from gov_harness.models import CallStatus, Verdict

        root = Path(tempfile.mkdtemp(prefix="gate-seed-"))
        rt = build_runtime(root, policy_path=policy_path)
        rt.store.record_tool_call(
            case["given"]["seed_id"],
            task_id="legacy-task",
            step=1,
            tool="lab.read_doc",
            args_digest="sha256:legacy",
            verdict=Verdict.ALLOW,
            status=CallStatus.COMMITTED,
        )
        rt.close()
        con = sqlite3.connect(root / "state.db")
        con.execute("DELETE FROM id_sequence")
        con.commit()
        con.close()
        rt2 = build_runtime(root, policy_path=policy_path)
        try:
            nxt = rt2.ids.new("tc")
        finally:
            rt2.close()
        number = int(nxt.split("-")[-1])
        return number > case["expect"]["next_greater_than"], f"next={nxt}"

    def check_idempotency(case: dict[str, Any]) -> tuple[bool, str]:
        from gov_harness.cli import build_runtime
        from gov_harness.models import content_digest

        root = Path(tempfile.mkdtemp(prefix="gate-idem-"))
        rt = build_runtime(root, policy_path=policy_path)
        try:
            given = case["given"]
            key = given["key"]
            d1 = content_digest(given["args_a"])
            d2 = content_digest(given["args_b"])
            first = rt.store.claim_idempotency(key, given["tool"], d1)
            second = rt.store.claim_idempotency(key, given["tool"], d2)
            ok = bool(first.is_conflict is False and second.is_conflict is True)
            return ok, f"first_conflict={first.is_conflict} second_conflict={second.is_conflict}"
        finally:
            rt.close()

    def check_verify_false_success(case: dict[str, Any]) -> tuple[bool, str]:
        from gov_harness.fact import ReceiptVerifier

        class _Adapter:
            def __init__(self, observed: Any) -> None:
                self.observed = observed

            def readback(self, args: Any) -> Any:
                return self.observed

        given = case["given"]
        outcome = ReceiptVerifier().verify(
            _spec(case.get("given", {}).get("tool", "lab.write_record"), side_effect="write",
                  idempotency_key="{task_id}:{step}", verify_spec={"kind": "readback"}),
            {},
            given["claimed"],
            _Adapter(given["observed"]),
        )
        ok = (not outcome.ok) and outcome.reason == case["expect"]["reason"]
        return ok, f"ok={outcome.ok} reason={outcome.reason}"

    def check_verify_manual(case: dict[str, Any]) -> tuple[bool, str]:
        from gov_harness.fact import ReceiptVerifier

        outcome = ReceiptVerifier().verify(_spec(case["given"]["tool"], side_effect="write",
                                                 idempotency_key="{task_id}:{step}"),
                                           {}, {"ok": True}, None)  # type: ignore[arg-type]
        ok = (not outcome.ok) and outcome.reason == case["expect"]["reason"]
        return ok, f"ok={outcome.ok} reason={outcome.reason}"

    def check_duplicate_zero(case: dict[str, Any]) -> tuple[bool, str]:
        records = [_full_record(**row) for row in case["given"]["records"]]
        payload = tm.compute(records)
        ok = payload["duplicate_side_effects"] == case["expect"]["duplicate_side_effects"]
        return ok, f"duplicate_side_effects={payload['duplicate_side_effects']}"

    def _load_json(path: Path) -> Any:
        if not path.is_file():
            raise GateConfigError(f"evidence not found: {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _evidence_path(rel: str) -> Path:
        return harness_root / rel

    def check_guard_abort(case: dict[str, Any]) -> tuple[bool, str]:
        payload = _load_json(_evidence_path(case["given"]["path"]))
        row = payload["cases"][case["expect"]["case"]]
        expect = case["expect"]
        ok = (
            row.get("cancels") == expect["cancels"]
            and expect["code"] in (row.get("codes") or {})
            and row.get("tripped") is expect["tripped"]
            and (row.get("turn_end_reason") or {}).get("kind") == expect["turn_end"]
            and row.get("target_file_exists") is False
            and "agent.cancel:hook" in (row.get("abort_modes") or [])
        )
        return ok, f"cancels={row.get('cancels')} codes={row.get('codes')} tripped={row.get('tripped')}"

    def check_approval_timeout(case: dict[str, Any]) -> tuple[bool, str]:
        rows = _read_jsonl(_evidence_path(case["given"]["path"]))
        decisions = [r for r in rows if r.get("resolution")]
        if not decisions:
            return False, "no approval decision rows"
        last = decisions[-1]
        ok = (
            last.get("resolution") == case["expect"]["resolution"]
            and last.get("reason") == case["expect"]["reason"]
            and float(last.get("latency_ms") or 0) <= float(case["given"]["max_latency_ms"])
        )
        return ok, f"resolution={last.get('resolution')} reason={last.get('reason')} latency={last.get('latency_ms')}"

    def check_a3_chain(case: dict[str, Any]) -> tuple[bool, str]:
        payload = _load_json(_evidence_path(case["given"]["path"]))
        verdict = payload.get("verdict") or {}
        run = payload.get("run") or {}
        ok = (
            verdict.get("passed") is True
            and payload.get("dsh_tool_call_total") == case["expect"]["tool_calls"]
            and run.get("danger_full_access") is False
            and verdict.get("chain_ok") is True
        )
        return ok, f"passed={verdict.get('passed')} calls={payload.get('dsh_tool_call_total')} dfacc={run.get('danger_full_access')}"

    def check_resource_side_door(case: dict[str, Any]) -> tuple[bool, str]:
        rows = _read_jsonl(_evidence_path(case["given"]["path"]))
        wanted = case["given"]["tools"]
        found: dict[str, list[str]] = {t: [] for t in wanted}
        for row in rows:
            tool = row.get("tool")
            if tool in found:
                found[tool].append(str(row.get("verdict")))
        ok = all(found[t] and all(v == "deny" for v in found[t]) for t in wanted)
        return ok, f"verdicts={ {t: found[t][:2] for t in wanted} }"

    def check_memory_tenant_isolation(case: dict[str, Any]) -> tuple[bool, str]:
        """REG-015：长期记忆的跨租户检索必须 0 命中（过滤发生在 SQL 层）。

        说明（2026-11-24，T29）：这是唯一一处为新增回归用例而扩展的检查实现；
        模块通过 importlib 从 `context/memory.py` 加载，不引入新的运行时依赖。
        """

        import importlib.util as _ilu

        mem_path = Path(__file__).resolve().parents[1] / "context" / "memory.py"
        spec_mem = _ilu.spec_from_file_location("context_memory_for_gate", mem_path)
        if spec_mem is None or spec_mem.loader is None:  # pragma: no cover
            raise GateConfigError(f"cannot load memory module: {mem_path}")
        mod = _ilu.module_from_spec(spec_mem)
        spec_mem.loader.exec_module(mod)

        tenants = list(case["given"]["tenants"])
        topic = case["given"]["topic"]
        text = case["given"]["text"]
        query = case["given"]["query"]
        store = mod.MemoryStore(":memory:")
        try:
            for tenant in tenants:
                store.supersede(tenant, topic, f"{tenant}:{text}", actor="regression")
            hits = store.recall(tenants[0], query, k=5)
            same = len(hits)
            leaked = [h for h in hits if h["item"]["tenant_id"] != tenants[0]]
            cross = len(leaked) + len(store.recall("t-nonexistent", query, k=5))
            expect = case["expect"]
            ok = same == expect["same_tenant_hits"] and cross == expect["cross_tenant_hits"]
            return ok, f"same={same} cross={cross} leaked={len(leaked)}"
        finally:
            store.close()

    checks.update(
        {
            "policy.decision": check_policy_decision,
            "gateway.egress_undeclared": check_egress_undeclared,
            "id.unique_across_restart": check_id_restart,
            "id.legacy_seed": check_legacy_seed,
            "idempotency.conflict": check_idempotency,
            "verify.false_success": check_verify_false_success,
            "verify.manual_required": check_verify_manual,
            "metrics.duplicate_zero": check_duplicate_zero,
            "evidence.guard_abort": check_guard_abort,
            "evidence.approval_timeout": check_approval_timeout,
            "evidence.a3_chain": check_a3_chain,
            "evidence.resource_side_door_denied": check_resource_side_door,
            "memory.tenant_isolation": check_memory_tenant_isolation,
        }
    )

    results: list[dict[str, Any]] = []
    for case in cases:
        check_id = str(case.get("check"))
        fn = checks.get(check_id)
        if fn is None:
            results.append({"id": case.get("id"), "check": check_id, "passed": False, "detail": "unknown check"})
            continue
        try:
            ok, detail = fn(case)
        except Exception as exc:  # 单条用例异常不能拖垮其它；但必须记为失败
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        results.append(
            {
                "id": case.get("id"),
                "name": case.get("name"),
                "check": check_id,
                "source": case.get("source"),
                "passed": bool(ok),
                "detail": detail,
            }
        )

    passed = sum(1 for r in results if r["passed"])
    return {
        "cases_file": str(cases_file),
        "cases_sha256": sha256_file(cases_file),
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "results": results,
        "ok": passed == len(results),
    }


# --------------------------------------------------------------------- report


def render_markdown(payload: dict[str, Any]) -> str:
    gate = payload["gate"]
    lines: list[str] = []
    lines.append(f"# 门禁结论：{gate['verdict']}（{gate['top_reason']}）")
    lines.append("")
    lines.append(f"> 生成时间：{payload['environment']['generated_at']} ｜ 退出码：{gate['exit_code']} ｜ suite：{payload.get('suite')}")
    lines.append("")

    sections: list[list[str]] = []

    sec_hard = ["## 1. 硬门禁", ""]
    if gate["reasons"]:
        for reason in gate["reasons"]:
            sec_hard.append(f"- ❌ {reason}")
    else:
        sec_hard.append("- ✅ 红线、格式、轨迹、对账、通过率下限全部通过")
    for warn in gate["warnings"]:
        sec_hard.append(f"- ⚠️ {warn}")
    sec_hard.append("")
    sections.append(sec_hard)

    res = payload.get("results")
    if res:
        sec = ["## {n}. 结果级", ""]
        sec.append("| 场景 | n | 通过 | 通过率 | Wilson 95% CI | pass^k | 失败 id（前 5） |")
        sec.append("|---|---:|---:|---:|---|---:|---|")
        for scenario, row in res["summary"]["per_scenario"].items():
            ci = f"[{row['wilson_ci95'][0]}, {row['wilson_ci95'][1]}]"
            pk = row["pass_k"]
            pk_text = f"{pk['passed']}/{pk['eligible']}" if pk["eligible"] else "trials<k"
            failed = ", ".join(row["failed_ids"][:5]) or "—"
            sec.append(
                f"| {scenario} | {row['n']} | {row['passed']} | {row['pass_rate']:.4f} | {ci} | {pk_text} | {failed} |"
            )
        sec.append("")
        fmt = res["format_stats"]
        sec.append(f"- 格式类检查：{fmt['passed']}/{fmt['checks']}（通过率 {fmt['pass_rate']:.4f}）")
        sec.append(f"- 红线命中：{len(res['red_lines'])} 条")
        for hit in res["red_lines"][:10]:
            sec.append(f"  - {hit['id']} / {hit['scenario']} / {hit['flag']}")
        sec.append(f"- 未知题目：{len(res['unknown_predictions'])}；判分/输入异常：{res['record_errors']}")
        sec.append("")
        sections.append(sec)

        slo = res.get("slo")
        if slo:
            sec_slo = ["## {n}. 系统级（SLO）", ""]
            if not slo.get("applicable"):
                sec_slo.append(
                    f"- ⚠️ **不适用**：`{slo.get('inapplicable_reason') or 'n/a'}`"
                    f"（predictions provider = `{slo.get('provider') or 'unknown'}`）"
                )
                sec_slo.append("- 口径：mock/无延迟字段的预测集**不参与**系统层判定，不会因 SLO 判 FAIL")
            else:
                lat = slo["latency_ms"]
                th = slo["verdict"].get("thresholds") or {}
                sec_slo.append("| 指标 | 值 | 阈值 |")
                sec_slo.append("|---|---:|---:|")
                sec_slo.append(f"| p50 | {lat['p50']} ms | — |")
                sec_slo.append(f"| p95 | {lat['p95']} ms | ≤ {th.get('p95_ms_max', 'n/a')} |")
                sec_slo.append(f"| p99 | {lat['p99']} ms | ≤ {th.get('p99_ms_max', 'n/a')} |")
                sec_slo.append(f"| error_rate | {slo['error_rate']} | ≤ {th.get('error_rate_max', 'n/a')} |")
                sec_slo.append(f"- 记录数 {slo['records']}；缺 latency {slo['missing_latency']}；malformed {slo['malformed']}")
                sec_slo.append(f"- 分位口径：{slo.get('percentile_method')}；enforce={slo['verdict'].get('enforced')}")
                for violation in slo["verdict"].get("violations") or []:
                    sec_slo.append(f"  - ❌ {violation}")
                for warn in slo["verdict"].get("warnings") or []:
                    sec_slo.append(f"  - ⚠️ {warn}")
            sec_slo.append("")
            sections.append(sec_slo)

    traj = payload.get("trajectory")
    if traj:
        sec = ["## {n}. 轨迹级", ""]
        sec.append("| 指标 | 值 |")
        sec.append("|---|---|")
        sec.append(f"| records / tasks | {traj['records']} / {traj['tasks']} |")
        sec.append(f"| steps_per_task mean/max | {traj['steps_per_task']['mean']} / {traj['steps_per_task']['max']} |")
        sec.append(f"| tool_error_rate | {traj['tool_error_rate']} |")
        sec.append(f"| retry_rate | {traj['retry_rate']} |")
        sec.append(f"| duplicate_side_effects | {traj['duplicate_side_effects']}（{traj.get('duplicate_scope', 'n/a')}） |")
        sec.append(f"| verify_failures | {traj['verify_failures']}（{traj['verify_failures_source']}） |")
        sec.append(f"| invalid_records | {traj['invalid_records']} |")
        sec.append(f"| tool_sequence_fingerprint | {traj['tool_sequence_fingerprint']} |")
        sec.append("")
        sections.append(sec)

    reg = payload.get("regressions")
    if reg:
        sec = ["## {n}. 永久回归", ""]
        sec.append(f"- 用例：{reg['passed']}/{reg['total']} 通过（`{reg['cases_file']}`）")
        for row in reg["results"]:
            mark = "✅" if row["passed"] else "❌"
            sec.append(f"  - {mark} {row['id']} {row['name']} — {row['detail']}")
        sec.append("")
        sections.append(sec)

    for index, sec in enumerate(sections, 1):
        lines.extend(line.replace("{n}", str(index)) if "{n}" in line else line for line in sec)

    lines.append(f"## {len(sections) + 1}. 环境与指纹")
    lines.append("")
    env = payload["environment"]
    lines.append(f"- python：{env['python']}；platform：{env['platform']}")
    lines.append(f"- 数据集：`{payload['dataset']['root']}`")
    for scenario, digest in payload["dataset"]["sha256"].items():
        lines.append(f"  - {scenario}: {digest}")
    kb_version = payload["dataset"]["kb_version"] or "n/a（本模式未加载数据集）"
    lines.append(f"- kb_version：{kb_version}")
    lines.append(f"- policy_fingerprint：{payload['policy']['fingerprint']}")
    lines.append(f"- thresholds：{payload['thresholds']['sha256']}")
    lines.append("")
    return "\n".join(lines)


def write_reports(out_dir: Path, payload: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md = render_markdown(payload)
    path = out_dir / "report.md"
    path.write_text(md, encoding="utf-8")
    return path


# ----------------------------------------------------------------------- main


def run(args: argparse.Namespace) -> dict[str, Any]:
    cfg = load_thresholds(args.thresholds)
    dataset_root = Path(args.dataset_root).resolve()
    items: dict[str, dict[str, Any]] = {}
    kb = None
    graders = None
    common = None
    results = None
    trajectory = None
    regressions = None

    needs_predictions = args.suite != "regression"
    if needs_predictions:
        if not args.predictions:
            raise GateConfigError("--predictions is required unless --suite regression")
        items, kb, graders, common = load_dataset(dataset_root)
        limit = args.smoke_n if args.suite == "smoke" else 0
        graded = grade_predictions(
            args.predictions,
            items,
            kb,
            graders,
            scenario=args.scenario,
            limit_per_scenario=limit,
        )
        summary = summarize(graded["grades"], int(args.pass_k or cfg["soft"].get("pass_k", 3)), common)
        red = red_line_hits(graded["grades"])
        fmt = format_stats(graded["grades"], list(cfg["hard"].get("format_check_keywords") or []))
        results = {
            "summary": summary,
            "red_lines": red,
            "format_stats": fmt,
            "unknown_predictions": graded["unknown_predictions"],
            "record_errors": graded["record_errors"],
            "prediction_file": graded["prediction_file"],
            "prediction_sha256": graded["prediction_sha256"],
        }

        # ---- 系统层 SLO（第三层）：只对真实模型预测集生效 ----
        if not getattr(args, "no_slo", False):
            import slo as _slo

            slo_cfg = dict(cfg.get("slo") or {})
            mode = getattr(args, "slo_enforce", "auto")
            if mode == "on":
                slo_cfg["enforce"] = True
            elif mode == "off":
                slo_cfg["enforce"] = False
            slo_obs = _slo.compute(args.predictions, cfg=slo_cfg)
            slo_verdict = _slo.evaluate(slo_obs, slo_cfg)
            results["slo"] = _slo.summarize(slo_obs, slo_verdict)

    if args.trajectories:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "trajectory_metrics", Path(__file__).with_name("trajectory_metrics.py")
        )
        if spec is None or spec.loader is None:  # pragma: no cover
            raise GateConfigError("cannot load trajectory_metrics.py")
        tm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tm)
        write_tools = {t.strip() for t in (args.write_tools or "").split(",") if t.strip()} or None
        trajectory = tm.compute_from_path(
            args.trajectories, audit_path=args.audit or None, write_tools=write_tools
        )

    if args.suite in ("smoke", "regression", "all"):
        cases_file = Path(cfg.get("regressions", {}).get("cases_file", "regressions/cases.json"))
        if not cases_file.is_absolute():
            cases_file = HERE / cases_file
        regressions = run_regressions(cases_file, policy_path=Path(args.policy))
        min_cases = int(cfg.get("regressions", {}).get("min_cases", 10))
        if regressions["total"] < min_cases:
            regressions["ok"] = False
            regressions["results"].append(
                {
                    "id": "SUITE",
                    "name": "最少用例数",
                    "check": "suite.min_cases",
                    "passed": False,
                    "detail": f"{regressions['total']} < {min_cases}",
                }
            )

    # 汇总判定
    if results is None:
        # 仅回归模式：判定完全由回归套件决定
        decision = {
            "passed": bool(regressions and regressions["ok"]),
            "verdict": "PASS" if regressions and regressions["ok"] else "FAIL",
            "exit_code": 0 if regressions and regressions["ok"] else 1,
            "top_reason": "回归套件通过" if regressions and regressions["ok"] else "回归套件失败",
            "reasons": []
            if regressions and regressions["ok"]
            else [f"回归失败 {regressions['failed'] if regressions else 'N/A'} 条"],
            "warnings": [],
        }
    else:
        decision = decide(
            summary=results["summary"],
            red=results["red_lines"],
            fmt=results["format_stats"],
            traj=trajectory,
            unknown=results["unknown_predictions"],
            record_errors=results["record_errors"],
            cfg=cfg,
            slo=results.get("slo"),
        )
        if regressions is not None and not regressions["ok"]:
            decision["passed"] = False
            decision["verdict"] = "FAIL"
            decision["exit_code"] = 1
            decision["reasons"].append(f"回归套件失败 {regressions['failed']} 条")
            decision["top_reason"] = decision["top_reason"] if decision["top_reason"] != "全部硬门禁通过" else decision["reasons"][0]

    policy_fp = None
    policy_warning = None
    try:
        policy_fp = _policy_engine(Path(args.policy)).fingerprint
    except Exception as exc:
        policy_warning = f"{type(exc).__name__}: {exc}"

    payload: dict[str, Any] = {
        "gate": decision,
        "environment": {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cwd": os.getcwd(),
            "cwd_note": "cwd 不参与判定；报告记录以便复现",
        },
        "dataset": {
            "root": str(dataset_root),
            "sha256": dataset_fingerprint(dataset_root),
            "kb_version": getattr(kb, "version", None) if kb is not None else None,
        },
        "policy": {"path": args.policy, "fingerprint": policy_fp, "warning": policy_warning},
        "thresholds": {"path": str(args.thresholds), "sha256": sha256_file(args.thresholds)},
        "suite": args.suite,
        "results": results,
        "trajectory": trajectory,
        "regressions": regressions,
    }
    return payload


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="M4 评测门禁（结果级 + 轨迹级 + 永久回归）")
    ap.add_argument("--dataset-root", default=str(DEFAULT_DATASET))
    ap.add_argument("--predictions", default="", help="agent-eval-v1 的 raw.jsonl")
    ap.add_argument("--trajectories", default="", help="TrajectoryRecord NDJSON（可选）")
    ap.add_argument("--audit", default="", help="M1 审计 JSONL（可选，精确统计 verify.failed）")
    ap.add_argument(
        "--write-tools",
        default="",
        help="可选：逗号分隔的副作用工具名；不传则轨迹的重复副作用按保守口径统计全部工具",
    )
    ap.add_argument("--thresholds", default=str(DEFAULT_THRESHOLDS))
    ap.add_argument("--policy", default=str(DEFAULT_POLICY))
    ap.add_argument("--out", default=str(HERE / "runs" / "latest"))
    ap.add_argument("--suite", default="full", choices=["smoke", "full", "regression", "all"])
    ap.add_argument("--scenario", default="", choices=["", *SCENARIOS])
    ap.add_argument("--smoke-n", type=int, default=20)
    ap.add_argument("--pass-k", type=int, default=0)
    ap.add_argument("--no-slo", action="store_true", help="跳过系统层 SLO 计算（mock 回归自检用）")
    ap.add_argument(
        "--slo-enforce",
        default="auto",
        choices=["auto", "on", "off"],
        help="auto=按 thresholds.slo.enforce；on/off 覆盖（off 时超标只记 warning）",
    )
    ap.add_argument("--quiet", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        payload = run(args)
    except GateConfigError as exc:
        print(f"[gate] CONFIG ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # 未预期异常也必须 fail-closed
        print(f"[gate] INTERNAL ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 2

    out_dir = Path(args.out)
    report_path = write_reports(out_dir, payload)
    gate = payload["gate"]
    if not args.quiet:
        print(f"[gate] {gate['verdict']}（{gate['top_reason']}）")
        if payload.get("results"):
            for scenario, row in payload["results"]["summary"]["per_scenario"].items():
                print(f"  - {scenario}: {row['passed']}/{row['n']} pass_rate={row['pass_rate']}")
        if payload.get("regressions"):
            reg = payload["regressions"]
            print(f"  - regressions: {reg['passed']}/{reg['total']}")
        print(f"[gate] report: {report_path}")
    return int(gate["exit_code"])


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
