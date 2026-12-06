"""B2B 证据汇总：把 5 轮 e2e 的关键事实抽成一张表 + 一个 JSON。

只读：扫描 `runs/e2e/<日期>/<run-id>/`（summary.json、dsh/*/events.jsonl、
mcp-links.ndjson、final/*.md），不改任何 run 目录。

用法：
    python _wp13_b2b/summarize_e2e.py --root runs/e2e/b2b-20261201
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

PHONE_RE = re.compile(r"(?:\b1[3-9]\d{9}\b|\b0\d{2,3}-\d{7,8}\b|\b\d{3,4}-\d{7,8}\b)")
DOC_NO_RE = re.compile(r"(?:〔\d{4}〕|\[\d{4}\]|［\d{4}］)\s*\d+\s*号")
TASK_ID_RE = re.compile(r"task-\d+")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows


def _tool_sequence(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """会话里的工具调用序列（名字 + 结果状态 + ok/错误码）。"""
    names: dict[str, str] = {}
    seq: list[dict[str, Any]] = []
    for event in events:
        kind = str(event.get("type") or "")
        if kind == "tool_call":
            call_id = str(event.get("callId") or "")
            tool = str(event.get("tool") or "")
            names[call_id] = tool
            row: dict[str, Any] = {"tool": tool, "call_id": call_id, "status": None, "error": None}
            if tool == "skill":
                payload = event.get("input")
                if isinstance(payload, str):
                    try:
                        payload = json.loads(payload)
                    except json.JSONDecodeError:
                        payload = {}
                if isinstance(payload, dict):
                    row["skill_name"] = payload.get("name")
            seq.append(row)
        elif kind == "tool_result":
            call_id = str(event.get("callId") or "")
            tool = names.get(call_id, "")
            status = event.get("status")
            error = None
            payload = event.get("result")
            text = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload
            if "state_conflict" in text or '"status": 409' in text or '"status":409' in text:
                error = "state_conflict(409)"
            message = None
            if error:
                match = re.search(r'"message":\s*"([^"]{0,240})"', text)
                if match:
                    message = match.group(1)
            for row in reversed(seq):
                if row["call_id"] == call_id:
                    row["status"] = status
                    row["error"] = error
                    if message:
                        row["error_message"] = message
                    break
            if not any(row["call_id"] == call_id for row in seq):
                seq.append(
                    {
                        "tool": tool,
                        "call_id": call_id,
                        "status": status,
                        "error": error,
                        "error_message": message,
                    }
                )
    return seq


def _shrink(name: str) -> str:
    return (
        name.replace("mcp__business__biz_", "biz.")
        .replace("ask_user_question", "ask")
        .replace("mcp__business__", "mcp.")
    )


def _sha256(text: str) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _final_checks(run_dir: Path, inputs: dict[str, str]) -> dict[str, Any]:
    """final 产物里的电话/文号核对：只核对"是否来自输入"，不做全量数字审计。"""
    out: dict[str, Any] = {"files": {}, "fabricated_phone": [], "fabricated_doc_no": []}
    final_dir = run_dir / "final"
    if not final_dir.is_dir():
        return out
    for path in sorted(final_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        scenario = path.name.split("-", 1)[0]
        allowed_text = inputs.get(scenario, "") + inputs.get("ALL", "")
        phones = sorted(set(PHONE_RE.findall(text)))
        doc_nos = sorted(set(DOC_NO_RE.findall(text)))
        bad_phones = [p for p in phones if p not in allowed_text]
        bad_docs = [d for d in doc_nos if d not in allowed_text]
        out["files"][path.name] = {
            "chars": len(text),
            "sha256": _sha256(text),
            "head": text.strip().splitlines()[0][:120] if text.strip() else "",
            "phones": phones,
            "doc_numbers": doc_nos,
            "fabricated_phone": bad_phones,
            "fabricated_doc_no": bad_docs,
        }
        out["fabricated_phone"].extend(bad_phones)
        out["fabricated_doc_no"].extend(bad_docs)
    return out


def summarize_run(run_dir: Path, fixtures: dict[str, str]) -> dict[str, Any]:
    summary_path = run_dir / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    assertions = summary.get("assertions") or []
    dsh = summary.get("dsh") or {}
    sessions = dsh.get("sessions") or []

    per_session: list[dict[str, Any]] = []
    skill_calls: list[dict[str, Any]] = []
    for session in sessions:
        label = str(session.get("run_label") or "")
        events_path = run_dir / "dsh" / label / "events.jsonl"
        events = _read_jsonl(events_path)
        seq = _tool_sequence(events)
        names = [_shrink(row["tool"]) for row in seq]
        for row in seq:
            if row["tool"] == "skill":
                skill_calls.append(
                    {"session": label, "name": row.get("skill_name"), "status": row["status"]}
                )
        per_session.append(
            {
                "label": label,
                "stage": session.get("stage"),
                "scenario": session.get("scenario"),
                "task_id": session.get("task_id"),
                "exit_code": session.get("exit_code"),
                "timed_out": session.get("timed_out"),
                "tool_calls": session.get("tool_calls"),
                "events": session.get("events"),
                "elapsed_s": session.get("elapsed_s"),
                "tools": names,
                "has_skill": "skill" in names,
                "conflicts_409": [row for row in seq if row.get("error")],
            }
        )

    links = _read_jsonl(run_dir / "mcp-links.ndjson")
    conflicts_409 = [
        {"tool": row.get("tool"), "http_status": row.get("http_status")}
        for row in links
        if int(row.get("http_status") or 0) == 409
    ]

    s2_sources: dict[str, Any] = {}
    for item in assertions:
        if item.get("id") == 1:
            for name, row in ((item.get("detail") or {}).get("per_scenario") or {}).items():
                s2_sources[name] = {
                    "revised_revisions": row.get("revised_revisions"),
                    "approve_revisions": row.get("approve_revisions"),
                    "final_revision": row.get("final_revision"),
                }

    return {
        "run_id": summary.get("run_id") or run_dir.name,
        "result": summary.get("result"),
        "engine": summary.get("engine"),
        "mock": summary.get("mock"),
        "elapsed_s": summary.get("duration_s") or summary.get("elapsed_s"),
        "assertions": [
            {"id": item.get("id"), "name": item.get("name"), "ok": item.get("ok")}
            for item in assertions
        ],
        "assertions_ok": bool(assertions) and all(bool(item.get("ok")) for item in assertions),
        "sessions_total": len(sessions),
        "tool_calls_total": dsh.get("tool_calls_total"),
        "skill_calls": skill_calls,
        "sessions_with_skill": sum(1 for row in per_session if row["has_skill"]),
        "conflicts_409": conflicts_409,
        "revision_sources": s2_sources,
        "sessions": per_session,
        "final_checks": _final_checks(run_dir, fixtures),
    }


def _fixture_texts() -> dict[str, str]:
    fixtures_dir = ROOT / "scenarios" / "e2e" / "fixtures"
    out: dict[str, str] = {}
    all_text: list[str] = []
    for key in ("S1", "S2", "S3"):
        path = fixtures_dir / f"{key.lower()}_demo.json"
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            out[key] = text
            all_text.append(text)
    out["ALL"] = "\n".join(all_text)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="B2B e2e 证据汇总")
    parser.add_argument("--root", default=str(ROOT / "runs" / "e2e" / "b2b-20261201"))
    parser.add_argument("--out", default=str(ROOT / "_wp13_b2b" / "e2e-summary.json"))
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    fixtures = _fixture_texts()
    runs = [summarize_run(path, fixtures) for path in sorted(root.iterdir()) if path.is_dir()]
    payload = {"root": str(root), "runs": runs}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    def _cell(value: Any) -> str:
        return str(value).replace("|", "/")

    lines = [
        "| run_id | result | 断言 | 耗时 s | 会话 | 工具 | skill 会话 | 409 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for run in runs:
        ok = sum(1 for item in run["assertions"] if item["ok"])
        assertion_cell = f"{ok}/{len(run['assertions'])}" if run["assertions"] else "—（未跑到断言）"
        lines.append(
            "| "
            + " | ".join(
                [
                    _cell(run["run_id"]),
                    _cell(run["result"]),
                    assertion_cell,
                    _cell(run["elapsed_s"]),
                    _cell(run["sessions_total"]),
                    _cell(run["tool_calls_total"]),
                    f"{run['sessions_with_skill']}/{run['sessions_total']}",
                    _cell(len(run["conflicts_409"])),
                ]
            )
            + " |"
        )
    table = "\n".join(lines)
    (ROOT / "_wp13_b2b" / "e2e-table.md").write_text(table + "\n", encoding="utf-8")

    seq_lines = ["# B2B e2e 工具序列（按会话，`>` 表示先后）", ""]
    for run in runs:
        seq_lines.append(
            f"## {run['run_id']}（{run['result']}，{run['elapsed_s']} s，"
            f"{run['sessions_total']} 会话，{run['tool_calls_total']} 次工具调用）"
        )
        seq_lines.append("")
        for session in run["sessions"]:
            tools = " > ".join(session["tools"]) if session["tools"] else "(无工具调用)"
            seq_lines.append(
                f"- `{session['label']}`（{session.get('stage')}/{session.get('task_id')}，"
                f"exit={session.get('exit_code')}，{session.get('tool_calls')} 次）：{tools}"
            )
            conflicts = session.get("conflicts_409") or []
            if conflicts:
                seq_lines.append(
                    "  - 409：" + json.dumps(conflicts, ensure_ascii=False)
                )
        seq_lines.append("")
    (ROOT / "_wp13_b2b" / "e2e-tool-sequences.md").write_text(
        "\n".join(seq_lines) + "\n", encoding="utf-8"
    )
    print(table)
    print(f"[b2b-summary] wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
