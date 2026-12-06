#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""存量日志库的一次性清洗：把历史 `result_preview` 原文收敛成 `result_shape`。

**为什么需要这一步**：`obs/ingest.py` 在 2026-11-30 之前把 DSH `tool_result` 的
`str(result)[:200]` 直接写进 `obs_spans.attrs_json.result_preview`，
真实样本里带出了系统提示词、`answer_md`、`draft_md` 等正文
（`obs/obs-dsh.db` 里 1462 条 span 有 141 条命中）。代码修好只保证**新写入**干净，
存量库要靠这个脚本洗一遍；否则门禁抽查抽到的正是这些历史行。

幂等：第二次跑会报 `changed=0`。

用法（默认 dry-run，只统计不写）：

    # 1) 先复制成副本，别直接动线上库
    python gates/g5/scrub_legacy_db.py --db harness-v1/obs/obs.db --dry-run
    # 2) 对副本执行
    python gates/g5/scrub_legacy_db.py --db gates/g5/evidence/obs-gate.db --apply

`--apply` 只改 `attrs_json / payload_json / evidence_json / labels_json` 四个文本列，
**不动** `obs_spans` 的主键、时间戳、status，也不碰审计链（审计链在 `api/` 的
`audit.jsonl`，与 obs 库无关）。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent


def _find_harness_root() -> Path:
    for parent in HERE.parents:
        candidate = parent / "harness-v1"
        if (candidate / "obs" / "pii.py").is_file():
            return candidate
    return HERE / "harness-v1"


DEFAULT_HARNESS_ROOT = _find_harness_root()

#: 历史上的正文入口字段 → 清洗后改用的摘要字段名
CONTENT_FUNNELS: dict[str, str] = {
    "result_preview": "result_shape",
    "text": "text_shape",
    "content": "content_shape",
    "body": "body_shape",
}

TARGETS: tuple[tuple[str, str, str], ...] = (
    ("obs_spans", "span_id", "attrs_json"),
    ("obs_events", "id", "payload_json"),
    ("obs_links", "gateway_call_id", "evidence_json"),
    ("obs_metrics", "rowid", "labels_json"),
)


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def scrub_one(db: Path, *, apply: bool, harness_root: Path) -> dict[str, Any]:
    if str(harness_root) not in sys.path:
        sys.path.insert(0, str(harness_root))
    from obs.pii import describe_value, scrub_attrs

    con = sqlite3.connect(str(db))
    stats: dict[str, Any] = {"db": str(db), "apply": bool(apply), "tables": {}}
    try:
        for table, pk, column in TARGETS:
            try:
                rows = list(con.execute(f"select {pk}, {column} from {table}"))
            except sqlite3.Error:
                stats["tables"][table] = {"skipped": "no such table/column"}
                continue
            changed = 0
            funnel_hits = 0
            pii_hits = 0
            for row_id, raw in rows:
                if raw is None:
                    continue
                try:
                    obj = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(obj, dict):
                    continue
                new = dict(obj)
                for funnel, shape_key in CONTENT_FUNNELS.items():
                    if funnel in new:
                        value = new.pop(funnel)
                        if value is not None:
                            new[shape_key] = describe_value(value)
                            funnel_hits += 1
                cleaned, hits = scrub_attrs(new)
                pii_hits += sum(hits.values())
                text = _canonical(cleaned)
                if text != _canonical(obj):
                    changed += 1
                    if apply:
                        con.execute(
                            f"update {table} set {column} = ? where {pk} = ?", (text, row_id)
                        )
            stats["tables"][table] = {
                "rows": len(rows),
                "changed": changed,
                "content_funnels": funnel_hits,
                "pii_masked": pii_hits,
            }
        if apply:
            con.commit()
        else:
            con.rollback()
    finally:
        con.close()
    return stats


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scrub_legacy_db.py",
        description="存量 obs 日志库一次性清洗（result_preview 原文 → result_shape 摘要）",
    )
    parser.add_argument("--db", action="append", default=[], help="待清洗的 obs 库（可多次）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="真的写回（默认 dry-run）")
    mode.add_argument("--dry-run", action="store_true", help="只统计不写（默认行为）")
    parser.add_argument(
        "--harness-root", default=str(DEFAULT_HARNESS_ROOT), help="harness-v1 路径"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.db:
        raise SystemExit("至少给一个 --db")
    apply = bool(args.apply)
    harness_root = Path(args.harness_root).resolve()
    failed = False
    for value in args.db:
        db = Path(value)
        if not db.is_file():
            print(f"[g5-scrub] 不存在: {db}", file=sys.stderr)
            failed = True
            continue
        stats = scrub_one(db, apply=apply, harness_root=harness_root)
        print(f"[g5-scrub] {stats['db']} apply={stats['apply']}")
        for table, info in stats["tables"].items():
            print(f"  {table}: {info}")
    if not apply:
        print("[g5-scrub] dry-run：未写回。确认后用 --apply 对**副本**执行。")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
