"""升级门禁：pytest 全量 + 回归集 + parity，输出 PASS/FAIL 与耗时。

门禁四步（任一 FAIL → 整体 FAIL，exit 1）
----------------------------------------
1. **pytest 全量**：`PYTHONPATH=src python -m pytest -q`，要求 0 failed / 0 error；
2. **永久回归（eval/regressions/cases.json，15 条）**：复用 `eval/gate.py` 的
   `run_regressions`（只读，不写报告）；
3. **S3 回归集（s3-eval/s3-regression-set.jsonl，27 条）**：只读**结构与引用一致性**
   校验——字段齐全、failure_type 合法、`(id, failure_type)` 不重复、`id` 能在
   `s3-eval-set-v2.jsonl` 找到、`assert_metric` 可解析且只含白名单节点。
   **不跑 LLM 评分**（本机无模型凭据，且这 27 条是“已知失败样本”，跑旧基线分只会
   反映历史状态）；``assert_metric`` 的真正求值属于后续模型侧复跑，本门禁不假装做过。
4. **parity（策略编译期一致性）**：本机无 `opa` 二进制，因此校验
   `policy.yaml + tools.yaml` 重新编译的字节与 `policy.rules.json` 完全一致、
   `policy_fingerprint` 与 `YamlPolicyEngine` 一致、每个工具都有 `network` 声明。
   若检测到 `opa` 才把 `opa_available` 记为 True（仍然不自动起 OPA 服务）。

用法
----
    python tools/regression_gate.py                     # 四步全跑（约 2–3 分钟）
    python tools/regression_gate.py --skip-pytest       # 快速门禁（结构与 parity）
    python tools/regression_gate.py --json --out _wp11_gw/raw/gate.json
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PROJECT = ROOT.parent
DEFAULT_S3_DIR = PROJECT / "s3-eval"
DEFAULT_S3_CASES = DEFAULT_S3_DIR / "s3-regression-set.jsonl"
DEFAULT_S3_DATASET = DEFAULT_S3_DIR / "s3-eval-set-v2.jsonl"
PERMANENT_CASES = ROOT / "eval" / "regressions" / "cases.json"

REQUIRED_S3_FIELDS = (
    "id",
    "source_run",
    "failure_type",
    "trajectory_ref",
    "expected_behavior",
    "assert_metric",
    "note",
)
ALLOWED_FAILURE_TYPES = {"loop", "generic", "hallucination", "parse", "overselect"}
EXPECTED_S3_ROWS = 27

#: `assert_metric` 只允许这些 AST 节点（防注入；只做可解析性校验，不 exec）
_ALLOWED_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.Compare,
    ast.UnaryOp,
    ast.BinOp,
    ast.Call,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.And,
    ast.Or,
    ast.Not,
    ast.USub,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.Is,
    ast.IsNot,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
    ast.List,
    ast.Tuple,
)
_ALLOWED_CALLS = {"len", "all", "any", "min", "max", "abs", "round"}


# --------------------------------------------------------------------------
# 通用
# --------------------------------------------------------------------------
def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _load_module(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load module: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            rows.append(json.loads(raw))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno}: invalid JSON: {exc}") from exc
    return rows


def _normalize_metric(expr: str) -> str:
    """把 JSON 风格 true/false/null 归一为 Python 字面量（仅词边界）。"""
    out = re.sub(r"\btrue\b", "True", str(expr))
    out = re.sub(r"\bfalse\b", "False", out)
    out = re.sub(r"\bnull\b", "None", out)
    return out


def validate_metric(expr: str) -> tuple[bool, str]:
    """校验 `assert_metric` 可解析、节点/函数调用在白名单内。"""
    if not str(expr or "").strip():
        return False, "empty"
    try:
        tree = ast.parse(_normalize_metric(expr), mode="eval")
    except SyntaxError as exc:
        return False, f"syntax_error: {exc.msg}"
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            return False, f"forbidden node: {type(node).__name__}"
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_CALLS:
                return False, "forbidden call"
    return True, "ok"


# --------------------------------------------------------------------------
# 1) pytest
# --------------------------------------------------------------------------
_PYTEST_RE = re.compile(r"(\d+) (passed|failed|error|errors|skipped)")


def run_pytest(root: Path = ROOT, *, timeout_s: float = 1800.0) -> dict[str, Any]:
    began = time.perf_counter()
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(root / "src") + (os.pathsep + existing if existing else "")
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--no-header"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        timed_out = False
        stdout, stderr, code = completed.stdout, completed.stderr, completed.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr or "") if isinstance(exc.stderr, str) else ""
        code = -1
    duration = round(time.perf_counter() - began, 2)

    counts = {"passed": 0, "failed": 0, "error": 0, "skipped": 0}
    for num, kind in _PYTEST_RE.findall(stdout.replace("=", " ")):
        key = "error" if kind.startswith("error") else kind
        counts[key] = counts.get(key, 0) + int(num)
    tail = "\n".join((stdout or "").strip().splitlines()[-3:])
    ok = (not timed_out) and code == 0 and counts["failed"] == 0 and counts["error"] == 0 and counts["passed"] > 0
    return {
        "name": "pytest",
        "ok": ok,
        "duration_s": duration,
        "exit_code": code,
        "timed_out": timed_out,
        "counts": counts,
        "tail": tail,
        "stderr_tail": "\n".join((stderr or "").strip().splitlines()[-3:]),
    }


# --------------------------------------------------------------------------
# 2) 永久回归（eval 的 15 条）
# --------------------------------------------------------------------------
def check_permanent_regressions(root: Path = ROOT) -> dict[str, Any]:
    began = time.perf_counter()
    cases_path = root / "eval" / "regressions" / "cases.json"
    try:
        gate = _load_module(root / "eval" / "gate.py", "eval_gate_for_regression")
        result = gate.run_regressions(cases_path, policy_path=root / "policy" / "policy.yaml")
        failed = [r for r in result.get("results", []) if not r.get("passed")]
        ok = bool(result.get("ok")) and not failed
        detail = f"{result.get('passed', 0)}/{result.get('total', 0)} passed"
        if failed:
            detail += "; failures=" + ",".join(str(r.get("id")) for r in failed[:5])
    except Exception as exc:  # noqa: BLE001 - 门禁失败要给出原因而不是崩栈
        ok, detail, result = False, f"{type(exc).__name__}: {exc}", {}
    return {
        "name": "permanent_regressions",
        "ok": ok,
        "duration_s": round(time.perf_counter() - began, 2),
        "total": int(result.get("total", 0) or 0),
        "passed": int(result.get("passed", 0) or 0),
        "detail": detail,
        "source": str(cases_path.relative_to(root)) if cases_path.is_relative_to(root) else str(cases_path),
    }


# --------------------------------------------------------------------------
# 3) S3 回归集（27 条只读结构/引用一致性）
# --------------------------------------------------------------------------
def check_s3_regression_set(
    cases_path: str | Path = DEFAULT_S3_CASES,
    *,
    dataset_path: str | Path | None = DEFAULT_S3_DATASET,
    expected_rows: int = EXPECTED_S3_ROWS,
) -> dict[str, Any]:
    began = time.perf_counter()
    cases_path = Path(cases_path)
    errors: list[str] = []
    warnings: list[str] = []
    non_python: list[str] = []
    rows: list[dict[str, Any]] = []
    parseable = 0

    if not cases_path.is_file():
        errors.append(f"regression set not found: {cases_path}")
    else:
        try:
            rows = _read_jsonl(cases_path)
        except ValueError as exc:
            errors.append(str(exc))
    if rows and len(rows) != expected_rows:
        errors.append(f"expected {expected_rows} rows, got {len(rows)}")

    seen_combos: dict[tuple[str, str], int] = {}
    for idx, row in enumerate(rows, start=1):
        missing = [f for f in REQUIRED_S3_FIELDS if not str(row.get(f) or "").strip()]
        if missing:
            errors.append(f"row {idx}: missing fields {missing}")
            continue
        combo = (str(row["id"]), str(row["failure_type"]))
        if combo in seen_combos:
            errors.append(f"row {idx}: duplicate (id, failure_type) {combo}")
        seen_combos[combo] = idx
        if row["failure_type"] not in ALLOWED_FAILURE_TYPES:
            errors.append(f"row {idx}: unknown failure_type {row['failure_type']!r}")
        ok_metric, reason = validate_metric(str(row["assert_metric"]))
        if ok_metric:
            parseable += 1
        else:
            # 该集合是人工维护的只读历史资产：允许少量自然语言口径的断言表达式，
            # 但不能静默跳过——登记为 warning；解析率低于 90% 才判 FAIL。
            non_python.append(f"{row['id']}: {reason}")
            warnings.append(f"row {idx} ({row['id']}): assert_metric not Python-parseable: {reason}")

    if rows and parseable / len(rows) < 0.9:
        errors.append(
            f"assert_metric parse ratio {parseable}/{len(rows)} < 90% (多数断言不可求值)"
        )

    dataset_ids: set[str] = set()
    dataset_path = Path(dataset_path) if dataset_path else None
    if dataset_path is not None and dataset_path.is_file():
        try:
            dataset_ids = {str(r.get("id")) for r in _read_jsonl(dataset_path)}
        except ValueError as exc:  # pragma: no cover
            warnings.append(f"dataset unreadable: {exc}")
        missing_ids = sorted({str(r.get("id")) for r in rows} - dataset_ids)
        if missing_ids:
            errors.append(f"ids not present in dataset: {missing_ids[:5]}")
    else:
        warnings.append(f"dataset not found, skipped id cross-check: {dataset_path}")

    missing_trajectories = [
        str(r.get("trajectory_ref"))
        for r in rows
        if r.get("trajectory_ref") and not (cases_path.parent / str(r["trajectory_ref"])).is_file()
    ]
    if missing_trajectories:
        warnings.append(
            f"{len(missing_trajectories)}/{len(rows)} trajectory_ref not found locally (read-only historical refs)"
        )

    unique_ids = sorted({str(r.get("id")) for r in rows})
    ok = not errors
    return {
        "name": "s3_regression_set",
        "ok": ok,
        "duration_s": round(time.perf_counter() - began, 2),
        "mode": "structure_and_reference_only",
        "note": "27 条为只读回归集；本门禁只校验结构与引用，不跑 LLM 评分，不修改集合",
        "cases_path": str(cases_path),
        "rows": len(rows),
        "unique_ids": len(unique_ids),
        "failure_types": sorted({str(r.get("failure_type")) for r in rows}),
        "assert_metrics_parseable": parseable,
        "non_python_assert_metrics": non_python,
        "errors": errors,
        "warnings": warnings,
    }


# --------------------------------------------------------------------------
# 4) parity（无 opa → 编译期一致性）
# --------------------------------------------------------------------------
def check_parity(root: Path = ROOT) -> dict[str, Any]:
    began = time.perf_counter()
    problems: list[str] = []
    policy_path = root / "policy" / "policy.yaml"
    tools_path = root / "policy" / "tools.yaml"
    committed_path = root / "policy" / "policy.rules.json"
    fingerprint = None
    compiled_bytes = None
    committed_bytes = committed_path.read_bytes() if committed_path.is_file() else None

    try:
        compile_json = _load_module(root / "policy" / "compile_json.py", "policy_compile_for_gate")
        with tempfile.TemporaryDirectory(prefix="p1-parity-") as tmp:
            out = Path(tmp) / "policy.rules.json"
            doc = compile_json.compile_files(policy_path, tools_path, out)
            compiled_bytes = out.read_bytes()
            fingerprint = doc.get("policy_fingerprint")
            tools = doc.get("tools") or {}
            no_network = sorted(name for name, meta in tools.items() if "network" not in meta)
            if no_network:
                problems.append(f"tools without network declaration: {no_network}")
            if not fingerprint:
                problems.append("compiled doc missing policy_fingerprint")
    except Exception as exc:  # noqa: BLE001
        problems.append(f"compile failed: {type(exc).__name__}: {exc}")

    if committed_bytes is None:
        problems.append("committed policy.rules.json missing")
    elif compiled_bytes is not None and committed_bytes != compiled_bytes:
        problems.append("committed policy.rules.json != recompiled bytes (stale artifact)")

    engine_fingerprint = None
    try:
        sys.path.insert(0, str(root / "src"))
        from gov_harness.policy import YamlPolicyEngine  # noqa: PLC0415

        engine_fingerprint = YamlPolicyEngine.from_path(policy_path).fingerprint
        if fingerprint and engine_fingerprint != fingerprint:
            problems.append(
                f"fingerprint mismatch: compiled={fingerprint} engine={engine_fingerprint}"
            )
    except Exception as exc:  # noqa: BLE001
        problems.append(f"engine fingerprint check failed: {type(exc).__name__}: {exc}")
    finally:
        try:
            sys.path.remove(str(root / "src"))
        except ValueError:
            pass

    opa = shutil.which("opa")
    return {
        "name": "parity",
        "ok": not problems,
        "duration_s": round(time.perf_counter() - began, 2),
        "mode": "compile_time_consistency" if not opa else "compile_time_consistency+opa_binary_present",
        "opa_available": bool(opa),
        "opa_path": opa,
        "committed_matches_recompiled": bool(
            committed_bytes is not None and compiled_bytes is not None and committed_bytes == compiled_bytes
        ),
        "policy_fingerprint": fingerprint,
        "engine_fingerprint": engine_fingerprint,
        "problems": problems,
    }


# --------------------------------------------------------------------------
# 汇总
# --------------------------------------------------------------------------
def run_gate(
    root: str | Path = ROOT,
    *,
    include_pytest: bool = True,
    include_permanent: bool = True,
    include_s3: bool = True,
    include_parity: bool = True,
    s3_cases: str | Path = DEFAULT_S3_CASES,
    s3_dataset: str | Path | None = DEFAULT_S3_DATASET,
    pytest_timeout_s: float = 1800.0,
) -> dict[str, Any]:
    root_path = Path(root)
    began = time.perf_counter()
    steps: list[dict[str, Any]] = []
    if include_parity:
        steps.append(check_parity(root_path))
    if include_permanent:
        steps.append(check_permanent_regressions(root_path))
    if include_s3:
        steps.append(check_s3_regression_set(s3_cases, dataset_path=s3_dataset))
    if include_pytest:
        steps.append(run_pytest(root_path, timeout_s=pytest_timeout_s))
    ok = all(step["ok"] for step in steps) and bool(steps)
    return {
        "gate": "p1-upgrade-gate",
        "ok": ok,
        "status": "PASS" if ok else "FAIL",
        "started_at": _now(),
        "duration_s": round(time.perf_counter() - began, 2),
        "root": str(root_path),
        "steps": steps,
    }


def _print_gate(summary: dict[str, Any]) -> None:
    for idx, step in enumerate(summary["steps"], start=1):
        status = "PASS" if step["ok"] else "FAIL"
        extra = ""
        if step["name"] == "pytest":
            c = step["counts"]
            extra = f"passed={c['passed']} failed={c['failed']} skipped={c['skipped']}"
        elif step["name"] == "permanent_regressions":
            extra = step["detail"]
        elif step["name"] == "s3_regression_set":
            extra = f"{step['rows']} rows / {step['unique_ids']} ids / metric_parseable={step['assert_metrics_parseable']}"
            if step.get("errors"):
                extra += " errors=" + "; ".join(step["errors"][:3])
        elif step["name"] == "parity":
            extra = (
                f"mode={step['mode']} committed_matches={step['committed_matches_recompiled']} "
                f"fp={str(step['policy_fingerprint'])[:19]}"
            )
            if step.get("problems"):
                extra += " problems=" + "; ".join(step["problems"][:3])
        print(f"[gate] {idx}/{len(summary['steps'])} {step['name']:24s} {status} {step['duration_s']:7.2f}s  {extra}")
    print(f"[gate] {summary['status']} total={summary['duration_s']:.2f}s")


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="regression_gate", description="P1-01 升级门禁")
    parser.add_argument("--skip-pytest", action="store_true", help="跳过全量 pytest")
    parser.add_argument("--skip-permanent", action="store_true", help="跳过 eval 永久回归 15 条")
    parser.add_argument("--skip-s3", action="store_true", help="跳过 S3 回归集 27 条结构校验")
    parser.add_argument("--skip-parity", action="store_true", help="跳过 parity")
    parser.add_argument("--s3-cases", default=str(DEFAULT_S3_CASES))
    parser.add_argument("--s3-dataset", default=str(DEFAULT_S3_DATASET))
    parser.add_argument("--pytest-timeout-s", type=float, default=1800.0)
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--out", default="", help="把 JSON 摘要写到该文件")
    args = parser.parse_args(list(argv) if argv is not None else None)

    summary = run_gate(
        ROOT,
        include_pytest=not args.skip_pytest,
        include_permanent=not args.skip_permanent,
        include_s3=not args.skip_s3,
        include_parity=not args.skip_parity,
        s3_cases=args.s3_cases,
        s3_dataset=args.s3_dataset,
        pytest_timeout_s=args.pytest_timeout_s,
    )
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_gate(summary)
        if args.out:
            print(f"[gate] summary -> {args.out}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
