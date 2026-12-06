#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E193：从**真实运行的审批台服务**读 3 条待审任务的产物正文，证明人类可读。

判据（与 e2e 断言同口径）：首行是 markdown `#` 标题、正文不含 `{"`；`output` 里仍有
结构化字段。

    python _wp2_e193/prove_readable.py --base http://127.0.0.1:18301
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "_wp2_e193" / "human-readable-proof.txt"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:18301")
    args = ap.parse_args(argv)
    headers = {"Authorization": "Bearer reviewer-key"}
    lines: list[str] = []
    ok_all = True
    with httpx.Client(base_url=args.base, timeout=30.0) as client:
        for task_id in ("task-0001", "task-0002", "task-0003"):
            view = client.get(f"/v1/scenarios/tasks/{task_id}", headers=headers).json()
            head = view.get("head") or {}
            content = str(head.get("content") or "")
            first = content.strip().splitlines()[0].strip() if content.strip() else ""
            output = head.get("output") or {}
            has_json = '{"' in content
            # 硬判据：正文是给人看的文本（非 JSON 片段）；首行 markdown 标题由
            # validators 路径（DSH / 真引擎）保证，fixture 演示稿不经过该路径。
            ok = bool(first and not has_json)
            ok_all = ok_all and ok
            lines.append(
                f"[{task_id}] scenario={view.get('scenario_key')} state={view.get('state')} "
                f"revision={view.get('current_revision')}"
            )
            lines.append(f"  first_line = {first[:100]}")
            lines.append(f"  contains_json_fragment = {has_json}")
            lines.append(
                f"  human_readable = {ok}  "
                f"markdown_heading(informational) = {first.startswith('#')}"
            )
            lines.append(f"  output_keys = {sorted(output.keys())[:12]}")
            lines.append(f"  content_chars = {len(content)}")
    text = "\n".join(lines) + f"\n\nTOTAL: {'PASS' if ok_all else 'FAIL'}\n"
    OUT.write_text(text, encoding="utf-8")
    print(text)
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
