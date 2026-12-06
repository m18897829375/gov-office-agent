#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G7 人工复核流程演示：草稿 → 复核 → 批准/驳回 → 定稿（全部走审批台 HTTP API）。

与 `_wp2_e193/verify_console.py` 同一模式：**只发 HTTP 请求**，不直连数据库、不改状态表、
不模拟点击——所以这份文本既是演示脚本，也是可复跑的回归脚本。

演示的七个动作（每步都打印实际状态码与状态值，失败即整脚本 FAIL）：
    [1] clerk 建任务（S2 公文，装配首稿 → draft）
    [2] clerk 提交 → pending_review
    [3] clerk 自审 → 403（提交人不得审自己的稿）
    [4] reviewer 驳回（原因码固定枚举）→ rejected
    [5] clerk 修订 → draft r2（父版指向被驳回的 r1）
    [6] clerk 再提交 → reviewer 批准 → approved
    [7] clerk 定稿 → final，并对 final.md 走**带标识导出**（G7 标识环节）
    附加：审计链 `X-Chain-Ok` 必须 true；再建一个 pending 任务供现场截图用

用法（先起审批台，另开一个终端）：
    cd harness-v1
    $env:GOV_SCENARIO_RUN_ROOT = "..\\compliance-v1\\startup-package-20261130\\gates\\g7\\demo-run"
    python scripts/web_server.py --port 18311 --engine fixture
    python ..\\compliance-v1\\startup-package-20261130\\gates\\g7\\demo_review_flow.py --base http://127.0.0.1:18311
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
GATES = HERE.parent
PKG = GATES.parent
COMPLIANCE = PKG.parent
ROOT = COMPLIANCE.parent
HARNESS = ROOT / "harness-v1"
for _p in (HARNESS / "src", HARNESS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from scenarios.artifacts import export_marked  # noqa: E402

DEMO = HERE / "demo"
CLERK = {"Authorization": "Bearer clerk-key"}
REVIEWER = {"Authorization": "Bearer reviewer-key"}
FIXTURE = HARNESS / "scenarios" / "e2e" / "fixtures" / "s2_demo.json"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="G7 人工复核流程演示（HTTP）")
    ap.add_argument("--base", default="http://127.0.0.1:18311")
    ap.add_argument("--run-root", default=str(HERE / "demo-run"))
    args = ap.parse_args(argv)
    base = args.base.rstrip("/")
    run_root = Path(args.run_root)
    DEMO.mkdir(parents=True, exist_ok=True)

    lines: list[str] = []
    steps: list[dict] = []
    failures: list[str] = []

    def say(text: str) -> None:
        print(text)
        lines.append(text)

    def record(step: str, ok: bool, detail: dict) -> None:
        steps.append({"step": step, "ok": ok, **detail})
        if not ok:
            failures.append(step)

    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    scenario_input = fixture["input"]

    with httpx.Client(base_url=base, timeout=30.0) as c:
        say("=" * 78)
        say("G7 人工复核流程演示（草稿 → 复核 → 批准/驳回 → 定稿）")
        say("=" * 78)
        say(f"base = {base}")
        say(f"run_root = {run_root}")
        say(f"审批台（手工核对用）：{base}/#key=reviewer-key")
        say(f"生成时间 = {datetime.now().isoformat(timespec='seconds')}")
        say("")

        # [1] 建任务（装配首稿）
        created = c.post(
            "/v1/scenarios/tasks",
            json={"scenario": "S2", "input": scenario_input, "title": "G7 演示·公文初稿", "assemble": True},
            headers={**CLERK, "Idempotency-Key": "g7-demo-task-1"},
        )
        task_id = (created.json() if created.status_code < 400 else {}).get("task_id")
        task_view = c.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        state = task_view.get("state")
        head_rev = (task_view.get("head") or {}).get("revision")
        ok = created.status_code == 201 and state == "draft"
        say(f"[1] clerk 建任务 -> {created.status_code} task={task_id} state={state} rev={head_rev}")
        record("1-创建草稿", ok, {"task_id": task_id, "state": state, "revision": head_rev})

        # [2] 提交复核
        submitted = c.post(f"/v1/scenarios/tasks/{task_id}/submit", headers=CLERK)
        view = c.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        review_id = (view.get("pending_review") or {}).get("id")
        ok = submitted.status_code == 200 and view.get("state") == "pending_review" and bool(review_id)
        say(
            f"[2] clerk 提交 -> {submitted.status_code} state={view.get('state')} "
            f"review={review_id} allowed_actions={view.get('allowed_actions')}"
        )
        record("2-提交复核", ok, {"state": view.get("state"), "review_id": review_id})

        # [3] 自审必须 403
        self_decide = c.post(
            f"/v1/scenarios/reviews/{review_id}/decide",
            json={"decision": "approve"},
            headers=CLERK,
        )
        after_self = c.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        ok = self_decide.status_code == 403 and after_self.get("state") == "pending_review"
        say(
            f"[3] clerk 自审（提交人=审核人）-> {self_decide.status_code}（期望 403）"
            f" state_after={after_self.get('state')}（期望 pending_review）"
        )
        record("3-自审拒绝", ok, {"status": self_decide.status_code, "state": after_self.get("state")})

        # [4] 复核人驳回
        rejected = c.post(
            f"/v1/scenarios/reviews/{review_id}/decide",
            json={"decision": "reject", "reason_code": "要素缺失", "reason_text": "正文缺少标准联系方式块，请补齐后重提"},
            headers=REVIEWER,
        )
        view = c.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        decided_rows = [r for r in (view.get("reviews") or []) if r.get("id") == review_id]
        decided_row = decided_rows[0] if decided_rows else {}
        ok = rejected.status_code == 200 and view.get("state") == "rejected"
        say(
            f"[4] reviewer 驳回 -> {rejected.status_code} state={view.get('state')} "
            f"review_id={decided_row.get('id')} reviewer={decided_row.get('reviewer_id')} "
            f"reason_code={decided_row.get('reason_code')}"
        )
        record(
            "4-驳回",
            ok,
            {
                "state": view.get("state"),
                "status": rejected.status_code,
                "reason_code": decided_row.get("reason_code"),
            },
        )

        # [5] 起草人修订
        revised = c.post(
            f"/v1/scenarios/tasks/{task_id}/revise",
            json={"mode": "regenerate", "assemble": True},
            headers=CLERK,
        )
        view = c.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        rev2 = (view.get("head") or {}).get("revision")
        ok = revised.status_code == 200 and view.get("state") == "draft" and int(rev2 or 0) > int(head_rev or 0)
        say(f"[5] clerk 修订 -> {revised.status_code} state={view.get('state')} rev={rev2}（父版 {head_rev}）")
        record("5-修订", ok, {"state": view.get("state"), "revision": rev2})

        # [6] 再提交 + 批准
        resubmit = c.post(f"/v1/scenarios/tasks/{task_id}/submit", headers=CLERK)
        view = c.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        review2 = (view.get("pending_review") or {}).get("id")
        queue = c.get("/v1/scenarios/reviews", params={"status": "pending_review"}, headers=REVIEWER).json()
        queue_ids = [item.get("review_id") for item in queue.get("items") or []]
        approved = c.post(
            f"/v1/scenarios/reviews/{review2}/decide",
            json={"decision": "approve"},
            headers=REVIEWER,
        )
        view = c.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        ok = (
            resubmit.status_code == 200
            and review2 in queue_ids
            and approved.status_code == 200
            and view.get("state") == "approved"
        )
        say(
            f"[6] clerk 再提交 -> {resubmit.status_code} review={review2}；"
            f"待审队列含该单={review2 in queue_ids}（共 {len(queue_ids)} 单）；"
            f"reviewer 批准 -> {approved.status_code} state={view.get('state')}"
        )
        record(
            "6-再提交批准",
            ok,
            {"state": view.get("state"), "review_id": review2, "queue_count": len(queue_ids)},
        )

        # [7] 定稿
        finalized = c.post(f"/v1/scenarios/tasks/{task_id}/finalize", headers=CLERK)
        final_body = finalized.json() if finalized.status_code < 400 else {}
        view = c.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        final_artifact = final_body.get("final_artifact") or {}
        ok = finalized.status_code == 200 and view.get("state") == "final" and bool(final_artifact.get("path"))
        say(
            f"[7] clerk 定稿 -> {finalized.status_code} state={view.get('state')} "
            f"final={final_artifact.get('path')} sha256={str(final_artifact.get('sha256'))[:22]}…"
        )
        record("7-定稿", ok, {"state": view.get("state"), "final_artifact": final_artifact})

        # [8] 定稿件的带标识导出（G7 标识环节）
        marked = {}
        if final_artifact.get("path"):
            rel = str(final_artifact["path"])
            artifact_name = rel.rsplit("/", 1)[-1]
            revision = int(final_body.get("final_revision") or rev2 or 1)
            marked = export_marked(
                run_root,
                task_id=task_id,
                revision=revision,
                artifact=artifact_name,
                dest_dir=DEMO / "exports",
                scenario="S2",
                approver="reviewer-01",
                finalized_at=datetime.now().isoformat(timespec="seconds"),
            )
            say(
                f"[8] 导出件标识 -> {Path(marked['export']['path']).name} "
                f"显式声明={marked['marking']['declaration_ok']} 文末标识块={marked['marking']['footer_ok']} "
                f"零宽水印={marked['marking']['watermark_ok']} 摘要一致={marked['marking']['digest_match']} "
                f"原件未变={marked['source_unchanged']}"
            )
            record("8-带标识导出", bool(marked["marking"]["ok"]), {"marking": marked["marking"]})

        # [9] 审计链
        chain = c.get("/v1/scenarios/audit", params={"task_id": task_id}, headers=REVIEWER)
        chain_ok = chain.headers.get("X-Chain-Ok")
        say(
            f"[9] 审计链 GET /v1/scenarios/audit?task_id={task_id} -> {chain.status_code} "
            f"X-Chain-Ok={chain_ok} X-Chain-Events={chain.headers.get('X-Chain-Events')}"
        )
        record("9-审计链", chain.status_code == 200 and chain_ok == "true", {"chain_ok": chain_ok})

        # [10] 留一个 pending 任务：现场演示时审批台里一定有"可批准/可驳回"的对象
        pending = c.post(
            "/v1/scenarios/tasks",
            json={"scenario": "S2", "input": scenario_input, "title": "G7 演示·现场复核对象", "assemble": True, "submit": True},
            headers={**CLERK, "Idempotency-Key": "g7-demo-task-2"},
        )
        pending_id = (pending.json() if pending.status_code < 400 else {}).get("task_id")
        pending_view = c.get(f"/v1/scenarios/tasks/{pending_id}", headers=REVIEWER).json()
        say(
            f"[10] 现场演示对象 -> {pending.status_code} task={pending_id} state={pending_view.get('state')} "
            f"allowed_actions={pending_view.get('allowed_actions')}"
        )
        record(
            "10-现场对象",
            pending_view.get("state") == "pending_review",
            {"task_id": pending_id, "state": pending_view.get("state")},
        )

        say("")
        say(f"DEMO_RESULT {'PASS' if not failures else 'FAIL'} steps={len(steps) - len(failures)}/{len(steps)}")

    (DEMO / "review-flow.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (DEMO / "review-flow.json").write_text(
        json.dumps(
            {
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "base": base,
                "run_root": run_root.as_posix(),
                "steps": steps,
                "failures": failures,
                "final_task": task_id,
                "pending_task": pending_id,
                "screenshots": {
                    "queue": "screenshots/01-console-queue.png",
                    "pending_detail": f"screenshots/02-task-pending.png?task_id={pending_id}",
                    "final_detail": f"screenshots/03-task-final.png?task_id={task_id}",
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"[g7] 演示文本：{DEMO / 'review-flow.txt'}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
