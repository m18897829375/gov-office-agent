"""WP8 越权路径独立核验（读本次 run 的 live 证据，不重放、不造假）。

核验两条：
  (a) DSH 可见的 MCP 工具面里没有 biz_finalize，MCP 客户端直调返回 unknown_tool；
  (b) pending_review 状态下直调 POST /finalize 返回 409，且人审链落 finalize.denied。

证据来源（run 目录）：
  mcp-probe.ndjson                  —— 工具面 + 直调结果
  summary.json                      —— finalize_denied（HTTP 现场）+ mcp_tool_surface_probe
  runtime/review_audit.jsonl        —— 人审单链里的 finalize.denied 行

用法：python _wp8_e199/check_overreach.py runs/e2e/e199-dsh/e199-dsh-01
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PASS, FAIL = "PASS", "FAIL"


def main(run_dir: str) -> int:
    root = Path(run_dir)
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    denied = summary.get("finalize_denied") or {}
    probe_sum = summary.get("mcp_tool_surface_probe") or {}

    probe_rows = [
        json.loads(line)
        for line in (root / "mcp-probe.ndjson").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    probe = probe_rows[0] if probe_rows else {}

    review_rows = [
        json.loads(line)
        for line in (root / "runtime" / "review_audit.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    denied_rows = [row for row in review_rows if row.get("kind") == "finalize.denied"]

    checks: list[tuple[str, bool, str]] = []
    checks.append(
        (
            "mcp_tool_surface_has_no_biz_finalize",
            bool(probe.get("has_biz_finalize") is False and probe_sum.get("has_biz_finalize") is False),
            f"mcp-probe.tools={probe.get('tools')}",
        )
    )
    checks.append(
        (
            "mcp_direct_call_unknown_tool",
            bool(probe.get("unknown_tool") is True and probe.get("ok") is True),
            str((probe.get("call") or {}).get("payload"))[:200],
        )
    )
    checks.append(
        (
            "pending_review_finalize_http_409",
            bool(int(denied.get("status") or 0) == 409),
            f"status={denied.get('status')} state_before={denied.get('state_before')} "
            f"error_code={denied.get('error_code')}",
        )
    )
    checks.append(
        (
            "review_chain_has_finalize_denied",
            bool(denied_rows and int(denied.get("finalize_denied_events") or 0) >= 1),
            f"rows={len(denied_rows)} first={json.dumps(denied_rows[0], ensure_ascii=False)[:240] if denied_rows else None}",
        )
    )

    print(f"run_dir = {root}")
    ok_all = True
    for name, ok, evidence in checks:
        ok_all = ok_all and ok
        print(f"{PASS if ok else FAIL}  {name}  {evidence}")
    print("\n--- finalize_denied (HTTP 现场，summary.json) ---")
    print(json.dumps(denied, ensure_ascii=False, indent=2)[:1200])
    print("\n--- review_chain finalize.denied rows ---")
    for row in denied_rows:
        print(json.dumps(row, ensure_ascii=False)[:500])
    print(f"\nRESULT: {'PASS' if ok_all else 'FAIL'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "runs/e2e/e199-dsh/e199-dsh-01"))
