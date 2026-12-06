#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G5 日志抽样：从 obs 日志库按**可复现**方法抽 N 条，逐条判「正文？PII？」。

复现方式（三件事同时固定，结果就一定一样）：

1. `--seed`：采样种子（本报告用 `g5-20261130`）；
2. 每条记录的**稳定主键**：`db 文件相对名 + 表名 + 主键/行号`；
3. 排序键：`sha256(f"{seed}|{record_key}")` 的十六进制值**升序**取前 N 条。

   这么做而不是 `random.sample()`，是因为抽样过程不依赖 Python 版本、机器、
   也不依赖“读库顺序”——审计员换台机器重跑，得到的是同一批 100 条。

判定口径（写死在代码里，报告里同步一份）：

- **正文 = 文档/模型输出/提示词原文**：字符串 ≥ 40 字符，且（含换行 或 CJK ≥ 20），
  或落在 `CONTENT_KEYS`（`content/text/body/draft_md/prompt/result_preview/...`）且 ≥ 40 字符。
  **不**把 ≤40 字的流程备注（`reason_text`）、摘要、路径、枚举当正文。
- **PII**：与 `obs/pii.py` **同一套规则**（身份证/手机/固话/邮箱/API key），
  外加键名判定（`姓名/联系人/电话/email/...` 键非空即算）。
- 证据列**不回显原文**：正文只给"字段路径 + 字符数 + sha256 前 12 位"，
  PII 只给"规则名×次数 + 字段路径"。这样报告本身也不含正文、不含 PII。

用法：

    python gates/g5/sample_logs.py --db harness-v1/obs/obs.db --db harness-v1/obs/obs-dsh.db \
        --n 100 --seed g5-20261130 --label legacy --out-dir gates/g5/out
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

HERE = Path(__file__).resolve().parent


def _find_harness_root() -> Path:
    """向上找 `harness-v1/`（本脚本在包内或工作区根都能跑，不写死相对层级）。"""
    for parent in HERE.parents:
        candidate = parent / "harness-v1"
        if (candidate / "obs" / "pii.py").is_file():
            return candidate
    return HERE.parents[3] / "harness-v1" if len(HERE.parents) > 3 else HERE / "harness-v1"


DEFAULT_HARNESS_ROOT = _find_harness_root()

#: 采样种子（写进报告；换种子就是换一批样本，审计员可指定）
DEFAULT_SEED = "g5-20261130"

#: 一次抽多少条（门禁原文：抽查 100 条）
DEFAULT_N = 100

#: 「这条字段本身就是内容」的键名（大小写不敏感，后缀匹配）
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
DIGEST_PREFIX = re.compile(r"^(sha256:|<json|<text|artifacts/|/v1/)")


@dataclass
class Record:
    db: str
    table: str
    record_id: str
    kind: str
    name: str
    task_id: str
    fields: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.db}|{self.table}|{self.record_id}"

    def rank(self, seed: str) -> str:
        return hashlib.sha256(f"{seed}|{self.key}".encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 读库
# ---------------------------------------------------------------------------


def _flatten(obj: Any, prefix: str = "", depth: int = 0) -> dict[str, Any]:
    """把嵌套 dict/list 展平成 `a.b[].c` 形态的路径表（只到 4 层，够用且可控）。"""
    out: dict[str, Any] = {}
    if depth > 4:
        out[prefix or "$"] = obj
        return out
    if isinstance(obj, Mapping):
        for key, value in obj.items():
            out.update(_flatten(value, f"{prefix}.{key}" if prefix else str(key), depth + 1))
    elif isinstance(obj, (list, tuple)):
        for index, value in enumerate(obj):
            out.update(_flatten(value, f"{prefix}[{index}]", depth + 1))
    else:
        out[prefix or "$"] = obj
    return out


def _loads(text: Any, fallback: Any) -> Any:
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return fallback
    return value


def read_records(dbs: Iterable[Path]) -> list[Record]:
    records: list[Record] = []
    for db in dbs:
        if not db.is_file():
            raise FileNotFoundError(f"日志库不存在: {db}")
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            tables = {
                row[0]
                for row in con.execute("select name from sqlite_master where type='table'")
            }
            if "obs_spans" in tables:
                for row in con.execute(
                    "select span_id, kind, name, task_id, status, attrs_json from obs_spans"
                ):
                    span_id, kind, name, task_id, status, attrs_json = row
                    fields = {
                        "kind": kind,
                        "name": name,
                        "task_id": task_id,
                        "status": status,
                    }
                    fields.update(_flatten(_loads(attrs_json, {}), "attrs"))
                    records.append(
                        Record(
                            db=db.name,
                            table="obs_spans",
                            record_id=str(span_id),
                            kind=str(kind or ""),
                            name=str(name or ""),
                            task_id=str(task_id or ""),
                            fields=fields,
                        )
                    )
            if "obs_events" in tables:
                for row in con.execute(
                    "select id, name, trace_id, payload_json from obs_events"
                ):
                    event_id, name, trace_id, payload_json = row
                    fields = {"name": name, "trace_id": trace_id}
                    fields.update(_flatten(_loads(payload_json, {}), "payload"))
                    records.append(
                        Record(
                            db=db.name,
                            table="obs_events",
                            record_id=str(event_id),
                            kind="event",
                            name=str(name or ""),
                            task_id=str(trace_id or ""),
                            fields=fields,
                        )
                    )
            if "obs_metrics" in tables:
                for row in con.execute(
                    "select rowid, name, value, labels_json from obs_metrics"
                ):
                    rowid, name, value, labels_json = row
                    fields = {"name": name, "value": value}
                    fields.update(_flatten(_loads(labels_json, {}), "labels"))
                    records.append(
                        Record(
                            db=db.name,
                            table="obs_metrics",
                            record_id=str(rowid),
                            kind="metric",
                            name=str(name or ""),
                            task_id="",
                            fields=fields,
                        )
                    )
            if "obs_links" in tables:
                for row in con.execute(
                    "select trace_id, gateway_call_id, join_kind, evidence_json from obs_links"
                ):
                    trace_id, gateway_call_id, join_kind, evidence_json = row
                    fields = {
                        "trace_id": trace_id,
                        "join_kind": join_kind,
                    }
                    fields.update(_flatten(_loads(evidence_json, {}), "evidence"))
                    records.append(
                        Record(
                            db=db.name,
                            table="obs_links",
                            record_id=str(gateway_call_id),
                            kind="link",
                            name=str(join_kind or ""),
                            task_id="",
                            fields=fields,
                        )
                    )
        finally:
            con.close()
    return records


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------


def _is_content_key(path: str) -> bool:
    leaf = path.rsplit(".", 1)[-1].split("[", 1)[0].lower()
    return any(leaf == key or leaf.endswith(f"_{key}") for key in CONTENT_KEYS)


def body_evidence(fields: Mapping[str, Any]) -> tuple[bool, str]:
    """正文判定。返回 (是否正文, 证据串——**不含原文**)。"""
    for path, value in fields.items():
        if not isinstance(value, str) or len(value) < 40:
            continue
        cjk = len(CJK.findall(value))
        hit = ("\n" in value) or cjk >= 20 or _is_content_key(path)
        if not hit:
            continue
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
        return True, f"{path}(chars={len(value)},cjk={cjk},sha256={digest})"
    return False, ""


def pii_evidence(record: Record) -> tuple[bool, str]:
    """PII 判定：与 `obs/pii.py` 同源规则 + 键名判定。证据串同样不含原文。

    键名判定**只作用于 JSON 字段**（`attrs./payload./evidence./labels.`）——
    span 的 `name` 列是"step/http/tool"这类**节点名**，不是人名，不能算 PII。
    """
    from obs.pii import MASK, pii_find, pii_key_is_sensitive

    parts: list[str] = []
    for path, value in record.fields.items():
        in_json = path.split(".", 1)[0] in ("attrs", "payload", "evidence", "labels")
        if isinstance(value, str):
            leaf = path.rsplit(".", 1)[-1].split("[", 1)[0]
            if in_json and pii_key_is_sensitive(leaf) and value and value != MASK:
                parts.append(f"key:{leaf}@{path}")
            for rule, count in pii_find(value).items():
                parts.append(f"{rule}x{count}@{path}")
        elif isinstance(value, Mapping):
            for name, count in pii_find(json.dumps(value, ensure_ascii=False)).items():
                parts.append(f"{name}x{count}@{path}")
    return bool(parts), "; ".join(parts)


def max_text_chars(fields: Mapping[str, Any]) -> int:
    return max((len(v) for v in fields.values() if isinstance(v, str)), default=0)


# ---------------------------------------------------------------------------
# 抽样
# ---------------------------------------------------------------------------


def sample(records: list[Record], *, n: int, seed: str) -> list[Record]:
    ordered = sorted(records, key=lambda rec: rec.rank(seed))
    return ordered[:n]


def _ts_range(dbs: Iterable[Path]) -> dict[str, Any]:
    """留存期实测：日志库里最早/最晚时间戳（只读，不改库）。"""
    lo: int | None = None
    hi: int | None = None
    for db in dbs:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            for sql in (
                "select min(start_ns), max(start_ns) from obs_spans",
                "select min(ts), max(ts) from obs_events",
                "select min(ts), max(ts) from obs_metrics",
            ):
                try:
                    row = con.execute(sql).fetchone()
                except sqlite3.Error:
                    continue
                if not row:
                    continue
                a, b = row
                for value in (a, b):
                    if value is None:
                        continue
                    candidate = int(value)
                    if candidate > 10**17:  # ns → s
                        candidate = candidate // 10**9
                    lo = candidate if lo is None else min(lo, candidate)
                    hi = candidate if hi is None else max(hi, candidate)
        finally:
            con.close()
    if lo is None or hi is None:
        return {"earliest": None, "latest": None, "days": None}
    earliest = datetime.fromtimestamp(lo, tz=timezone.utc)
    latest = datetime.fromtimestamp(hi, tz=timezone.utc)
    return {
        "earliest": earliest.isoformat(),
        "latest": latest.isoformat(),
        "days": round((latest - earliest).total_seconds() / 86400, 3),
    }


def run(args: argparse.Namespace) -> int:
    harness_root = Path(args.harness_root).resolve()
    if str(harness_root) not in sys.path:
        sys.path.insert(0, str(harness_root))

    dbs = [Path(p) for p in args.db]
    all_records = read_records(dbs)
    if not all_records:
        print("[g5] 日志库里没有任何记录", file=sys.stderr)
        return 2

    picked = sample(all_records, n=args.n, seed=args.seed)
    rows: list[dict[str, Any]] = []
    body_count = 0
    pii_count = 0
    for index, record in enumerate(picked, start=1):
        is_body, body_why = body_evidence(record.fields)
        is_pii, pii_why = pii_evidence(record)
        body_count += int(is_body)
        pii_count += int(is_pii)
        rows.append(
            {
                "seq": index,
                "db": record.db,
                "table": record.table,
                "record_id": record.record_id,
                "kind": record.kind,
                "name": record.name,
                "task_id": record.task_id,
                "fields": len(record.fields),
                "max_text_chars": max_text_chars(record.fields),
                "body": "是" if is_body else "否",
                "body_evidence": body_why,
                "pii": "是" if is_pii else "否",
                "pii_evidence": pii_why,
            }
        )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = args.label or "sample"
    csv_path = out_dir / f"g5-sample-{stamp}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    census = {
        "records_total": len(all_records),
        "records_by_table": _by_table(all_records),
        "body_total": sum(int(body_evidence(r.fields)[0]) for r in all_records),
        "pii_total": sum(int(pii_evidence(r)[0]) for r in all_records),
    }
    summary = {
        "gate": "G5",
        "seed": args.seed,
        "n_requested": args.n,
        "n_sampled": len(picked),
        "frames": [str(p) for p in dbs],
        "method": "sha256(seed|db|table|pk) 升序取前 N（见 sample_logs.py 文件头）",
        "sampled_at": datetime.now(timezone.utc).isoformat(),
        "result": {
            "body_in_sample": body_count,
            "pii_in_sample": pii_count,
            "body_ratio": round(body_count / len(picked), 4),
            "pii_ratio": round(pii_count / len(picked), 4),
        },
        "census": census,
        "retention_observed": _ts_range(dbs),
        "csv": str(csv_path),
    }
    json_path = out_dir / f"g5-sample-{stamp}.json"
    json_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print(f"[g5] frame={stamp} frames={len(dbs)} records={len(all_records)} sampled={len(picked)}")
    print(f"[g5] seed={args.seed} method=sha256-rank-asc")
    print(f"[g5] 正文={body_count}/{len(picked)}  PII={pii_count}/{len(picked)}")
    print(
        f"[g5] 全量普查: records={census['records_total']} "
        f"正文={census['body_total']} PII={census['pii_total']}"
    )
    ret = summary["retention_observed"]
    print(f"[g5] 留存实测: {ret['earliest']} → {ret['latest']} （{ret['days']} 天）")
    print(f"[g5] csv={csv_path}")
    print(f"[g5] json={json_path}")
    return 0 if body_count == 0 and pii_count == 0 else 1


def _by_table(records: list[Record]) -> dict[str, int]:
    out: dict[str, int] = {}
    for record in records:
        out[record.table] = out.get(record.table, 0) + 1
    return dict(sorted(out.items()))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sample_logs.py",
        description="G5 日志抽样：确定性抽样 + 正文/PII 逐条判定（只读日志库）",
    )
    parser.add_argument("--db", action="append", default=[], help="obs 日志库（可多次）")
    parser.add_argument("--n", type=int, default=DEFAULT_N, help=f"抽样条数（默认 {DEFAULT_N}）")
    parser.add_argument("--seed", default=DEFAULT_SEED, help=f"抽样种子（默认 {DEFAULT_SEED}）")
    parser.add_argument("--label", default="", help="输出文件后缀（如 legacy / gate）")
    parser.add_argument("--out-dir", default=str(HERE / "out"), help="输出目录")
    parser.add_argument(
        "--harness-root",
        default=str(DEFAULT_HARNESS_ROOT),
        help="harness-v1 路径（用于 import obs.pii）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.db:
        raise SystemExit("至少给一个 --db")
    if args.n <= 0:
        raise SystemExit("--n 必须为正整数")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
