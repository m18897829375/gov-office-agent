#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-03 ④ 磁盘与日志卫生：水位 / 增长 Top N / 超阈值清理建议（默认 dry-run）。

报告三样东西
------------
1. **水位**：`harness-v1` 与 workspace 所在卷的 `total / used / free / used_pct`，
   与阈值比 → `OK / WARN / CRIT`（阈值读 `ops/capacity.yaml` 的 `hygiene:` 段）。
2. **`runs/` 增长**：总量、条数、按体积 Top N、按"陈旧天数"Top N
   （陈旧 = mtime 早于 `stale_days`，这些才是清理候选）。
3. **日志增长**：`*.log / *.jsonl / *.ndjson / *.bak / *.tmp` 的 Top N，
   单个文件超 `log_warn_mb` → 建议轮转。

清理建议 vs 真删
----------------
默认 **dry-run**：只打印建议，附**可直接粘贴的命令**，一个字节都不删。
要真删必须同时给 `--apply` + `--allow-prefix <相对前缀>`（可重复）+ `--yes`；
三者缺一就拒绝执行。这是刻意的：清理脚本是这套东西里唯一有破坏力的部件。

受保护路径（永不删）
--------------------
`obs/`、`policy/`、`src/`、`tests/`、`api/`、`review/`、`supply/`、`eval/`、
`deploy/bundle/`、`_wp2_e193/`、`_envsetup-*`、`compliance-v1/`、`_g8_evidence_mirror/`、
`_wp11_ops/evidence/`、任何 `docs`/`*.md`。命中即从候选里剔除并写明原因。

清理记录格式（`_wp11_ops/hygiene/cleanup-log.jsonl`，一次清理一行）
-----------------------------------------------------------------
```json
{"schema":1,"at":"2026-11-30T23:40:00+08:00","mode":"apply","operator":"ops-oncall",
 "thresholds":{"stale_days":30,"runs_warn_gb":5,"log_warn_mb":200},
 "allow_prefixes":["runs/tmp"],
 "candidates":[{"path":"runs/tmp/x.log","bytes":123,"age_days":41,"reason":"stale-log"}],
 "deleted":[{"path":"runs/tmp/x.log","bytes":123}],
 "skipped":[{"path":"runs/e2e/a.jsonl","reason":"protected-prefix"}],
 "bytes_freed":123,"dry_run":false}
```
dry-run 也写一行（`"dry_run":true, "deleted":[]`）——"这次看过但没清"本身是运维记录。

用法::

    python ops/disk_hygiene.py                      # dry-run，读 capacity.yaml 阈值
    python ops/disk_hygiene.py --top 20 --json
    python ops/disk_hygiene.py --stale-days 7 --runs-warn-gb 2
    python ops/disk_hygiene.py --apply --allow-prefix runs/tmp --yes
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
DEFAULT_CAPACITY = ROOT / "ops" / "capacity.yaml"
LOG_DIR = ROOT / "_wp11_ops" / "hygiene"
PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"

#: 相对 ROOT（或 WORKSPACE）的受保护前缀：清理时永不删
PROTECTED: tuple[str, ...] = (
    "obs/", "policy/", "src/", "tests/", "api/", "review/", "supply/", "eval/",
    "deploy/bundle/", "deploy/systemd/", "context/", "authz/", "sandbox/", "mcp/",
    "_wp2_e193/", "_envsetup-", "compliance-v1/", "_g8_evidence_mirror/",
    "_wp11_ops/evidence/", "_wp11_ops/backups/", "_wp11_ops/drift/", "ops/",
    "s3-eval/", "doc/",
)

#: 扫描时整棵跳过的目录名（体积大、与运维无关）
SKIP_DIRS = frozenset({
    "node_modules", "__pycache__", ".git", ".pytest_cache", ".hypothesis",
    ".venv", "venv", "site-packages", ".mypy_cache", ".ruff_cache",
})

#: 日志类后缀
LOG_SUFFIXES = (".log", ".ndjson", ".bak", ".tmp", ".out", ".err")

#: 单文件超过这个大小才进"日志 Top N"（否则噪声太多）
LOG_MIN_BYTES = 256 * 1024


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(moment: datetime | None = None) -> str:
    return (moment or _now()).isoformat(timespec="seconds")


def load_thresholds(path: Path = DEFAULT_CAPACITY) -> dict[str, Any]:
    defaults = {"disk_warn_pct": 80, "disk_crit_pct": 90, "stale_days": 30,
                "runs_warn_gb": 5, "log_warn_mb": 200, "top_n": 10}
    if not path.is_file():
        return {**defaults, "source": "fallback(default)", "path": None}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    merged = {**defaults, **(data.get("hygiene") or {})}
    merged["source"] = "capacity.yaml"
    merged["path"] = str(path).replace("\\", "/")
    return merged


def _walk(base: Path) -> Iterable[tuple[Path, os.stat_result]]:
    for dirpath, dirnames, filenames in os.walk(base, onerror=lambda _e: None):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                yield path, path.stat()
            except OSError:
                continue


def _human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024.0
    return f"{n:.1f}TB"


def _rel(path: Path) -> str:
    for base in (ROOT, WORKSPACE):
        try:
            return str(path.resolve().relative_to(base.resolve())).replace("\\", "/")
        except ValueError:
            continue
    return str(path).replace("\\", "/")


def _is_protected(rel: str) -> str | None:
    """命中受保护前缀则返回原因（给报告看），否则 None。"""
    for prefix in PROTECTED:
        if rel == prefix.rstrip("/") or rel.startswith(prefix):
            return f"protected-prefix({prefix})"
    if rel.endswith(".md"):
        return "documentation"
    return None


def disk_watermarks() -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for base in (ROOT, WORKSPACE):
        try:
            usage = shutil.disk_usage(str(base))
        except OSError as exc:
            seen[str(base)] = {"path": str(base), "error": f"{type(exc).__name__}: {exc}"}
            continue
        key = Path(base).anchor or str(base)
        if key in seen:
            continue
        used_pct = round(usage.used / usage.total * 100.0, 2) if usage.total else 0.0
        seen[key] = {
            "volume": key,
            "sample_path": str(base).replace("\\", "/"),
            "total": usage.total, "used": usage.used, "free": usage.free,
            "used_pct": used_pct,
            "total_h": _human(usage.total), "used_h": _human(usage.used),
            "free_h": _human(usage.free),
        }
    return [v for _, v in sorted(seen.items())]


def scan_runs(*, top: int, stale_days: float) -> dict[str, Any]:
    base = ROOT / "runs"
    now = time.time()
    files: list[dict[str, Any]] = []
    total = 0
    for path, st in _walk(base) if base.is_dir() else []:
        total += st.st_size
        files.append({"path": _rel(path), "bytes": st.st_size, "mtime": int(st.st_mtime),
                      "age_days": round((now - st.st_mtime) / 86400.0, 1)})
    by_size = sorted(files, key=lambda r: r["bytes"], reverse=True)[:top]
    stale = [f for f in files if f["age_days"] >= stale_days]
    stale = sorted(stale, key=lambda r: r["bytes"], reverse=True)[:top]
    return {
        "base": str(base).replace("\\", "/"),
        "exists": base.is_dir(),
        "files": len(files),
        "bytes": total,
        "bytes_h": _human(total),
        "top_by_size": by_size,
        "top_stale": stale,
        "stale_files": len([f for f in files if f["age_days"] >= stale_days]),
        "stale_bytes": sum(f["bytes"] for f in files if f["age_days"] >= stale_days),
    }


def scan_logs(*, top: int, stale_days: float, log_warn_mb: float,
              roots: Iterable[Path] = ()) -> dict[str, Any]:
    now = time.time()
    files: list[dict[str, Any]] = []
    for base in [ROOT, *roots]:
        if not base.is_dir():
            continue
        for path, st in _walk(base):
            suffix = path.suffix.lower()
            is_log = suffix in LOG_SUFFIXES or path.name.endswith(".log")
            if not is_log:
                continue
            rel = _rel(path)
            if rel.startswith("_wp11_ops/"):
                continue  # 本任务自己的证据不纳入清理候选
            files.append({"path": rel, "bytes": st.st_size, "mtime": int(st.st_mtime),
                          "age_days": round((now - st.st_mtime) / 86400.0, 1),
                          "protected": _is_protected(rel)})
    big = [f for f in files if f["bytes"] >= LOG_MIN_BYTES]
    by_size = sorted(big, key=lambda r: r["bytes"], reverse=True)[:top]
    over = [f for f in files if f["bytes"] >= log_warn_mb * 1024 * 1024]
    return {
        "files": len(files),
        "bytes": sum(f["bytes"] for f in files),
        "bytes_h": _human(sum(f["bytes"] for f in files)),
        "top_by_size": by_size,
        "over_threshold": over,
        "over_threshold_count": len(over),
    }


def build_candidates(*, runs: Mapping[str, Any], logs: Mapping[str, Any],
                     stale_days: float, log_warn_mb: float) -> tuple[list[dict[str, Any]],
                                                                     list[dict[str, Any]]]:
    """把陈旧 runs 与超大日志变成清理候选；受保护的进 skipped 并写明原因。"""
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    pool: list[dict[str, Any]] = []
    for item in runs.get("top_stale") or []:
        pool.append({**item, "reason": "stale-run"})
    for item in logs.get("over_threshold") or []:
        pool.append({**item, "reason": "oversize-log"})
    for item in logs.get("top_by_size") or []:
        if item.get("age_days", 0) >= stale_days:
            pool.append({**item, "reason": "stale-log"})
    seen: set[str] = set()
    for item in pool:
        rel = str(item["path"])
        if rel in seen:
            continue
        seen.add(rel)
        protected = item.get("protected") or _is_protected(rel)
        if protected:
            skipped.append({"path": rel, "bytes": item["bytes"], "reason": protected})
            continue
        candidates.append({"path": rel, "bytes": item["bytes"],
                           "age_days": item.get("age_days"), "reason": item["reason"]})
    candidates.sort(key=lambda r: r["bytes"], reverse=True)
    return candidates, skipped


def _rows(watermarks: list[Mapping[str, Any]], thresholds: Mapping[str, Any],
          runs: Mapping[str, Any], logs: Mapping[str, Any],
          candidates: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    warn = float(thresholds["disk_warn_pct"])
    crit = float(thresholds["disk_crit_pct"])
    rows: list[dict[str, Any]] = []
    for wm in watermarks:
        if "error" in wm:
            rows.append({"status": SKIP, "name": f"disk[{wm.get('volume', '?')}]",
                         "actual": wm["error"], "expected": "可读取"})
            continue
        pct = float(wm["used_pct"])
        status = FAIL if pct >= crit else (WARN if pct >= warn else PASS)
        rows.append({
            "status": status, "name": f"disk[{wm['volume']}]",
            "actual": f"{pct}%（free {wm['free_h']} / total {wm['total_h']}）",
            "expected": f"< {warn}% 告警 / < {crit}% 红线",
        })
    warn_gb = float(thresholds["runs_warn_gb"])
    runs_gb = runs["bytes"] / (1024 ** 3)
    rows.append({
        "status": PASS if runs_gb <= warn_gb else WARN,
        "name": "runs/ 总量",
        "actual": f"{runs['bytes_h']}（{runs['files']} 文件）",
        "expected": f"<= {warn_gb} GB",
    })
    rows.append({
        "status": PASS if not runs["top_stale"] else WARN,
        "name": f"runs/ 陈旧文件（≥{thresholds['stale_days']} 天）",
        "actual": f"{runs['stale_files']} 个 / {_human(runs['stale_bytes'])}",
        "expected": "0（有就列建议，不一定非得清）",
    })
    rows.append({
        "status": PASS if logs["over_threshold_count"] == 0 else WARN,
        "name": "日志超阈值",
        "actual": f"{logs['over_threshold_count']} 个 / 共 {logs['files']} 个 "
                  f"{logs['bytes_h']}",
        "expected": f"单文件 < {thresholds['log_warn_mb']} MB",
    })
    rows.append({
        "status": PASS if not candidates else WARN,
        "name": "清理候选",
        "actual": f"{len(candidates)} 项 / {_human(sum(c['bytes'] for c in candidates))}",
        "expected": "0（有候选也只是建议，默认不删）",
    })
    return rows


def _apply(candidates: list[Mapping[str, Any]], *, allow_prefixes: tuple[str, ...],
           dry_run: bool) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    deleted: list[dict[str, Any]] = []
    refused: list[dict[str, Any]] = []
    if dry_run:
        return deleted, refused
    for item in candidates:
        rel = str(item["path"])
        if not any(rel.startswith(p) for p in allow_prefixes):
            refused.append({"path": rel, "reason": "not-in-allow-prefix"})
            continue
        path = ROOT / rel if (ROOT / rel).exists() else WORKSPACE / rel
        try:
            resolved = path.resolve()
            root_resolved = ROOT.resolve()
            ws_resolved = WORKSPACE.resolve()
            if not (str(resolved).startswith(str(root_resolved))
                    or str(resolved).startswith(str(ws_resolved))):
                refused.append({"path": rel, "reason": "outside-workspace"})
                continue
            size = resolved.stat().st_size
            resolved.unlink()
            deleted.append({"path": rel, "bytes": size})
        except OSError as exc:
            refused.append({"path": rel, "reason": f"{type(exc).__name__}: {exc}"})
    return deleted, refused


def hygiene(*, capacity: Path = DEFAULT_CAPACITY, top: int | None = None,
            stale_days: float | None = None, runs_warn_gb: float | None = None,
            log_warn_mb: float | None = None, apply: bool = False,
            allow_prefixes: tuple[str, ...] = (), log_path: Path | None = None,
            operator: str = "") -> dict[str, Any]:
    thresholds = load_thresholds(capacity)
    if top is not None:
        thresholds["top_n"] = top
    if stale_days is not None:
        thresholds["stale_days"] = stale_days
    if runs_warn_gb is not None:
        thresholds["runs_warn_gb"] = runs_warn_gb
    if log_warn_mb is not None:
        thresholds["log_warn_mb"] = log_warn_mb

    top_n = int(thresholds["top_n"])
    stale = float(thresholds["stale_days"])
    watermarks = disk_watermarks()
    runs = scan_runs(top=top_n, stale_days=stale)
    logs = scan_logs(top=top_n, stale_days=stale,
                     log_warn_mb=float(thresholds["log_warn_mb"]))
    candidates, protected_skips = build_candidates(
        runs=runs, logs=logs, stale_days=stale, log_warn_mb=float(thresholds["log_warn_mb"])
    )
    rows = _rows(watermarks, thresholds, runs, logs, candidates)
    dry_run = not apply
    if apply and not allow_prefixes:
        rows.append({"status": FAIL, "name": "apply 前置条件",
                     "actual": "未给 --allow-prefix", "expected": "至少一个允许前缀"})
    deleted, refused = _apply(candidates, allow_prefixes=allow_prefixes, dry_run=dry_run)

    failures = [r for r in rows if r["status"] == FAIL]
    report = {
        "schema": 1,
        "tool": "ops/disk_hygiene.py",
        "checked_at": _iso(),
        "root": str(ROOT).replace("\\", "/"),
        "mode": "apply" if apply else "dry-run",
        "thresholds": {k: thresholds[k] for k in
                       ("disk_warn_pct", "disk_crit_pct", "stale_days",
                        "runs_warn_gb", "log_warn_mb", "top_n")},
        "thresholds_source": {"source": thresholds.get("source"),
                              "path": thresholds.get("path")},
        "watermarks": watermarks,
        "runs": runs,
        "logs": logs,
        "candidates": candidates,
        "protected_skips": protected_skips,
        "deleted": deleted,
        "refused": refused,
        "bytes_reclaimable": sum(c["bytes"] for c in candidates),
        "bytes_reclaimable_h": _human(sum(c["bytes"] for c in candidates)),
        "rows": rows,
        "ok": not failures,
        "failures": len(failures),
        "warns": sum(1 for r in rows if r["status"] == WARN),
    }

    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "schema": 1, "at": report["checked_at"], "mode": report["mode"],
            "operator": operator or os.environ.get("USERNAME") or os.environ.get("USER") or "",
            "thresholds": report["thresholds"],
            "allow_prefixes": list(allow_prefixes),
            "candidates": candidates,
            "deleted": deleted,
            "skipped": protected_skips + refused,
            "bytes_freed": sum(d["bytes"] for d in deleted),
            "bytes_reclaimable": report["bytes_reclaimable"],
            "dry_run": dry_run,
        }
        with log_path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        report["cleanup_log"] = str(log_path).replace("\\", "/")
    return report


def render_md(report: Mapping[str, Any]) -> str:
    rows = report["rows"]
    verdict = "FAIL" if report["failures"] else ("WARN" if report["warns"] else "PASS")
    lines = [
        "# 磁盘与日志卫生（P1-03 ④）",
        "",
        f"- **结论：{verdict}**　模式 `{report['mode']}`　"
        f"FAIL {report['failures']} / WARN {report['warns']}",
        f"- 时间：{report['checked_at']}　阈值来源："
        f"{report['thresholds_source']['source']} `{report['thresholds_source']['path']}`",
        f"- 可回收：**{report['bytes_reclaimable_h']}**（{len(report['candidates'])} 项）"
        f"　本次真删：{len(report['deleted'])} 项",
        "",
        "## 水位与阈值",
        "",
        "| 结论 | 项 | 实际 | 期望 |",
        "|---|---|---|---|",
    ]
    for row in rows:
        lines.append(f"| {row['status']} | {row['name']} | {row['actual']} | {row['expected']} |")
    lines += ["", f"## 磁盘水位", "", "| 卷 | 总 | 已用 | 可用 | 使用率 |", "|---|---|---|---|---|"]
    for wm in report["watermarks"]:
        if "error" in wm:
            lines.append(f"| {wm.get('volume')} | — | — | — | {wm['error']} |")
            continue
        lines.append(f"| `{wm['volume']}` | {wm['total_h']} | {wm['used_h']} | "
                     f"{wm['free_h']} | {wm['used_pct']}% |")
    lines += ["", "## runs/ 体积 Top", "", "| 路径 | 体积 | 陈旧天数 |", "|---|---|---|"]
    for item in report["runs"]["top_by_size"]:
        lines.append(f"| `{item['path']}` | {_human(item['bytes'])} | {item['age_days']} |")
    lines += ["", "## 日志体积 Top（≥256 KB）", "", "| 路径 | 体积 | 陈旧天数 |", "|---|---|---|"]
    for item in report["logs"]["top_by_size"]:
        lines.append(f"| `{item['path']}` | {_human(item['bytes'])} | {item['age_days']} |")
    if report["protected_skips"]:
        lines += ["", "## 被保护而剔除（不参与清理）", "",
                  "| 路径 | 体积 | 原因 |", "|---|---|---|"]
        for item in report["protected_skips"]:
            lines.append(f"| `{item['path']}` | {_human(item['bytes'])} | {item['reason']} |")
    lines += ["", "## 清理建议（dry-run 只打印，不执行）", ""]
    if not report["candidates"]:
        lines.append("无候选：当前没有超过阈值的陈旧文件/超大日志。")
    else:
        lines += ["```powershell", "# 逐条确认后再执行；本脚本默认 dry-run",
                  "# python ops/disk_hygiene.py --apply --allow-prefix <前缀> --yes"]
        for item in report["candidates"][:20]:
            lines.append(f"# 建议清理 [{item['reason']} {_human(item['bytes'])} "
                         f"age={item['age_days']}d] {item['path']}")
        lines.append("```")
    lines += ["", f"清理记录：`{report.get('cleanup_log', '(未写，--log 未指定)')}`", ""]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="P1-03 ④ 磁盘/日志卫生（默认 dry-run）")
    ap.add_argument("--capacity", default=str(DEFAULT_CAPACITY), help="阈值来源")
    ap.add_argument("--top", type=int, default=None)
    ap.add_argument("--stale-days", type=float, default=None)
    ap.add_argument("--runs-warn-gb", type=float, default=None)
    ap.add_argument("--log-warn-mb", type=float, default=None)
    ap.add_argument("--apply", action="store_true", help="真删（必须同时给 --allow-prefix --yes）")
    ap.add_argument("--allow-prefix", action="append", default=[],
                    help="允许删除的相对前缀（可重复）")
    ap.add_argument("--yes", action="store_true", help="确认执行 --apply")
    ap.add_argument("--log", default="", help="清理记录 JSONL（默认 _wp11_ops/hygiene/cleanup-log.jsonl）")
    ap.add_argument("--operator", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--md", default="")
    ap.add_argument("--json", dest="as_json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.apply and not args.yes:
        print("[hygiene] 拒绝执行：--apply 必须同时给 --yes 与 --allow-prefix",
              file=sys.stderr)
        return 2
    if args.apply and not args.allow_prefix:
        print("[hygiene] 拒绝执行：--apply 必须给至少一个 --allow-prefix", file=sys.stderr)
        return 2
    log_path = Path(args.log) if args.log else LOG_DIR / "cleanup-log.jsonl"
    report = hygiene(
        capacity=Path(args.capacity), top=args.top, stale_days=args.stale_days,
        runs_warn_gb=args.runs_warn_gb, log_warn_mb=args.log_warn_mb,
        apply=args.apply, allow_prefixes=tuple(args.allow_prefix),
        log_path=log_path, operator=args.operator,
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

    print(f"# disk_hygiene mode={report['mode']}  thresholds={report['thresholds']}")
    for row in report["rows"]:
        print(f"{row['status']:4s}  {row['name']:32s}  actual={row['actual']:<40}  "
              f"expected={row['expected']}")
    print("")
    print(f"# runs/ {report['runs']['bytes_h']} / {report['runs']['files']} 文件；"
          f"日志 {report['logs']['bytes_h']} / {report['logs']['files']} 个")
    print(f"# 可回收 {report['bytes_reclaimable_h']}（{len(report['candidates'])} 项）"
          f"　真删 {len(report['deleted'])} 项")
    print(f"# 清理记录：{report.get('cleanup_log')}")
    print(f"# 结论：{'PASS' if report['ok'] else 'FAIL'}"
          f"（FAIL {report['failures']} / WARN {report['warns']}）")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
