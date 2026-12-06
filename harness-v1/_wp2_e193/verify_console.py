#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E193 验收脚本：审批台就绪 + 一键登录 + 网关挂起审批通道（全部走 HTTP）。

    python _wp2_e193/verify_console.py --base http://127.0.0.1:18301
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "_wp2_e193" / "console-proof.txt"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:18301")
    args = ap.parse_args(argv)
    base = args.base.rstrip("/")
    clerk = {"Authorization": "Bearer clerk-key"}
    reviewer = {"Authorization": "Bearer reviewer-key"}
    lines: list[str] = []

    def say(text: str) -> None:
        print(text)
        lines.append(text)

    with httpx.Client(base_url=base, timeout=30.0) as c:
        say(f"base = {base}")
        say(f"one-click login link = {base}/#key=reviewer-key")

        # 1. 审批台页面本身（hash 不进服务端请求，静态页必须能开）
        page = c.get("/index.html")
        say(
            f"[1] GET /index.html -> {page.status_code} bytes={len(page.content)} "
            f"app.js={'app.js' in page.text} defer_panel={'defer-card' in page.text}"
        )
        appjs = c.get("/app.js")
        has_hash = "applyKeyFromHash" in appjs.text and "#key=" in appjs.text
        say(f"[2] GET /app.js -> {appjs.status_code} applyKeyFromHash={has_hash}")

        # 2. 待审队列（reviewer）
        q = c.get("/v1/scenarios/reviews", params={"status": "pending_review"}, headers=reviewer)
        body = q.json()
        say(f"[3] GET /v1/scenarios/reviews?status=pending_review (reviewer) -> {q.status_code}")
        say(f"    count={body.get('count')} status={body.get('status')}")
        for item in body.get("items") or []:
            say(
                "    "
                f"{item.get('review_id')} {item.get('task_id')} {item.get('scenario_key')} "
                f"r{item.get('revision')} submitter={item.get('submitter_id')}"
            )

        # 3. 详情：批准/驳回按钮来自 allowed_actions
        for task_id in ("task-0001", "task-0002", "task-0003"):
            t = c.get(f"/v1/scenarios/tasks/{task_id}", headers=reviewer)
            data = t.json() if t.status_code == 200 else {}
            pending = (data.get("pending_review") or {}).get("id")
            say(
                f"[4] GET /v1/scenarios/tasks/{task_id} (reviewer) -> {t.status_code} "
                f"state={data.get('state')} pending_review={pending} "
                f"allowed_actions={data.get('allowed_actions')}"
            )

        # 4. 身份隔离：clerk 看不到队列 / 不能裁决（403 且状态不变）
        cq = c.get("/v1/scenarios/reviews", params={"status": "pending_review"}, headers=clerk)
        say(f"[5] clerk GET reviews -> {cq.status_code} (expect 403)")
        cd = c.post(
            "/v1/scenarios/reviews/review-0001/decide",
            json={"decision": "approve"},
            headers=clerk,
        )
        say(f"[6] clerk POST review-0001/decide -> {cd.status_code} (expect 403)")
        after = c.get("/v1/scenarios/tasks/task-0001", headers=reviewer).json()
        say(f"[7] task-0001 state after failed decide = {after.get('state')} (expect pending_review)")

        # 5. 网关挂起审批通道（L2 require_approval → 人工裁决 → 回填）
        created = c.post(
            "/v1/approvals/deferred",
            json={
                "tool": "mcp__business__biz_draft_write",
                "rule": "require_approval",
                "required_role": "reviewer",
                "session_id": "sess-e193-demo",
                "call_id": "call-e193-demo",
                "subject": {"user_id": "clerk-01", "roles": ["clerk"], "tenant_id": "t1"},
            },
            headers=clerk,
        )
        created_body = created.json() if created.status_code < 400 else {}
        approval_id = created_body.get("approval_id")
        say(f"[8] POST /v1/approvals/deferred (clerk) -> {created.status_code} id={approval_id}")
        listed = c.get("/v1/approvals/deferred", headers=reviewer)
        say(
            f"[9] GET /v1/approvals/deferred (reviewer) -> {listed.status_code} "
            f"count={listed.json().get('count') if listed.status_code == 200 else None}"
        )
        self_decide = c.post(
            f"/v1/approvals/deferred/{approval_id}/decide",
            json={"decision": "approve"},
            headers=clerk,
        )
        say(f"[10] clerk decide own deferred -> {self_decide.status_code} (expect 403)")
        decided = c.post(
            f"/v1/approvals/deferred/{approval_id}/decide",
            json={"decision": "approve"},
            headers=reviewer,
        )
        say(f"[11] reviewer decide deferred -> {decided.status_code} {decided.json() if decided.status_code < 400 else decided.text[:200]}")
        polled = c.get(f"/v1/approvals/deferred/{approval_id}", headers=clerk)
        polled_body = polled.json() if polled.status_code == 200 else {}
        say(
            f"[12] poll deferred as clerk -> {polled.status_code} "
            f"status={polled_body.get('status')} approver={polled_body.get('approver')} "
            f"note={polled_body.get('reason') or ''}"
        )
        again = c.post(
            f"/v1/approvals/deferred/{approval_id}/decide",
            json={"decision": "approve"},
            headers=reviewer,
        )
        say(f"[13] re-decide same deferred -> {again.status_code} (expect 409)")

    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n[verify] written {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
