#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E193：obs ingest 并发写库测试（加锁/事务前后同一套判据）。

判据（全部要过）：
1. **行数**：并发 N 写者导入同一 run 后，spans/links/events 行数与单写者基线**逐项相等**；
2. **无重复**：`obs_spans` 主键不存在重复（`GROUP BY span_id HAVING COUNT(*)>1` = 0）；
3. **内容哈希**：spans/links/events 三段规范化行内容的 sha256 与单写者基线**完全相同**
   （这是"哈希链"口径：同一批证据重复摄取必须收敛到同一份事实）；
4. **完整性**：`PRAGMA integrity_check` = ok；
5. **无写冲突**：N 个写进程的 exit code 全 0，stderr 里没有 `database is locked`。

    python _wp2_e193/ingest_concurrency.py --run-dir runs/e2e/chk-mock-01 --writers 8
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "_wp2_e193" / "concurrency"
OUT_TXT = ROOT / "_wp2_e193" / "concurrency.txt"

_SPAN_SQL = (
    "SELECT span_id,trace_id,parent_span_id,name,kind,start_ns,end_ns,status,task_id,"
    "tenant_id,revision,attrs_json,source_refs_json,seq_in_source FROM obs_spans"
    " ORDER BY span_id"
)
_LINK_SQL = (
    "SELECT trace_id,gateway_call_id,dsh_session_id,dsh_call_id,args_digest,join_kind,"
    "join_method,evidence_json FROM obs_links ORDER BY trace_id,gateway_call_id"
)
_EVENT_SQL = "SELECT id,trace_id,ts,name,payload_json FROM obs_events ORDER BY id"
_METRIC_SQL = "SELECT name,value,labels_json FROM obs_metrics ORDER BY name,value"


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + str(ROOT)
    return env


def run_ingest(db: Path, report: Path, run_dir: Path, run_id: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "obs.ingest",
            "--run-dir",
            str(run_dir),
            "--db",
            str(db),
            "--report",
            str(report),
            "--run-id",
            run_id,
        ],
        cwd=str(ROOT),
        env=_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def digest(db: Path) -> dict[str, str]:
    with sqlite3.connect(str(db)) as conn:
        out: dict[str, str] = {}
        for name, sql in (
            ("spans", _SPAN_SQL),
            ("links", _LINK_SQL),
            ("events", _EVENT_SQL),
            ("metrics", _METRIC_SQL),
        ):
            rows = conn.execute(sql).fetchall()
            payload = "\n".join(
                "\x1f".join("" if v is None else str(v) for v in row) for row in rows
            )
            out[name] = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
        return out


def counts(db: Path) -> dict[str, int]:
    with sqlite3.connect(str(db)) as conn:
        return {
            table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in ("obs_spans", "obs_links", "obs_events", "obs_metrics")
        }


def duplicates(db: Path) -> int:
    with sqlite3.connect(str(db)) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM (SELECT span_id FROM obs_spans GROUP BY span_id HAVING COUNT(*)>1)"
        ).fetchone()
        return int(row[0])


def integrity(db: Path) -> str:
    with sqlite3.connect(str(db)) as conn:
        return str(conn.execute("PRAGMA integrity_check").fetchone()[0])


def lock_errors(stderr: str) -> int:
    return sum(
        1
        for line in stderr.splitlines()
        if "database is locked" in line or "database table is locked" in line
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", default="runs/e2e/chk-mock-01")
    ap.add_argument("--writers", type=int, default=8)
    ap.add_argument("--run-id", default="")
    args = ap.parse_args(argv)

    run_dir = (ROOT / args.run_dir).resolve()
    if not run_dir.is_dir():
        raise SystemExit(f"run dir not found: {run_dir}")
    run_id = args.run_id or run_dir.name
    if WORK.exists():
        shutil.rmtree(WORK)
    (WORK / "reports").mkdir(parents=True)

    # ---- 基线：1 写者 ----
    single_db = WORK / "single.db"
    t0 = time.time()
    single = run_ingest(single_db, WORK / "reports" / "single.json", run_dir, run_id)
    single_elapsed = round(time.time() - t0, 2)
    base_counts = counts(single_db) if single_db.is_file() else {}
    base_digest = digest(single_db) if single_db.is_file() else {}
    base_integrity = integrity(single_db) if single_db.is_file() else "missing"

    # ---- 并发：N 写者写同一个新库 ----
    multi_db = WORK / "concurrent.db"
    procs: list[tuple[subprocess.Popen[str], Path]] = []
    t1 = time.time()
    for index in range(int(args.writers)):
        report = WORK / "reports" / f"w{index}.json"
        procs.append(
            (
                subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "obs.ingest",
                        "--run-dir",
                        str(run_dir),
                        "--db",
                        str(multi_db),
                        "--report",
                        str(report),
                        "--run-id",
                        run_id,
                    ],
                    cwd=str(ROOT),
                    env=_env(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                ),
                report,
            )
        )
    results: list[tuple[int, str, str]] = []
    for proc, _report in procs:
        out, err = proc.communicate()
        results.append((proc.returncode, out or "", err or ""))
    multi_elapsed = round(time.time() - t1, 2)
    multi_counts = counts(multi_db) if multi_db.is_file() else {}
    multi_digest = digest(multi_db) if multi_db.is_file() else {}
    multi_integrity = integrity(multi_db) if multi_db.is_file() else "missing"
    total_locks = sum(lock_errors(err) for _code, _out, err in results)
    nonzero = [code for code, _out, _err in results if code != 0]

    checks = {
        "counts_equal": base_counts == multi_counts,
        "digest_equal": base_digest == multi_digest,
        "no_duplicate_span": duplicates(multi_db) == 0 if multi_db.is_file() else False,
        "integrity_ok": multi_integrity == "ok",
        "writers_ok": not nonzero,
        "no_lock_error": total_locks == 0,
        "single_writer_ok": single.returncode == 0,
    }
    ok = all(checks.values())

    lines: list[str] = []
    lines.append("# E193 obs ingest 并发写库（同一 run 重复摄取收敛）")
    lines.append("")
    lines.append(f"run_dir = {run_dir.relative_to(ROOT)}  run_id = {run_id}")
    lines.append(f"writers = {args.writers}   重复摄取次数 = {args.writers}x（每个写者跑完整 ingest）")
    lines.append("")
    lines.append("| 场景 | 写者 | 耗时 s | obs_spans | obs_links | obs_events | obs_metrics | integrity_check | 重复 span | 锁错误行 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|---:|---:|")
    lines.append(
        f"| 单写者基线 | 1 | {single_elapsed} | {base_counts.get('obs_spans')} | "
        f"{base_counts.get('obs_links')} | {base_counts.get('obs_events')} | "
        f"{base_counts.get('obs_metrics')} | {base_integrity} | 0 | 0 |"
    )
    lines.append(
        f"| 并发写入 | {args.writers} | {multi_elapsed} | {multi_counts.get('obs_spans')} | "
        f"{multi_counts.get('obs_links')} | {multi_counts.get('obs_events')} | "
        f"{multi_counts.get('obs_metrics')} | {multi_integrity} | "
        f"{duplicates(multi_db) if multi_db.is_file() else 'n/a'} | {total_locks} |"
    )
    lines.append("")
    lines.append("## 判据")
    lines.append("")
    lines.append("| 判据 | 基线 | 并发 | 结论 |")
    lines.append("|---|---|---|---|")
    lines.append(f"| 行数逐项相等 | {base_counts} | {multi_counts} | {'PASS' if checks['counts_equal'] else 'FAIL'} |")
    lines.append(f"| 内容哈希（spans/links/events/metrics） | {base_digest} | {multi_digest} | {'PASS' if checks['digest_equal'] else 'FAIL'} |")
    lines.append(f"| 无重复 span_id | 0 | {duplicates(multi_db) if multi_db.is_file() else 'n/a'} | {'PASS' if checks['no_duplicate_span'] else 'FAIL'} |")
    lines.append(f"| integrity_check | {base_integrity} | {multi_integrity} | {'PASS' if checks['integrity_ok'] else 'FAIL'} |")
    lines.append(f"| 写者退出码全 0 | - | nonzero={nonzero} | {'PASS' if checks['writers_ok'] else 'FAIL'} |")
    lines.append(f"| stderr 无 database is locked | - | {total_locks} 行 | {'PASS' if checks['no_lock_error'] else 'FAIL'} |")
    lines.append("")
    lines.append(f"**总判定：{'PASS' if ok else 'FAIL'}**")
    lines.append("")
    if nonzero:
        lines.append("## 失败写者 stderr（尾 40 行）")
        for code, _out, err in results:
            if code != 0:
                lines.append(f"```\nexit={code}\n{err[-2000:]}\n```")
    text = "\n".join(lines) + "\n"
    OUT_TXT.write_text(text, encoding="utf-8")
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
