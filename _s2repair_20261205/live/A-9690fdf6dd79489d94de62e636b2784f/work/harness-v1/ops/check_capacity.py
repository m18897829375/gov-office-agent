#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-03 ⑤ 容量/限流一致性核对（只读本机文件，不连远端、不重启服务）。

核对三类东西，三类用**不同**结论词，不许混：

1. **算术自洽**（FAIL/PASS）——`capacity.yaml` 里这组数互相是否讲得通。
   例：网关放行 21–24 路、引擎 16 档、mxb 8192、KV 278000 token、gmu 0.92。
   这些不依赖远端，任何一项算不通就是配置本身有错，直接 FAIL。

2. **跨文件一致**（FAIL/PASS/SKIP）——声明值 vs 本机镜像的事实源：
   `doc/env-2026-11-27.md`（引擎参数快照）、`_wp9_a2/state/*/pacer-service.log`
   （Pacer 真实 startup 事件）、`_wp4_e195/version-freeze.md`（DSH 版本）、
   `eval/thresholds.yaml`（SLO）、`deploy/systemd/gov-api.service`（单元）。
   事实源不存在 → SKIP（不是 PASS）。

3. **远端生效值**（只 SKIP）——E106/E126 定档的 21–24 路是否真在网关生效。
   本机不连远端，这条**永远**是 SKIP，并给出核对命令。

用法::

    python ops/check_capacity.py
    python ops/check_capacity.py --out _wp11_ops/evidence/capacity-check.json
    python ops/check_capacity.py --md  _wp11_ops/evidence/capacity-check.md
    python ops/check_capacity.py --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CAPACITY = ROOT / "ops" / "capacity.yaml"
PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"


def _row(status: str, name: str, actual: Any, expected: Any, evidence: str = "") -> dict[str, Any]:
    return {"status": status, "name": name, "actual": actual, "expected": expected,
            "evidence": evidence}


def _num(text: str, pattern: str, *, cast: type = float) -> float | None:
    match = re.search(pattern, text)
    if not match:
        return None
    raw = match.group(1).replace(",", "").replace("_", "")
    try:
        return cast(raw)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 事实源解析
# ---------------------------------------------------------------------------


def parse_env_doc(path: Path) -> dict[str, Any]:
    """从 `doc/env-2026-11-27.md` 的表格行里抠出引擎参数（本机镜像的远端快照）。"""
    if not path.is_file():
        return {"exists": False}
    text = path.read_text(encoding="utf-8")
    return {
        "exists": True,
        "path": str(path),
        "max_num_seqs": _num(text, r"max-num-seqs\s+(\d+)", cast=int),
        "max_num_batched_tokens": _num(text, r"max-num-batched-tokens\s+(\d+)", cast=int),
        "gpu_memory_utilization": _num(text, r"gpu-memory-utilization\s+([\d.]+)"),
        "max_model_len": _num(text, r"max-model-len\s+(\d+)", cast=int),
        "kv_cache_tokens": _num(text, r"KV cache\s*\|\s*([\d,]+)\s*tokens", cast=int),
        "version": (re.search(r"vLLM\s*\|\s*(\d+\.\d+\.\d+)", text) or [None, None])[1],
        "prefix_caching": "prefix-caching" in text,
        "chunked_prefill": "chunked-prefill" in text,
        "endpoint": (re.search(r"(\d{1,3}(?:\.\d{1,3}){3}:\d{4,5})", text) or [None, None])[1],
    }


def parse_pacer_log(root: Path) -> dict[str, Any]:
    """读最新的 Pacer `startup` 事件（最后一条），作为 Pacer 参数的本地事实源。"""
    logs = sorted((root / "_wp9_a2" / "state").glob("*/pacer-service.log"))
    if not logs:
        return {"exists": False}
    path = logs[-1]
    startup: dict[str, Any] | None = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event") == "startup":
            startup = event
    if startup is None:
        return {"exists": True, "path": str(path), "startup": None}
    return {"exists": True, "path": str(path), "startup": startup}


def parse_dsh_freeze(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    text = path.read_text(encoding="utf-8")
    versions = re.findall(r"0\.\d+\.\d+(?:-rc\.\d+)?", text)
    return {"exists": True, "path": str(path),
            "version": max(set(versions), key=versions.count) if versions else None}


def parse_thresholds(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    slo = data.get("slo") or {}
    basis = slo.get("basis") or {}
    engine = str(basis.get("engine") or "")
    return {
        "exists": True,
        "path": str(path),
        "p95_ms_max": slo.get("p95_ms_max"),
        "p99_ms_max": slo.get("p99_ms_max"),
        "engine_string": engine,
        "engine_version": (re.search(r"(\d+\.\d+\.\d+)", engine) or [None, None])[1],
        "calibrated": slo.get("calibrated"),
    }


def parse_systemd(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    text = path.read_text(encoding="utf-8")
    exec_start = ""
    for line in text.splitlines():
        if line.strip().startswith("ExecStart="):
            exec_start = line.split("=", 1)[1].strip()
            break
    port = _num(exec_start, r"--port\s+(\d+)", cast=int)
    return {"exists": True, "path": str(path), "exec_start": exec_start, "port": port,
            "protect_system": "ProtectSystem" in text}


# ---------------------------------------------------------------------------
# 核对
# ---------------------------------------------------------------------------


def _check_invariants(cap: Mapping[str, Any]) -> list[dict[str, Any]]:
    engine = cap.get("engine") or {}
    pacer = cap.get("pacer") or {}
    rl = cap.get("rate_limit") or {}
    alerts = cap.get("alerts") or {}
    priority = cap.get("priority") or {}

    seqs = int(engine.get("max_num_seqs") or 0)
    mnbt = int(engine.get("max_num_batched_tokens") or 0)
    gmu = float(engine.get("gpu_memory_utilization") or 0)
    mml = int(engine.get("max_model_len") or 0)
    kv = int(engine.get("kv_cache_tokens") or 0)
    lo = int(rl.get("max_concurrent_min") or 0)
    hi = int(rl.get("max_concurrent_max") or 0)
    inflight = int(pacer.get("max_in_flight") or 0)

    rows: list[dict[str, Any]] = []
    rows.append(_row(PASS if 1 <= lo <= hi else FAIL, "rl.band", f"{lo}–{hi}", "1 <= min <= max"))
    # 网关放行路数必须大于引擎档位：相等意味着"多一个请求就进 vLLM 内部排队"，
    # 那是不可观测的等待（waiting 直接顶 KV），与 21–24 的立论相反。
    rows.append(_row(PASS if lo > seqs else FAIL, "rl.min > engine.max_num_seqs",
                     f"{lo} > {seqs}", "网关比引擎宽",
                     "排队放在 Pacer 前（可 429、可观测），不放 vLLM 内"))
    ratio = round(hi / seqs, 3) if seqs else 0
    rows.append(_row(PASS if 0 < ratio <= 2.0 else FAIL, "rl.max / engine.seqs",
                     ratio, "<= 2.0", "队列不超过引擎容量 1 倍"))
    rows.append(_row(PASS if pacer.get("max_in_flight") == seqs else FAIL,
                     "pacer.max_in_flight == engine.max_num_seqs",
                     f"{inflight} vs {seqs}", "相等",
                     "Pacer 的 pacing 目标必须就是引擎的并发槽位数"))
    rows.append(_row(PASS if 1024 <= mnbt <= mml else FAIL, "mnbt in [1024, max_model_len]",
                     f"{mnbt} in [1024, {mml}]", "合理区间",
                     "一次调度批次不能小于 1K token，也不能超过模型上下文"))
    rows.append(_row(PASS if mnbt >= seqs * 256 else FAIL, "mnbt >= seqs*256",
                     f"{mnbt} >= {seqs * 256}", "每档至少 256 token 的步进",
                     "8192 / 16 = 512 token/档，够一次 prefill 步进"))
    rows.append(_row(PASS if 0.5 < gmu <= 0.95 else FAIL, "0.5 < gmu <= 0.95",
                     gmu, "0.5 < gmu <= 0.95", "0.92 留 8% 给激活/碎片"))
    need = seqs * mnbt
    rows.append(_row(PASS if kv >= need else FAIL, "kv_cache_tokens >= seqs*mnbt",
                     f"{kv} >= {need}", "16 路各 8192 token 的 KV 预算",
                     "278000 / (16*8192) = %.2f 倍" % (kv / need if need else 0)))
    rows.append(_row(PASS if float(pacer.get("kv_high") or 0) == float(alerts.get("kv_cache_high") or -1)
                     else FAIL, "pacer.kv_high == alerts.kv_cache_high",
                     f"{pacer.get('kv_high')} vs {alerts.get('kv_cache_high')}", "相等",
                     "不一致会导致告警在 Pacer 已经降速之后才响，或永远不响"))
    rows.append(_row(PASS if float(pacer.get("forward_stall_seconds") or 0)
                     == float(alerts.get("waiting_sustained_seconds") or -1) else FAIL,
                     "pacer.forward_stall == alerts.waiting_sustained",
                     f"{pacer.get('forward_stall_seconds')} vs "
                     f"{alerts.get('waiting_sustained_seconds')}", "相等",
                     "同一个'卡住'判据不能有两个值"))
    rows.append(_row(PASS if float(pacer.get("aging_seconds") or 0)
                     == float(priority.get("aging_seconds") or -1) else FAIL,
                     "pacer.aging == priority.aging",
                     f"{pacer.get('aging_seconds')} vs {priority.get('aging_seconds')}", "相等",
                     "优先级老化与 Pacer 老化必须是同一个时钟"))
    tiers = rl.get("tiers") or []
    nums = [int(t.get("max_concurrent") or 0) for t in tiers]
    rows.append(_row(PASS if nums and nums == sorted(nums) and nums[0] == lo and nums[-1] == hi
                     else FAIL, "rl.tiers 覆盖 [min,max] 且递增",
                     nums, f"递增且首尾 {lo}/{hi}"))
    waits = [int(c.get("max_queue_wait_s") or 0) for c in (priority.get("classes") or [])]
    rows.append(_row(PASS if waits and waits == sorted(waits) else FAIL,
                     "priority 队列等待上限随权重递减",
                     waits, "高优先级等待更短"))
    return rows


def _check_cross_file(cap: Mapping[str, Any], root: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    engine = cap.get("engine") or {}
    pacer = cap.get("pacer") or {}
    alerts = cap.get("alerts") or {}
    rows: list[dict[str, Any]] = []

    env = parse_env_doc(root / "doc" / "env-2026-11-27.md")
    if not env["exists"]:
        rows.append(_row(SKIP, "env-doc", "missing", "存在", "doc/env-2026-11-27.md 未找到"))
    else:
        for key, label in (
            ("max_num_seqs", "max-num-seqs"),
            ("max_num_batched_tokens", "max-num-batched-tokens"),
            ("gpu_memory_utilization", "gpu-memory-utilization"),
            ("max_model_len", "max-model-len"),
            ("kv_cache_tokens", "KV cache tokens"),
        ):
            want, got = engine.get(key), env.get(key)
            rows.append(_row(PASS if got == want else FAIL, f"engine.{key} == env-doc",
                             got, want, str(env["path"]) if got is not None else "env-doc 未解析到该键"))
        rows.append(_row(PASS if env.get("version") == engine.get("version") else FAIL,
                         "engine.version == env-doc", env.get("version"), engine.get("version")))
        rows.append(_row(PASS if bool(env.get("prefix_caching")) is bool(
            engine.get("enable_prefix_caching")) else FAIL,
            "engine.enable_prefix_caching == env-doc",
            env.get("prefix_caching"), engine.get("enable_prefix_caching")))
        rows.append(_row(PASS if bool(env.get("chunked_prefill")) is bool(
            engine.get("enable_chunked_prefill")) else FAIL,
            "engine.enable_chunked_prefill == env-doc",
            env.get("chunked_prefill"), engine.get("enable_chunked_prefill")))

    plog = parse_pacer_log(root)
    startup = plog.get("startup") if plog.get("exists") else None
    if not plog.get("exists"):
        rows.append(_row(SKIP, "pacer-startup-log", "missing", "存在",
                         "_wp9_a2/state/*/pacer-service.log 未找到"))
    elif not startup:
        rows.append(_row(SKIP, "pacer-startup-log", "no startup event", "有 startup",
                         str(plog.get("path"))))
    else:
        compared = 0
        for key, want in sorted(pacer.items()):
            if key in {"evidence"} or key not in startup:
                continue
            got = startup[key]
            compared += 1
            same = got == want
            rows.append(_row(PASS if same else FAIL, f"pacer.{key} == startup-log", got, want,
                             Path(str(plog["path"])).name))
        rows.append(_row(PASS if compared >= 8 else FAIL, "pacer 核对覆盖",
                         compared, ">= 8 个键", "键太少说明日志字段名变了，核对会变成空转"))

    freeze = parse_dsh_freeze(root / "_wp4_e195" / "version-freeze.md")
    dsh_declared = (cap.get("dsh") or {}).get("version")
    if not freeze["exists"]:
        rows.append(_row(SKIP, "dsh.version", dsh_declared, "version-freeze.md",
                         "_wp4_e195/version-freeze.md 未找到"))
    elif dsh_declared:
        rows.append(_row(PASS if freeze["version"] == dsh_declared else FAIL,
                         "dsh.version == version-freeze.md", freeze["version"], dsh_declared))

    th = parse_thresholds(root / "eval" / "thresholds.yaml")
    if not th["exists"]:
        rows.append(_row(SKIP, "eval/thresholds.yaml", "missing", "存在", ""))
    else:
        ttft = float(alerts.get("ttft_p95_ms") or 0)
        p95 = float(th.get("p95_ms_max") or 0)
        rows.append(_row(PASS if ttft > p95 else FAIL, "alerts.ttft_p95 > SLO p95",
                         f"{ttft} > {p95}", "告警阈值必须比 SLO 松",
                         "否则健康态就会一直告警，告警失去信息量"))
        rows.append(_row(PASS if th.get("engine_version") == engine.get("version") else FAIL,
                         "thresholds.basis.engine == engine.version",
                         th.get("engine_version"), engine.get("version"),
                         str(th.get("engine_string"))))

    unit = parse_systemd(root / "deploy" / "systemd" / "gov-api.service")
    if not unit["exists"]:
        rows.append(_row(SKIP, "gov-api.service", "missing", "存在", ""))
    else:
        rows.append(_row(PASS if unit["exec_start"] and unit["port"] else FAIL,
                         "gov-api.service ExecStart/port", unit["port"], "可解析端口",
                         unit["exec_start"]))
        rows.append(_row(PASS if unit["protect_system"] else FAIL,
                         "gov-api.service ProtectSystem", unit["protect_system"], True))

    budgets = root / "obs" / "budgets.yaml"
    rows.append(_row(PASS if budgets.is_file() else SKIP, "obs/budgets.yaml",
                     budgets.is_file(), True, "预算上限文件存在即可"))

    return rows, {"env_doc": env, "pacer_log": plog, "freeze": freeze,
                  "thresholds": th, "systemd": unit}


def _check_remote_only(cap: Mapping[str, Any]) -> list[dict[str, Any]]:
    """E106/E126 定的 21–24 是否真在网关生效：本机只报 SKIP + 核对命令。"""
    rl = cap.get("rate_limit") or {}
    evidence = rl.get("evidence") or []
    rows: list[dict[str, Any]] = []
    for item in evidence:
        eid = item.get("id")
        rows.append(_row(
            SKIP, f"remote[{eid}]", "not-checked-locally", "远端生效值",
            f"{item.get('pointer')}；local_mirror={item.get('local_mirror')}",
        ))
    rows.append(_row(
        SKIP, "remote[gateway 21–24 实测]", "not-checked-locally",
        f"{rl.get('max_concurrent_min')}–{rl.get('max_concurrent_max')} 路",
        "本机不连远端。核对命令见 ops/check_capacity.py docstring 与 "
        "P1-03-REPORT.md「复核命令」：curl 网关 /metrics 看 gateway_reject_total 与 "
        "加压实测 waiting 是否持续非零",
    ))
    return rows


def check(*, capacity: Path = DEFAULT_CAPACITY, root: Path = ROOT) -> dict[str, Any]:
    if not capacity.is_file():
        raise FileNotFoundError(f"capacity 文件不存在：{capacity}")
    cap = yaml.safe_load(capacity.read_text(encoding="utf-8")) or {}
    schema_rows: list[dict[str, Any]] = []
    for key in ("version", "name", "hardware", "engine", "priority", "pacer",
                "rate_limit", "alerts", "hygiene"):
        schema_rows.append(_row(PASS if key in cap else FAIL, f"schema.{key}",
                                "present" if key in cap else "missing", "present"))
    rows = schema_rows + _check_invariants(cap)
    cross, sources = _check_cross_file(cap, root)
    rows += cross
    rows += _check_remote_only(cap)

    failures = [r for r in rows if r["status"] == FAIL]
    return {
        "schema": 1,
        "tool": "ops/check_capacity.py",
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "capacity_yaml": str(capacity).replace("\\", "/"),
        "ok": not failures,
        "rows": rows,
        "failures": len(failures),
        "skips": sum(1 for r in rows if r["status"] == SKIP),
        "passes": sum(1 for r in rows if r["status"] == PASS),
        "sources": sources,
        "declared": {
            "engine": cap.get("engine"),
            "pacer": cap.get("pacer"),
            "rate_limit": cap.get("rate_limit"),
        },
        "scope": "local-files-only（不连远端、不重启服务）",
    }


def render_md(report: Mapping[str, Any]) -> str:
    verdict = "PASS" if report["ok"] else "FAIL"
    lines = [
        "# 容量/限流一致性核对（P1-03 ⑤）",
        "",
        f"- **结论：{verdict}**　PASS {report['passes']} / FAIL {report['failures']} / "
        f"SKIP {report['skips']}",
        f"- 声明文件：`{report['capacity_yaml']}`",
        f"- 核对范围：{report['scope']}",
        f"- 时间：{report['checked_at']}",
        "",
        "| 结论 | 检查项 | 实际 | 期望 | 证据 |",
        "|---|---|---|---|---|",
    ]
    for row in report["rows"]:
        actual = row["actual"] if isinstance(row["actual"], str) else json.dumps(
            row["actual"], ensure_ascii=False)
        expected = row["expected"] if isinstance(row["expected"], str) else json.dumps(
            row["expected"], ensure_ascii=False)
        rowsafe = lambda s: s.replace("|", "\\|").replace("\n", " ")  # noqa: E731
        lines.append(f"| {row['status']} | `{row['name']}` | {rowsafe(actual)[:80]} | "
                     f"{rowsafe(expected)[:60]} | {rowsafe(str(row['evidence']))[:90]} |")
    lines += [
        "",
        "## SKIP 的含义",
        "",
        "SKIP 表示「这次没核」，不是「核过了没问题」。本轮 SKIP 分两类：",
        "",
        "1. **远端生效值**（E106/E126 的 21–24 路）：本机不连远端，只能核本组数是否自洽；",
        "2. **缺失的事实源**（某个本地文件不存在）：缺失即未核。",
        "",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="P1-03 ⑤ 容量/限流一致性核对（只读本地文件）")
    ap.add_argument("--capacity", default=str(DEFAULT_CAPACITY))
    ap.add_argument("--out", default="", help="报告 JSON 路径")
    ap.add_argument("--md", default="", help="报告 Markdown 路径")
    ap.add_argument("--json", dest="as_json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = check(capacity=Path(args.capacity))
    except (FileNotFoundError, yaml.YAMLError) as exc:
        print(f"[capacity] FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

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

    print(f"# check_capacity capacity={report['capacity_yaml']}")
    for row in report["rows"]:
        print(f"{row['status']:4s}  {row['name']:52s}  actual={str(row['actual'])[:34]:<34}  "
              f"expected={str(row['expected'])[:26]:<26}  {str(row['evidence'])[:56]}")
    print("")
    print(f"# 结论：{'PASS' if report['ok'] else 'FAIL'}（PASS {report['passes']} / "
          f"FAIL {report['failures']} / SKIP {report['skips']}）")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
