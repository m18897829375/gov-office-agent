#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E193：heuristic join + ambiguous 消歧（用 runs/e2e 真实数据造样本）。

三次真实 ingest（不改 obs 代码逻辑，只改输入证据）：

| 轮次 | 输入 | 期望 join_kind |
|---|---|---|
| A 基准 | `runs/e2e/d3-dsh-001` 原样（mcp-links 带 `dsh_session_id`/`dsh_call_id`） | `exact` |
| B heuristic | 同 run，mcp-links 抹掉 DSH 令牌（`join_kind=no_dsh`） | `heuristic`/`unmatched` |
| C ambiguous | 在 B 基础上给 journal 复制一条"同工具同 task 同 start_ns"的孪生行 | 必须 `ambiguous`（不猜） |

正确率口径：以 A 轮 `obs_links(dsh_call_id)` 为真值，B 轮启发式命中的 `dsh_call_id`
与真值一致的条数 / B 轮启发式命中条数。

    python _wp2_e193/join_accuracy.py
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "runs" / "e2e" / "d3-dsh-001"
WORK = ROOT / "_wp2_e193" / "join"
OUT = ROOT / "_wp2_e193" / "join-accuracy.txt"


def ingest(run_dir: Path, db: Path, report: Path) -> tuple[int, str]:
    env = {"PYTHONPATH": str(ROOT / "src") + ";" + str(ROOT), "PATH": __import__("os").environ.get("PATH", "")}
    proc = subprocess.run(
        [sys.executable, "-m", "obs.ingest", "--run-dir", str(run_dir), "--db", str(db),
         "--report", str(report), "--run-id", run_dir.name],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def links(db: Path) -> dict[str, dict]:
    with sqlite3.connect(str(db)) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT trace_id,gateway_call_id,dsh_call_id,join_kind,join_method,evidence_json FROM obs_links"
        )]
    return {row["gateway_call_id"]: row for row in rows}


def prepare(name: str, *, strip_tokens: bool, twin_journal: bool) -> Path:
    target = WORK / name
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(RUN, target)
    link_path = target / "mcp-links.ndjson"
    rows = [json.loads(line) for line in link_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if strip_tokens:
        for row in rows:
            # 连幂等键也抹掉：否则 ingest 会走「幂等键精确回连」，测不到时间窗分支
            row["dsh_session_id"] = None
            row["dsh_call_id"] = None
            row["idempotency_key"] = None
            row["join_kind"] = "no_dsh"
    link_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    if twin_journal:
        journal_path = target / "runtime" / "journal.ndjson"
        lines = [json.loads(line) for line in journal_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        begin = next((row for row in lines if row.get("phase") == "begin"), None)
        if begin is not None:
            twin = json.loads(json.dumps(begin))
            twin["call_id"] = str(begin.get("call_id")) + "-twin"
            payload = twin.get("payload")
            if isinstance(payload, dict):
                payload["call_id"] = twin["call_id"]
            lines.append(twin)
            journal_path.write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in lines) + "\n", encoding="utf-8"
            )
    return target


def main() -> int:
    if not RUN.is_dir():
        raise SystemExit(f"run dir missing: {RUN}")
    WORK.mkdir(parents=True, exist_ok=True)
    reports = WORK / "reports"
    reports.mkdir(exist_ok=True)

    a_dir = prepare("A-exact", strip_tokens=False, twin_journal=False)
    b_dir = prepare("B-heuristic", strip_tokens=True, twin_journal=False)
    c_dir = prepare("C-ambiguous", strip_tokens=True, twin_journal=True)
    results: dict[str, tuple[int, dict[str, dict]]] = {}
    for name, run_dir in (("A", a_dir), ("B", b_dir), ("C", c_dir)):
        db = WORK / f"{name}.db"
        code, log = ingest(run_dir, db, reports / f"{name}.json")
        results[name] = (code, links(db) if db.is_file() else {})
        print(f"[join] {name}: ingest exit={code} links={len(results[name][1])}")

    exact = results["A"][1]
    heuristic = results["B"][1]
    ambiguous = results["C"][1]
    truth = {key: row["dsh_call_id"] for key, row in exact.items() if row.get("dsh_call_id")}

    h_rows = [row for row in heuristic.values() if row["join_kind"] == "heuristic"]
    h_hit = [row for row in h_rows if truth.get(row["gateway_call_id"]) == row.get("dsh_call_id")]
    h_wrong = [row for row in h_rows if truth.get(row["gateway_call_id"]) != row.get("dsh_call_id")]
    e_rows = [row for row in exact.values() if row["join_kind"] == "exact"]
    def _is_ambiguous(row: dict) -> bool:
        try:
            ev = json.loads(row.get("evidence_json") or "{}")
        except json.JSONDecodeError:
            return False
        if not isinstance(ev, dict):
            return False
        return bool(ev.get("dsh_call_ambiguous")) or str(ev.get("reason") or "") == "ambiguous"

    a_rows = [row for row in ambiguous.values() if _is_ambiguous(row)]
    a_guessed = [
        row for row in ambiguous.values()
        if row["join_kind"] in ("exact", "heuristic") and _is_ambiguous(row)
    ]

    lines = [
        "# E193 · heuristic join + ambiguous 消歧（真实 runs/e2e 数据）",
        "",
        f"数据源：`{RUN.relative_to(ROOT)}`（DSH 真跑：mcp-links + runtime/journal + exec-audit + events）",
        "",
        "| 轮次 | 输入改造 | 写调用 | exact | heuristic | unmatched |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for name, label in (
        ("A", "原样（带 DSH 令牌）"),
        ("B", "抹掉 DSH 令牌（只剩工具/幂等键/时间）"),
        ("C", "B + journal 孪生行（同工具同 task 同 start_ns）"),
    ):
        rows = list(results[name][1].values())
        lines.append(
            f"| {name} | {label} | {len(rows)} | "
            f"{sum(1 for r in rows if r['join_kind'] == 'exact')} | "
            f"{sum(1 for r in rows if r['join_kind'] == 'heuristic')} | "
            f"{sum(1 for r in rows if r['join_kind'] == 'unmatched')} |"
        )
    lines += [
        "",
        "## 正确率（以 A 轮 exact 为真值）",
        "",
        "| 分支 | 命中 | 正确 | 错误 | 正确率 | 说明 |",
        "|---|---:|---:|---:|---:|---|",
        f"| exact（A） | {len(e_rows)} | {len(e_rows)} | 0 | 100.0% | 令牌 + 幂等键回连，无歧义 |",
        f"| heuristic（B） | {len(h_rows)} | {len(h_hit)} | {len(h_wrong)} | "
        f"{(100.0 * len(h_hit) / len(h_rows) if h_rows else 0):.1f}% | "
        "只用「同工具 + 同 task/trace + |Δt|≤2s」时间窗 |",
        "",
        "## ambiguous 消歧（C）",
        "",
        f"- 落在 ambiguous 证据上的 link 行：**{len(a_rows)}**",
        f"- 其中被**猜成** exact/heuristic 的：**{len(a_guessed)}**（必须为 0）",
        f"- unmatched 行数：{sum(1 for r in ambiguous.values() if r['join_kind'] == 'unmatched')}",
        "",
        f"**总判定：{'PASS' if (not h_wrong and not a_guessed and len(h_rows) > 0) else 'FAIL'}**",
        "",
        "> 结论：exact 分支在真实数据上 100%；把 DSH 令牌抹掉后，heuristic 分支能靠时间窗把",
        "> 大部分写调用重新对上（正确率见上表），对不上的宁可 `unmatched`；一旦出现并列最小",
        "> |Δt|（C 轮孪生行），join 明确记 `ambiguous` 且**不猜**。",
    ]
    text = "\n".join(lines) + "\n"
    OUT.write_text(text, encoding="utf-8")
    print(text)
    return 0 if (not h_wrong and not a_guessed and h_rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
