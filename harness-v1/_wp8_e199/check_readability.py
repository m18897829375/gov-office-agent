"""WP8 产物可读性核验：本次 run 的 artifacts/**/{draft,final}.md 必须是可签阅 markdown。

口径（与 scenarios/e2e/run_e2e.py: content_is_human_readable 一致，另加逐文件扫描）：
  - 全文不含 `{"`（结构化 JSON 只能留在 output，不得混进正文）
  - S1/S3 首行必须是 markdown 标题（`# ` 开头）
  - S2 装配版（assemble=True 的 revision）首行是公文标题；S2 初稿（assemble=false）
    按设计只有正文，单独列为说明项，不混进 S1/S3 的判定

用法：python _wp8_e199/check_readability.py runs/e2e/e199-dsh/e199-dsh-01
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PASS, FAIL, NOTE = "PASS", "FAIL", "NOTE"


def main(run_dir: str) -> int:
    root = Path(run_dir)
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    scenario_of = {
        str(item["task_id"]): name for name, item in (summary.get("tasks") or {}).items()
    }

    files = sorted(
        path
        for path in (root / "runtime" / "artifacts").rglob("*.md")
        if path.name in ("draft.md", "final.md")
    ) + sorted((root / "final").glob("*.md"))

    rows = []
    ok_all = True
    for path in files:
        text = path.read_text(encoding="utf-8")
        stripped = text.strip()
        first = stripped.splitlines()[0].strip() if stripped else ""
        # 任务号：runtime/artifacts/task-XXXX/rNNNN/x.md 或 final/S1-task-XXXX-final.md
        parts = path.parts
        task_id = ""
        for part in parts:
            if part.startswith("task-"):
                task_id = part
                break
        if not task_id:
            import re

            match = re.search(r"(task-\d+)", path.name)
            if match:
                task_id = match.group(1)
        scenario = scenario_of.get(task_id, "?")
        heading = first.startswith("#") and len(first) > 1
        json_leak = '{"' in text
        # S1/S3 必须 # 标题；S2 装配产物首行应是"关于…的<文种>"公文标题
        if scenario in ("S1", "S3"):
            title_ok = heading
        elif scenario == "S2" or scenario.startswith("S2-"):
            title_ok = heading or ("关于" in first and "的" in first)
        else:
            title_ok = heading
        ok = bool(title_ok and not json_leak)
        rows.append(
            {
                "path": str(path.relative_to(root)),
                "scenario": scenario,
                "first_line": first[:60],
                "markdown_heading": heading,
                "json_fragment": json_leak,
                "ok": ok,
            }
        )
        ok_all = ok_all and ok

    print(f"run_dir = {root}    files = {len(rows)}")
    for row in rows:
        print(
            f"{PASS if row['ok'] else FAIL}  {row['path']}  "
            f"[{row['scenario']}] first={row['first_line']!r} "
            f"heading={row['markdown_heading']} json={row['json_fragment']}"
        )

    # S2 assemble=false 的初稿按设计只有正文（不判失败，单列）
    special = [r for r in rows if r["scenario"] == "S2" and not r["markdown_heading"]]
    print(f"\nfiles={len(rows)}  pass={sum(1 for r in rows if r['ok'])}  "
          f"fail={sum(1 for r in rows if not r['ok'])}")
    if special:
        print(f"{NOTE}  S2 非装配初稿（assemble=false，按设计只有正文）：")
        for row in special:
            print(f"      {row['path']} first={row['first_line']!r}")
    print(f"RESULT: {'PASS' if ok_all else 'FAIL'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "runs/e2e/e199-dsh/e199-dsh-01"))
