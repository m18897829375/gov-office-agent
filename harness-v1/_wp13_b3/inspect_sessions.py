"""只读汇总 `_wp13_b3/web-run/dsh/*/meta.json` → 会话证据 JSON（B3 验收用）。

用法：python _wp13_b3/inspect_sessions.py [run_root]
输出：`<run_root>/../b3-sessions.json`（只读，不改任何 run 产物）。
"""

from __future__ import annotations

import json
import pathlib
import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    run_root = pathlib.Path(args[0] if args else "_wp13_b3/web-run")
    base = run_root / "dsh"
    items: list[dict] = []
    if base.is_dir():
        for meta_path in sorted(base.glob("*/meta.json")):
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            dsh = meta.get("_dsh") or {}
            events_path = pathlib.Path(meta.get("events_path") or "") if meta.get("events_path") else None
            event_types: dict[str, int] = {}
            tool_sequence: list[str] = []
            if events_path and events_path.is_file():
                for line in events_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not line.strip():
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    kind = str(event.get("type") or "")
                    event_types[kind] = event_types.get(kind, 0) + 1
                    if kind == "tool_call":
                        tool_sequence.append(str(event.get("tool") or ""))
            items.append(
                {
                    "label": meta_path.parent.name,
                    "session_id": meta.get("session_id"),
                    "business_task_id": meta.get("business_task_id"),
                    "dsh_call_id": dsh.get("call_id"),
                    "stage": meta.get("stage"),
                    "target_revision": meta.get("target_revision"),
                    "scenario": meta.get("scenario"),
                    "profile": meta.get("profile"),
                    "elapsed_s": meta.get("elapsed_s"),
                    "tool_calls": meta.get("tool_calls"),
                    "exit_code": meta.get("exit_code"),
                    "timed_out": meta.get("timed_out"),
                    "launch_error": meta.get("launch_error"),
                    "instruction": meta.get("instruction"),
                    "material_doc_ids": meta.get("material_doc_ids"),
                    "event_types": event_types,
                    "tool_sequence": tool_sequence,
                    "prompt_sha256": meta.get("prompt_sha256"),
                    "started_at": meta.get("started_at"),
                    "stderr_bytes": meta.get("stderr_bytes"),
                }
            )
    out = run_root.parent / "b3-sessions.json"
    out.write_text(
        json.dumps(
            {"run_root": str(run_root), "sessions": items, "total": len(items)},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"out": str(out), "total": len(items)}, ensure_ascii=False))
    for item in items:
        print(
            item["label"],
            item["dsh_call_id"],
            item["stage"],
            f"r{item['target_revision']}",
            "exit", item["exit_code"],
            "tools", item["tool_calls"],
            "instr", item["instruction"],
            "materials", item["material_doc_ids"],
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
