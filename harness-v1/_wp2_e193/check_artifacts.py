#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E193：检查 e2e 证据目录里 S1/S3 产物正文是否人类可读（首行 markdown 标题、不含 `{"`）。"""

from __future__ import annotations

import json
import pathlib

JSON_FRAGMENT = "{" + '"'


def main() -> int:
    root = sorted(pathlib.Path("runs/e2e/e193-mock3").iterdir(), key=lambda p: p.stat().st_mtime)[-1]
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    scenario_of = {
        str(view.get("task_id")): str(view.get("scenario"))
        for view in summary["tasks"].values()
    }
    arts = sorted((root / "runtime" / "artifacts").rglob("draft.md"))
    lines = [f"run = {root}", f"artifacts = {len(arts)} draft.md", ""]
    ok_all = True
    checked = 0
    for path in arts:
        task_id = path.relative_to(root).parts[2]
        scenario = scenario_of.get(task_id, "?")
        text = path.read_text(encoding="utf-8")
        first = text.strip().splitlines()[0].strip() if text.strip() else ""
        has_json = JSON_FRAGMENT in text
        # 口径：S1/S3 首行必须是 markdown 标题；S2 是公文（首行是公文标题，不是
        # markdown 标题），只要求"没有 JSON 片段"。三场景都不得出现 `{"`。
        if scenario in ("S1", "S3"):
            checked += 1
            ok = bool(first.startswith("#") and not has_json)
        else:
            ok = bool(first and not has_json)
        ok_all = ok_all and ok
        lines.append(
            f"{path.relative_to(root)}  scenario={scenario}  first={first[:52]!r}  "
            f"heading={first.startswith('#')}  json_fragment={has_json}  "
            f"-> {'PASS' if ok else 'FAIL'}"
        )
    s1 = summary["tasks"]["S1"].get("citation_check") or {}
    s1 = summary["tasks"]["S1"].get("citation_check") or {}
    s3 = summary["tasks"]["S3"].get("consistency") or {}
    s2 = summary["tasks"]["S2"].get("format_check") or {}
    lines += [
        "",
        f"S1 output.citation_check.ok = {s1.get('ok')}",
        f"S3 output.consistency.ok    = {s3.get('ok')}",
        f"S2 output.format_check.ok   = {s2.get('ok')}",
        f"S1/S3 heading checked       = {checked}",
        f"human_readable_total        = {'PASS' if ok_all else 'FAIL'}",
    ]
    out = pathlib.Path("_wp2_e193/human-readable-e2e.txt")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
