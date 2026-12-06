#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""留存期执行器（默认 dry-run）：按 `retention-policy.yaml` 删超过 180 天的日志行。

设计约束（都在代码里硬编码，不靠调用方自觉）：

1. **默认 dry-run**：不给 `--apply` 就只打印"会删多少行"，绝不写库；
2. **删前必须有归档 manifest**：`--apply` 时要求 `--manifest <path>` 存在且其
   `cutoff` 与本次一致，否则拒绝执行（防止"留着不留、删了没备份"）；
3. **只删日志表**：`obs_spans / obs_events / obs_metrics / obs_links`；
   不碰 run 目录里的原始证据文件（那是业务数据，见 policy 第二节）；
4. **删除动作自己留痕**：向 `obs_events` 写一条 `retention.purged`（内容只有
   计数与时间窗，不含任何正文/PII），保证"谁删了什么"可审。

用法：

    # 看会删多少（推荐每次先跑这个）
    python gates/g5/purge_expired.py --db harness-v1/obs/obs.db --days 180
    # 真删（需先有归档 manifest）
    python gates/g5/purge_expired.py --db ... --days 180 --apply --manifest <归档.json>
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _find_harness_root() -> Path:
    for parent in HERE.parents:
        candidate = parent / "harness-v1"
        if (candidate / "obs" / "store.py").is_file():
            return candidate
    return HERE / "harness-v1"


DEFAULT_HARNESS_ROOT = _find_harness_root()

#: 每张表的时间列（epoch ns / s 混合写入，统一在 Python 里换算）
TIME_COLUMNS: dict[str, str] = {
    "obs_spans": "start_ns",
    "obs_events": "ts",
    "obs_metrics": "ts",
}


def _to_seconds(value: Any) -> int | None:
    if value is None:
        return None
    number = int(value)
    return number // 10**9 if number > 10**17 else number


def _cutoff_seconds(days: int, now: int | None = None) -> int:
    base = int(now if now is not None else time.time())
    return base - days * 86400


def inspect(db: Path, cutoff: int) -> dict[str, Any]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        out: dict[str, Any] = {"db": str(db), "cutoff": cutoff, "tables": {}}
        for table, column in TIME_COLUMNS.items():
            try:
                rows = list(con.execute(f"select rowid, {column} from {table}"))
            except sqlite3.Error:
                out["tables"][table] = {"skipped": "no such table"}
                continue
            expired = [rowid for rowid, ts in rows if (_to_seconds(ts) or 0) and _to_seconds(ts) < cutoff]
            oldest = min((_to_seconds(ts) for _r, ts in rows if _to_seconds(ts)), default=None)
            newest = max((_to_seconds(ts) for _r, ts in rows if _to_seconds(ts)), default=None)
            out["tables"][table] = {
                "rows": len(rows),
                "expired": len(expired),
                "oldest": oldest,
                "newest": newest,
            }
        out["kept_days"] = _kept_days(out)
        return out
    finally:
        con.close()


def _kept_days(stats: dict[str, Any]) -> float | None:
    spans = stats["tables"].get("obs_spans") or {}
    oldest, newest = spans.get("oldest"), spans.get("newest")
    if not oldest or not newest:
        return None
    return round((newest - oldest) / 86400, 3)


def purge(db: Path, cutoff: int, *, manifest: Path, harness_root: Path) -> dict[str, Any]:
    if str(harness_root) not in sys.path:
        sys.path.insert(0, str(harness_root))
    from obs.store import ObsStore

    data = json.loads(manifest.read_text(encoding="utf-8"))
    if int(data.get("cutoff", -1)) != cutoff:
        raise SystemExit(
            f"归档 manifest 的 cutoff={data.get('cutoff')} 与本次 {cutoff} 不一致，拒绝删除"
        )
    stats = inspect(db, cutoff)
    deleted: dict[str, int] = {}
    con = sqlite3.connect(str(db))
    try:
        for table, column in TIME_COLUMNS.items():
            if table not in stats["tables"] or "rows" not in stats["tables"][table]:
                continue
            rows = con.execute(f"select rowid, {column} from {table}").fetchall()
            ids = [
                rowid
                for rowid, ts in rows
                if (_to_seconds(ts) or 0) and _to_seconds(ts) < cutoff
            ]
            if not ids:
                deleted[table] = 0
                continue
            marks = ",".join("?" * len(ids))
            con.execute(f"delete from {table} where rowid in ({marks})", ids)
            deleted[table] = len(ids)
        con.commit()
    finally:
        con.close()
    store = ObsStore(db)
    try:
        store.add_event(
            id=f"retention-purge-{cutoff}",
            trace_id="retention",
            ts=time.time_ns(),
            name="retention.purged",
            payload={
                "cutoff_epoch_s": cutoff,
                "manifest": str(manifest),
                "deleted": deleted,
            },
        )
    finally:
        store.close()
    return {"deleted": deleted, "cutoff": cutoff}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="purge_expired.py",
        description="留存期执行器：删除超过 N 天的日志行（默认 dry-run）",
    )
    parser.add_argument("--db", action="append", default=[], help="obs 日志库（可多次）")
    parser.add_argument("--days", type=int, default=180, help="留存天数（G5 要求 ≥180）")
    parser.add_argument("--now", type=int, default=None, help="覆盖当前时间（epoch s，便于复现）")
    parser.add_argument("--apply", action="store_true", help="真的删除（默认只统计）")
    parser.add_argument("--manifest", default="", help="归档 manifest 路径（--apply 时必填）")
    parser.add_argument("--harness-root", default=str(DEFAULT_HARNESS_ROOT))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.db:
        raise SystemExit("至少给一个 --db")
    if args.days < 1:
        raise SystemExit("--days 必须为正整数")
    cutoff = _cutoff_seconds(args.days, args.now)
    if args.apply and not args.manifest:
        raise SystemExit("--apply 必须配合 --manifest（先归档，再删除）")
    for value in args.db:
        db = Path(value)
        if not db.is_file():
            print(f"[g5-purge] 不存在: {db}", file=sys.stderr)
            return 1
        if args.apply:
            result = purge(db, cutoff, manifest=Path(args.manifest), harness_root=Path(args.harness_root))
            print(f"[g5-purge] {db} 已删除 {result['deleted']}（cutoff={cutoff}）")
        else:
            stats = inspect(db, cutoff)
            print(f"[g5-purge] {db} days={args.days} cutoff={cutoff} (dry-run)")
            for table, info in stats["tables"].items():
                print(f"  {table}: {info}")
            kept = stats.get("kept_days")
            verdict = "满足" if (kept or 0) >= args.days else "不满足"
            print(f"  库内跨度={kept} 天 → 与 {args.days} 天要求相比：{verdict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
