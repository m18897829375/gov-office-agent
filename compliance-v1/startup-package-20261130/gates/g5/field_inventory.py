#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字段清单导出：把 obs 日志库里**实际落盘**的每个字段键统计成 CSV（用于 G5 字段风险表）。

统计口径（每个键一行）：

- `count`：出现的记录数（不是值个数；一个记录一个键只记一次）
- `max_len`：该键最长值的字符数（**不导出值本身**，避免报告自带正文/PII）
- `cjk`：该键是否出现过中文
- `pii_rules`：`obs/pii.py` 在该键的值上命中的规则（`phonex1` 这种）
- `risk`：判定分类——`正文入口` / `PII键` / `自由文本` / `摘要与标识` / `路径`

用法：

    python gates/g5/field_inventory.py --db harness-v1/obs/obs.db --db harness-v1/obs/obs-dsh.db \
        --out gates/g5/out/g5-field-inventory.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent

CONTENT_KEYS: tuple[str, ...] = (
    "content",
    "text",
    "body",
    "draft_md",
    "answer_md",
    "minutes_md",
    "model_raw",
    "prompt",
    "prompts",
    "messages",
    "head",
    "quote",
    "result_preview",
    "output",
)

CJK = re.compile(r"[\u4e00-\u9fff]")

#: 表名 → 要展开的 JSON 列
JSON_COLUMNS: dict[str, str] = {
    "obs_spans": "attrs_json",
    "obs_events": "payload_json",
    "obs_links": "evidence_json",
    "obs_metrics": "labels_json",
}


def _find_harness_root() -> Path:
    for parent in HERE.parents:
        candidate = parent / "harness-v1"
        if (candidate / "obs" / "pii.py").is_file():
            return candidate
    return HERE / "harness-v1"


def _flatten(obj: Any, prefix: str = "", depth: int = 0) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if depth > 4:
        out[prefix or "$"] = obj
        return out
    if isinstance(obj, dict):
        for key, value in obj.items():
            out.update(_flatten(value, f"{prefix}.{key}" if prefix else str(key), depth + 1))
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            out.update(_flatten(value, f"{prefix}[]", depth + 1))
    else:
        out[prefix or "$"] = obj
    return out


def collect(dbs: list[Path], harness_root: Path) -> list[dict[str, Any]]:
    if str(harness_root) not in sys.path:
        sys.path.insert(0, str(harness_root))
    from obs.pii import pii_find, pii_key_is_sensitive

    stats: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(
        lambda: {"count": 0, "max_len": 0, "cjk": 0, "pii": defaultdict(int), "kinds": set()}
    )
    for db in dbs:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            for table, column in JSON_COLUMNS.items():
                try:
                    rows = list(con.execute(f"select {column} from {table}"))
                except sqlite3.Error:
                    continue
                for (raw,) in rows:
                    try:
                        obj = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(obj, dict):
                        continue
                    for path, value in _flatten(obj).items():
                        entry = stats[(db.name, table, path)]
                        entry["count"] += 1
                        if isinstance(value, str):
                            entry["max_len"] = max(entry["max_len"], len(value))
                            if CJK.search(value):
                                entry["cjk"] += 1
                            for rule, num in pii_find(value).items():
                                entry["pii"][rule] += num
                        entry["kinds"].add(type(value).__name__)
        finally:
            con.close()

    rows_out: list[dict[str, Any]] = []
    for (db_name, table, path), entry in sorted(stats.items()):
        leaf = path.rsplit(".", 1)[-1].split("[", 1)[0]
        is_content_key = any(leaf == key or leaf.endswith(f"_{key}") for key in CONTENT_KEYS)
        body_like = is_content_key and entry["max_len"] >= 40
        if body_like:
            risk = "正文入口"
        elif pii_key_is_sensitive(leaf) and entry["max_len"] > 0:
            risk = "PII键"
        elif entry["pii"]:
            risk = "含PII"
        elif entry["cjk"]:
            risk = "自由文本"
        elif leaf in ("path", "artifact", "artifact_path", "url"):
            risk = "路径"
        else:
            risk = "摘要与标识"
        rows_out.append(
            {
                "db": db_name,
                "table": table,
                "field": path,
                "count": entry["count"],
                "max_len": entry["max_len"],
                "cjk_values": entry["cjk"],
                "types": "/".join(sorted(entry["kinds"])),
                "pii_rules": ",".join(f"{k}x{v}" for k, v in sorted(entry["pii"].items())),
                "risk": risk,
            }
        )
    return rows_out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="obs 日志库字段清单导出（G5）")
    parser.add_argument("--db", action="append", default=[])
    parser.add_argument("--out", default=str(HERE / "out" / "g5-field-inventory.csv"))
    parser.add_argument("--harness-root", default=str(_find_harness_root()))
    args = parser.parse_args(argv)
    if not args.db:
        raise SystemExit("至少给一个 --db")
    rows = collect([Path(p) for p in args.db], Path(args.harness_root).resolve())
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        counts[row["risk"]] += 1
    print(f"[g5-fields] fields={len(rows)} out={out}")
    for risk, num in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {risk}: {num}")
    risky = [row for row in rows if row["risk"] in ("正文入口", "PII键", "含PII")]
    print(f"[g5-fields] 风险字段={len(risky)}")
    for row in risky:
        print(f"  !! {row['db']} {row['table']}.{row['field']} risk={row['risk']} max_len={row['max_len']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
