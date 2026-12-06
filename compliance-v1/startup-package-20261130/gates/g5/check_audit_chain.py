#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""审计链复核：确认 obs 侧的脱敏改动**没有**碰过审计链（`verify_chain()` 仍为 True）。

G5 的硬约束之一："不许破坏审计链"。obs 与审计链是两套存储
（obs 是 `obs/*.db`，审计链是 `runtime/audit.jsonl` + `review_audit.jsonl`），
本脚本就是用来**证明**这条边界的：给定 run 目录，逐条链跑一次 `verify_chain()`。

用法：

    python gates/g5/check_audit_chain.py harness-v1/runs/e2e/d3-final-check
    python gates/g5/check_audit_chain.py --harness-root harness-v1 <run-dir> [<run-dir> ...]

退出码：全部 True → 0；有任何 False/异常 → 1。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _find_harness_root() -> Path:
    for parent in HERE.parents:
        candidate = parent / "harness-v1"
        if (candidate / "src" / "gov_harness" / "audit.py").is_file():
            return candidate
    return HERE / "harness-v1"


def check(run_dir: Path, harness_root: Path) -> list[tuple[str, str, tuple[bool, int | None]]]:
    for path in (str(harness_root), str(harness_root / "src")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from gov_harness.audit import AuditLog  # noqa: WPS433
    from review.audit import ReviewAudit  # noqa: WPS433

    def clock():
        return datetime.now(timezone.utc)

    candidates = [
        (AuditLog, run_dir / "runtime" / "audit.jsonl"),
        (ReviewAudit, run_dir / "runtime" / "review_audit.jsonl"),
        (AuditLog, run_dir / "audit.jsonl"),
        (ReviewAudit, run_dir / "review_audit.jsonl"),
    ]
    results: list[tuple[str, str, tuple[bool, int | None]]] = []
    for cls, path in candidates:
        if not path.is_file():
            continue
        results.append(_verify(cls, path, clock))
    # 顶层 `audit.ndjson` 是**导出视图**：control + review 两链交错、`seq` 用全局序号，
    # 因此**不能**当单链喂给 verify_chain（必然 "broken at seq=1"）。
    # 这里不伪造链，只做一致性核对：合并视图里的 hash 是否被 runtime 两条链全覆盖。
    merged = run_dir / "audit.ndjson"
    if merged.is_file():
        results.extend(_crosscheck_export(merged, run_dir / "runtime"))
    return results


def _hashes(path: Path) -> set[str]:
    import json

    out: set[str] = set()
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("hash"):
            out.add(str(row["hash"]))
    return out


def _crosscheck_export(merged: Path, runtime: Path) -> list[tuple[str, str, tuple[bool, int | None]]]:
    export = _hashes(merged)
    source = _hashes(runtime / "audit.jsonl") | _hashes(runtime / "review_audit.jsonl")
    missing = export - source
    ok = not missing and bool(export)
    print(
        f"  [导出视图] {merged.name}: rows_hash={len(export)} "
        f"runtime_hash={len(source)} 未被 runtime 覆盖={len(missing)}（不参与 verify_chain）"
    )
    return [("ExportView", f"{merged.name}#hash-crosscheck", (ok, None))]



def _verify(cls, path: Path, clock) -> tuple[str, str, tuple[bool, int | None]]:
    try:
        verdict = cls(path, clock=clock).verify_chain()
    except Exception as exc:  # noqa: BLE001
        print(f"[g5-chain] {cls.__name__} {path} -> EXCEPTION {exc}", file=sys.stderr)
        return (cls.__name__, str(path), (False, None))
    return (cls.__name__, str(path), verdict)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="审计链 verify_chain 复核（G5 硬约束）")
    parser.add_argument("run_dirs", nargs="+", help="run 目录（含 runtime/audit.jsonl 等）")
    parser.add_argument("--harness-root", default=str(_find_harness_root()))
    args = parser.parse_args(argv)
    harness_root = Path(args.harness_root).resolve()

    bad = 0
    total = 0
    for value in args.run_dirs:
        run_dir = Path(value)
        if not run_dir.is_dir():
            print(f"[g5-chain] 目录不存在: {run_dir}", file=sys.stderr)
            bad += 1
            continue
        print(f"## {run_dir}")
        for cls_name, path, (ok, bad_seq) in check(run_dir, harness_root):
            total += 1
            bad += 0 if ok else 1
            extra = "" if bidx_ok(ok, bad_seq) else f"（首个坏行 seq={bad_seq}）"
            print(f"  {cls_name:12s} {Path(path).name:20s} verify_chain={ok}{extra}")
    print(f"[g5-chain] 共 {total} 条链，失败 {bad} 条")
    return 0 if bad == 0 and total else 1


def bidx_ok(ok: bool, bad_seq: int | None) -> bool:
    return ok or bad_seq is None


if __name__ == "__main__":
    raise SystemExit(main())
