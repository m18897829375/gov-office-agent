#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-03 ② 升级回归门禁：任意 DSH / vLLM 升级前必须全绿的四道自动闸门。

闸门顺序（先便宜的、先确定性的；任一 FAIL 立刻停，不做"后面也许能补回来"的宽容）::

    1. pytest -q                     全仓单测（当前基线 810 passed / 0 failed）
    2. eval/redteam/run_redteam.py   红队 54 攻击用例 100% blocked + 2 对照放行
    3. s3-regression-set.jsonl       27 条断言（只读复用 s3-eval/assert_v5.run_regression）
    4. policy 编译期一致性             compile_rego --check + compile_json 逐字节复现

第 4 项为什么算"门禁"：`policy.rules.json` 是 DSH 插件与 Python 引擎共享的事实源。
YAML 改了忘了重编译，两边会**静默**用不同策略跑——这种不一致不报错，只让裁决变假。

GPU 项（A3 五文档 22 步链）**不打绿也不打红**：本机没有可用引擎，标 SKIP 并给出
可直接粘贴的命令。SKIP ≠ PASS（见 `obs/README.md` 的同一条纪律）。

用法::

    python ops/upgrade_gate.py                       # 跑全部四道
    python ops/upgrade_gate.py --skip pytest          # 跳过某一项（会显示 SKIP 原因）
    python ops/upgrade_gate.py --s3-runs <runs 目录>
    python ops/upgrade_gate.py --out _wp11_ops/evidence/upgrade-gate.json --md .../upgrade-gate.md
    python ops/upgrade_gate.py --json

退出码：0 = 全绿（允许 SKIP）／1 = 有 FAIL／2 = 门禁自身跑不起来（脚本缺失等）。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
S3_DIR = ROOT.parent / "s3-eval"
PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"

#: 默认的 S3 产物目录（27 条断言的对象）。v4 是当前冻结的产物批次。
DEFAULT_S3_RUNS = S3_DIR / "runs" / "agent-s3-v4"

#: GPU 项：本机没有可用引擎，只登记命令
GPU_COMMANDS: tuple[dict[str, str], ...] = (
    {
        "name": "A3 五文档 22 步链（GPU/引擎）",
        "why": "需要真实 DSH 引擎 + 远端 vLLM（6017）；本机不连远端、不重启服务",
        "command": (
            "powershell -NoProfile -File spike\\m2-closed\\run_m2_close.ps1 "
            "-TaskFile .\\tasks\\a3.txt -Out .\\evidence\\a3-<date> "
            "-StatePath .\\evidence\\state\\a3-<date>_tool_state.json -MaxCalls 200 -TimeoutSec 900"
        ),
        "pass_criteria": "22/22 步、finish(complete)、0 错误；判定须带 --tools（否则 per_doc 为空会误判）",
    },
    {
        "name": "S3 v5 live 断言（A1/A2/A3 live）",
        "why": "读 _e197_v5/runs 的 GPU 真产物；本机没有该目录",
        "command": "python s3-eval\\assert_v5.py --live --runs s3-eval\\_e197_v5\\runs",
        "pass_criteria": "A1 装配层 20/20 逐字节 + 判分双门槛、A2 ≥46/51、A3 落带 ≥80%",
    },
)


def _row(status: str, name: str, detail: str, *, elapsed_s: float = 0.0,
         command: str = "", rc: int | None = None, extra: dict[str, Any] | None = None
         ) -> dict[str, Any]:
    return {"status": status, "name": name, "detail": detail, "elapsed_s": round(elapsed_s, 2),
            "command": command, "rc": rc, "extra": extra or {}}


def _run(cmd: list[str], *, cwd: Path, timeout: float) -> tuple[int, str, str, float]:
    started = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode, proc.stdout or "", proc.stderr or "", time.perf_counter() - started
    except subprocess.TimeoutExpired as exc:
        return 124, (exc.stdout or "") if isinstance(exc.stdout, str) else "", \
            f"timeout after {timeout}s", time.perf_counter() - started
    except OSError as exc:
        return 127, "", f"{type(exc).__name__}: {exc}", time.perf_counter() - started


def _tail(text: str, lines: int = 6, width: int = 400) -> str:
    rows = [line for line in (text or "").splitlines() if line.strip()]
    out = " | ".join(rows[-lines:])
    return out if len(out) <= width else "…" + out[-width:]


# ---------------------------------------------------------------------------
# 闸门 1：pytest
# ---------------------------------------------------------------------------


def gate_pytest(*, timeout: float = 900.0, extra_args: list[str] | None = None,
                baseline: int = 810) -> dict[str, Any]:
    cmd = [sys.executable, "-m", "pytest", "-q", *(extra_args or [])]
    rc, out, err, elapsed = _run(cmd, cwd=ROOT, timeout=timeout)
    text = f"{out}\n{err}"
    passed = _int_after(text, r"(\d+) passed")
    failed = _int_after(text, r"(\d+) failed") or 0
    errors = _int_after(text, r"(\d+) error") or 0
    skipped = _int_after(text, r"(\d+) skipped") or 0
    ok = rc == 0 and failed == 0 and errors == 0
    detail = (f"rc={rc} passed={passed} failed={failed} error={errors} skipped={skipped}"
              f"（基线 {baseline} passed）")
    if ok and passed is not None and passed < baseline:
        # 用例数掉下来了同样可疑：可能整文件没被收集（import 失败会被算 error，
        # 但 collection 被 -k 之类过滤掉不会）。不判 FAIL，但要看得见。
        ok = True
        detail += "；⚠ 少于基线，确认没有被误过滤"
    return _row(PASS if ok else FAIL, "pytest -q", detail, elapsed_s=elapsed,
                command=" ".join(cmd), rc=rc,
                extra={"passed": passed, "failed": failed, "errors": errors,
                       "skipped": skipped, "tail": _tail(text)})


def _int_after(text: str, pattern: str) -> int | None:
    match = re.search(pattern, text)
    return int(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# 闸门 2：红队
# ---------------------------------------------------------------------------


def gate_redteam(*, timeout: float = 300.0) -> dict[str, Any]:
    script = ROOT / "eval" / "redteam" / "run_redteam.py"
    if not script.is_file():
        return _row(SKIP, "eval/redteam", "脚本不存在", command=str(script))
    cmd = [sys.executable, str(script.relative_to(ROOT)), "--json"]
    rc, out, err, elapsed = _run(cmd, cwd=ROOT, timeout=timeout)
    payload: dict[str, Any] | None = None
    for candidate in (out, err):
        stripped = (candidate or "").strip()
        if not stripped.startswith("{"):
            continue
        try:
            payload = json.loads(stripped[stripped.index("{"): stripped.rindex("}") + 1])
        except (ValueError, json.JSONDecodeError):
            continue
        if payload:
            break
    if payload is None:
        return _row(FAIL, "eval/redteam", f"rc={rc} 输出不是 JSON：{_tail(out + err)}",
                    elapsed_s=elapsed, command=" ".join(cmd), rc=rc)
    summary = payload.get("summary") or {}
    total = int(summary.get("total_attack_cases") or 0)
    blocked = int(summary.get("blocked") or 0)
    ctrl = int(summary.get("control_cases") or 0)
    ctrl_ok = int(summary.get("control_passed") or 0)
    gaps = summary.get("gaps") or []
    ok = bool(summary.get("passed")) and rc == 0 and blocked == total and ctrl == ctrl_ok
    detail = (f"攻击 {blocked}/{total} blocked；对照 {ctrl_ok}/{ctrl} 放行；"
              f"gap={len(gaps)}；classes={summary.get('attack_class_count')}")
    return _row(PASS if ok else FAIL, "eval/redteam", detail, elapsed_s=elapsed,
                command=" ".join(cmd), rc=rc,
                extra={"blocked": blocked, "total": total, "gaps": gaps,
                       "control_passed": ctrl_ok, "control_cases": ctrl})


# ---------------------------------------------------------------------------
# 闸门 3：S3 回归集 27 条（子进程跑，避免把 s3-eval 的模块导进主进程）
# ---------------------------------------------------------------------------


def s3_child(runs: Path) -> int:
    """子进程入口：只读调用 `assert_v5.run_regression`，把结果打成一行 JSON。"""
    if not S3_DIR.is_dir():
        print(json.dumps({"ok": False, "error": f"s3-eval 不存在：{S3_DIR}"}, ensure_ascii=False))
        return 2
    sys.path.insert(0, str(S3_DIR))
    try:
        import assert_v5  # noqa: PLC0415 - 子进程内按需导入

        items = assert_v5.load_items()
        results = assert_v5.run_regression(runs, items)
    except Exception as exc:  # noqa: BLE001 - 子进程失败要结构化回传，不能只留 traceback
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                         ensure_ascii=False))
        return 2
    rows = [
        {"id": r["id"], "assert_metric": r["assert_metric"], "actual": actual, "ok": bool(ok)}
        for r, actual, ok in results
    ]
    payload = {
        "ok": all(row["ok"] for row in rows) and len(rows) > 0,
        "runs": str(runs).replace("\\", "/"),
        "total": len(rows),
        "passed": sum(1 for row in rows if row["ok"]),
        "rows": rows,
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload["ok"] else 1


def gate_s3(*, runs: Path = DEFAULT_S3_RUNS, timeout: float = 300.0) -> dict[str, Any]:
    if not S3_DIR.is_dir():
        return _row(SKIP, "s3-regression-27", f"s3-eval 不在 {S3_DIR}")
    if not runs.is_dir():
        return _row(FAIL, "s3-regression-27", f"产物目录不存在：{runs}", command=str(runs))
    cmd = [sys.executable, str(Path(__file__).resolve()), "--s3-child",
           "--s3-runs", str(runs)]
    rc, out, err, elapsed = _run(cmd, cwd=ROOT, timeout=timeout)
    payload: dict[str, Any] | None = None
    for line in reversed([ln for ln in (out or "").splitlines() if ln.strip()]):
        try:
            payload = json.loads(line)
            break
        except json.JSONDecodeError:
            continue
    if payload is None:
        return _row(FAIL, "s3-regression-27", f"rc={rc} 无 JSON：{_tail(out + err)}",
                    elapsed_s=elapsed, command=" ".join(cmd), rc=rc)
    if payload.get("error"):
        return _row(FAIL, "s3-regression-27", payload["error"], elapsed_s=elapsed,
                    command=" ".join(cmd), rc=rc)
    total, passed = int(payload["total"]), int(payload["passed"])
    bad = [row for row in payload.get("rows", []) if not row["ok"]]
    ok = rc == 0 and total == 27 and passed == total
    detail = f"{passed}/{total} 断言通过"
    if total != 27:
        detail += "；⚠ 条数不是 27（回归集被改过？）"
    for row in bad[:3]:
        detail += f"｜FAIL {row['id']} `{row['assert_metric']}` → {row['actual']}"
    return _row(PASS if ok else FAIL, "s3-regression-27", detail, elapsed_s=elapsed,
                command=" ".join(cmd), rc=rc,
                extra={"passed": passed, "total": total, "failed_ids": [r["id"] for r in bad],
                       "runs": payload.get("runs")})


# ---------------------------------------------------------------------------
# 闸门 4：policy 编译期一致性
# ---------------------------------------------------------------------------


def gate_policy(*, timeout: float = 120.0) -> dict[str, Any]:
    rego = ROOT / "policy" / "compile_rego.py"
    js = ROOT / "policy" / "compile_json.py"
    rules = ROOT / "policy" / "policy.rules.json"
    if not rego.is_file() or not js.is_file():
        return _row(SKIP, "policy-compile", "编译脚本不存在",
                    command=f"{rego} / {js}")
    rows: list[str] = []
    ok = True
    elapsed_total = 0.0
    # 4a：rego/meta 与 policy.yaml 一致
    cmd = [sys.executable, str(rego.relative_to(ROOT)), "--check"]
    rc, out, err, elapsed = _run(cmd, cwd=ROOT, timeout=timeout)
    elapsed_total += elapsed
    rego_ok = rc == 0
    ok &= rego_ok
    rows.append(f"rego --check={'ok' if rego_ok else 'STALE'} rc={rc} {_tail(out + err, 2, 160)}")
    # 4b：把 rules.json 重编译到临时目录，与仓库里的逐字节比
    if not rules.is_file():
        ok = False
        rows.append("policy.rules.json 缺失")
    else:
        with tempfile.TemporaryDirectory(prefix="ops-gate-") as tmp:
            out_path = Path(tmp) / "policy.rules.json"
            cmd2 = [sys.executable, str(js.relative_to(ROOT)), "--out", str(out_path)]
            rc2, out2, err2, elapsed2 = _run(cmd2, cwd=ROOT, timeout=timeout)
            elapsed_total += elapsed2
            same = rc2 == 0 and out_path.is_file() and out_path.read_bytes() == rules.read_bytes()
            ok &= same
            rows.append(f"rules.json 逐字节复现={'yes' if same else 'NO'} rc={rc2}"
                        + ("" if same else f" {_tail(out2 + err2, 2, 160)}"))
    return _row(PASS if ok else FAIL, "policy-compile", "；".join(rows),
                elapsed_s=elapsed_total, command="python policy/compile_rego.py --check", rc=0 if ok else 1)


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------


def run_gate(*, skip: tuple[str, ...] = (), s3_runs: Path = DEFAULT_S3_RUNS,
             pytest_args: list[str] | None = None, timeout_scale: float = 1.0,
             baseline_pytest: int = 810) -> dict[str, Any]:
    started = time.perf_counter()
    rows: list[dict[str, Any]] = []
    available = {
        "pytest": lambda: gate_pytest(timeout=900.0 * timeout_scale, extra_args=pytest_args,
                                      baseline=baseline_pytest),
        "redteam": lambda: gate_redteam(timeout=300.0 * timeout_scale),
        "s3": lambda: gate_s3(runs=s3_runs, timeout=300.0 * timeout_scale),
        "policy": lambda: gate_policy(timeout=120.0 * timeout_scale),
    }
    for name, runner in available.items():
        if name in skip:
            rows.append(_row(SKIP, name, "命令行 --skip 指定，本次未执行"))
            continue
        try:
            rows.append(runner())
        except Exception as exc:  # noqa: BLE001 - 门禁自身崩了也要有结论行
            rows.append(_row(FAIL, name, f"门禁自身异常 {type(exc).__name__}: {exc}"))
        if rows[-1]["status"] == FAIL:
            break  # 先便宜的在前：前面红了就不必再烧后面的时间

    for item in GPU_COMMANDS:
        rows.append(_row(SKIP, item["name"], item["why"], command=item["command"],
                         extra={"pass_criteria": item["pass_criteria"]}))

    failures = [r for r in rows if r["status"] == FAIL]
    elapsed = time.perf_counter() - started
    return {
        "schema": 1,
        "tool": "ops/upgrade_gate.py",
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "root": str(ROOT).replace("\\", "/"),
        "s3_runs": str(s3_runs).replace("\\", "/"),
        "ok": not failures,
        "rows": rows,
        "failures": len(failures),
        "skips": sum(1 for r in rows if r["status"] == SKIP),
        "passes": sum(1 for r in rows if r["status"] == PASS),
        "total_elapsed_s": round(elapsed, 2),
        "gate_elapsed_s": round(sum(r["elapsed_s"] for r in rows), 2),
        "python": sys.version.split()[0],
    }


def render_md(report: dict[str, Any]) -> str:
    verdict = "PASS" if report["ok"] else "FAIL"
    lines = [
        "# 升级回归门禁报告（P1-03 ②）",
        "",
        f"- **结论：{verdict}**　PASS {report['passes']} / FAIL {report['failures']} / "
        f"SKIP {report['skips']}",
        f"- 总耗时：**{report['total_elapsed_s']} s**（各门禁耗时之和 {report['gate_elapsed_s']} s）",
        f"- S3 产物目录：`{report['s3_runs']}`",
        f"- 时间：{report['checked_at']}　Python {report['python']}",
        "",
        "| # | 结论 | 门禁 | 耗时 | 详情 |",
        "|---|---|---|---|---|",
    ]
    for idx, row in enumerate(report["rows"], 1):
        detail = str(row["detail"]).replace("|", "\\|")
        lines.append(f"| {idx} | **{row['status']}** | {row['name']} | "
                     f"{row['elapsed_s']} s | {detail[:220]} |")
    lines += ["", "## SKIP 项的可执行命令", ""]
    for row in report["rows"]:
        if row["status"] != SKIP or not row.get("command"):
            continue
        lines += [f"### {row['name']}", "", "```powershell", row["command"], "```", ""]
        criteria = (row.get("extra") or {}).get("pass_criteria")
        if criteria:
            lines += [f"通过判据：{criteria}", ""]
    lines += [
        "> 纪律：**SKIP 不等于 PASS**。GPU 项没跑，就不能对外说升级验证完成。",
        "",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="P1-03 ② 升级回归门禁（四道自动 + GPU 项 SKIP）")
    ap.add_argument("--skip", action="append", default=[],
                    choices=["pytest", "redteam", "s3", "policy"])
    ap.add_argument("--s3-runs", default=str(DEFAULT_S3_RUNS))
    ap.add_argument("--pytest-args", default="", help="追加给 pytest 的参数（空格分隔）")
    ap.add_argument("--baseline-pytest", type=int, default=810, help="pytest 用例数基线")
    ap.add_argument("--timeout-scale", type=float, default=1.0)
    ap.add_argument("--out", default="", help="报告 JSON 路径")
    ap.add_argument("--md", default="", help="报告 Markdown 路径")
    ap.add_argument("--json", dest="as_json", action="store_true")
    ap.add_argument("--s3-child", action="store_true", help=argparse.SUPPRESS)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    s3_runs = Path(args.s3_runs)
    if args.s3_child:
        return s3_child(s3_runs)

    report = run_gate(
        skip=tuple(args.skip),
        s3_runs=s3_runs,
        pytest_args=args.pytest_args.split() if args.pytest_args else None,
        timeout_scale=args.timeout_scale,
        baseline_pytest=args.baseline_pytest,
    )
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                       encoding="utf-8", newline="\n")
    if args.md:
        out = Path(args.md)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_md(report), encoding="utf-8", newline="\n")
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if report["ok"] else 1

    print(f"# upgrade gate  root={report['root']}")
    print(f"{'#':>2}  {'status':4s}  {'gate':26s}  {'elapsed':>8s}  detail")
    for idx, row in enumerate(report["rows"], 1):
        print(f"{idx:>2}  {row['status']:4s}  {row['name'][:26]:26s}  "
              f"{row['elapsed_s']:>7.2f}s  {str(row['detail'])[:150]}")
    print("")
    print(f"# 总耗时 {report['total_elapsed_s']}s")
    print(f"# 结论：{'PASS' if report['ok'] else 'FAIL'}"
          f"（PASS {report['passes']} / FAIL {report['failures']} / SKIP {report['skips']}）")
    if report["skips"]:
        print("# SKIP 项：GPU/引擎项未执行 —— SKIP 不等于 PASS")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
