"""B3 验收：浏览器等价的「同序 HTTP 走查」（真实 DSH 会话 + 真实状态机）。

页面（`web/task.html` + `web/app.js`）发出的请求顺序就是本脚本的顺序：

    meta → samples → POST /tasks（建 S2，DSH 会话 1）
      → GET /tasks/{id} + GET /tasks/{id}/sessions（「AI 会话」面板）
      → POST /materials（附件：纯文本材料）
      → POST /messages（「继续修改」，DSH 会话 2）→ 提交（AI 自己提交了就用它的待审单）
      → 待审时 /messages 与 /materials 必须 409（不绕过人审）
      → GET /reviews + POST /reviews/{rid}/decide（审核人驳回）
      → POST /messages {submit:true}（起草人按驳回意见继续改，DSH 会话 3）→ 批准 → 定稿
      → GET /diff + /revisions/{n} + /sessions + /events + /audit + /v1/audit/export

机器校验三件事：

1. **会话 join**：每条会话都绑到本任务，且 `_dsh.call_id == f"{task_id}:r{target_revision}"`；
   每个 revision 都被某条会话覆盖（`target_revision <= revision`），最后一个 revision 正好由
   最近一次会话写出；
2. **指令/材料证据**：两条 `instruction` 都出现在 revise 会话的 `meta.json.instruction` 里，
   `mat-001` 同时出现在任务输入 `references` 与该轮会话的 `material_doc_ids` 里；
3. **审计 join**：review 链 hash 正常、事件 `task_id` 100% 指向本任务、`review.submitted` /
   `review.decided` / `revision.created` / `task.finalized` 齐全；control 链的 `task_id` 也全部对上，
   且有 `tool.executed`。

用法（先起服务，见 `_wp13_b3/README.md`）：

    python _wp13_b3/http_accept.py --base http://127.0.0.1:3082 --out _wp13_b3
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

CLERK = {"Authorization": "Bearer clerk-key"}
REVIEWER = {"Authorization": "Bearer reviewer-key"}
ROOT = Path(__file__).resolve().parents[1]


def run(base: str, out_dir: Path) -> int:
    client = httpx.Client(base_url=base, timeout=900.0)
    steps: list[dict[str, Any]] = []
    failures: list[str] = []

    def call(
        name: str,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        expect: tuple[int, ...] = (200,),
        raw: bool = False,
    ) -> Any:
        started = time.monotonic()
        resp = client.request(method, path, headers=headers or CLERK, json=json_body)
        elapsed = round(time.monotonic() - started, 2)
        if raw:
            payload: Any = resp.text
        else:
            try:
                payload = resp.json()
            except Exception:  # noqa: BLE001 - SSE / HTML
                payload = resp.text
        steps.append(
            {
                "step": len(steps) + 1,
                "name": name,
                "method": method,
                "path": path,
                "status": resp.status_code,
                "elapsed_s": elapsed,
                "expect": list(expect),
            }
        )
        print(
            f"[{len(steps):02d}] {name:<40} {method:<5} {path:<64} "
            f"-> {resp.status_code} ({elapsed}s)"
        )
        if resp.status_code not in expect:
            failures.append(
                f"{name}: {method} {path} -> {resp.status_code} "
                f"(expect {expect}): {json.dumps(payload, ensure_ascii=False)[:800]}"
            )
        return payload

    def detail_of() -> dict[str, Any]:
        payload = call("任务详情", "GET", f"/v1/scenarios/tasks/{task_id}")
        return payload if isinstance(payload, dict) else {}

    # -- 0) 页面启动 ----------------------------------------------------
    meta = call("meta（页面 boot）", "GET", "/v1/scenarios/meta")
    sample = call("sample S2（加载合成样例）", "GET", "/v1/scenarios/samples/S2")
    page = call("task.html（会话面板 DOM）", "GET", "/task.html", headers={}, raw=True)
    if isinstance(page, str) and 'id="session-card"' not in page:
        failures.append("task.html 缺 session-card（B3 面板没渲染）")
    app_js = call("app.js（面板接线）", "GET", "/app.js", headers={}, raw=True)
    for token in ("/messages", "/materials", "/sessions", "renderSessionPanel"):
        if isinstance(app_js, str) and token not in app_js:
            failures.append(f"app.js 缺 {token}")

    # -- 1) 起草人建 S2（DSH 会话 1） -----------------------------------
    # `assemble=false`（S2 正文模式）：确定性校验不过 → 模型不会提交成功，
    # 任务停在 `draft`，正好是「继续修改 / 加材料」允许的状态（B2B e2e 同款口径）。
    created = call(
        "创建 S2（DSH 会话 1，正文模式）",
        "POST",
        "/v1/scenarios/tasks",
        headers={
            **CLERK,
            "Idempotency-Key": f"b3-accept-{datetime.now().strftime('%Y%m%dT%H%M%S')}",
        },
        json_body={
            "scenario": "S2",
            "input": sample["input"],
            "submit": False,
            "assemble": False,
        },
        expect=(201,),
    )
    task_id = created.get("task_id") if isinstance(created, dict) else None
    if not task_id:
        failures.append(
            f"创建任务失败，无法继续走查：{json.dumps(created, ensure_ascii=False)[:800]}"
        )
        _write(out_dir, base, steps, None, failures)
        return 1
    print(
        f"    task_id={task_id} state={created['state']} revision={created['revision']} "
        f"session={created.get('session_id')}"
    )
    if created.get("mock") is not False:
        failures.append(f"mock 必须为 false（DSH 产品路径），实际 {created.get('mock')!r}")

    recovered_from = None
    if created["state"] != "draft":
        recovered_from = created["state"]
        pending = (detail_of().get("pending_review") or {}).get("id")
        call(
            "恢复：审核人驳回回草稿",
            "POST",
            f"/v1/scenarios/reviews/{pending}/decide",
            headers=REVIEWER,
            json_body={
                "decision": "reject",
                "reason_code": "要素缺失",
                "reason_text": "先退回草稿，B3 走查需要 draft 状态",
            },
        )
        print(f"    recovered_from_state={recovered_from}")

    # -- 2) 「AI 会话」面板 --------------------------------------------
    head = detail_of()
    sessions = call(
        "会话证据（AI 会话面板）", "GET", f"/v1/scenarios/tasks/{task_id}/sessions"
    )
    if not (sessions.get("items") or []):
        failures.append("建完任务就有 0 个 DSH 会话：会话证据链断了")
    print(
        f"    sessions={sessions.get('total')} generation_status={sessions.get('generation_status')} "
        f"head=r{head.get('current_revision')}"
    )

    # -- 3) 附件（文本材料） -------------------------------------------
    material = call(
        "附件：纯文本材料",
        "POST",
        f"/v1/scenarios/tasks/{task_id}/materials",
        json_body={
            "name": "补充材料.md",
            "text": "第十条 项目申报材料须经县政府审定后报县发展改革局备案。",
        },
    )
    print(f"    material doc_id={material.get('doc_id')} total={material.get('total')}")
    bad_type = call(
        "附件：类型白名单（.exe 必须 400）",
        "POST",
        f"/v1/scenarios/tasks/{task_id}/materials",
        json_body={"name": "payload.exe", "text": "MZ"},
        expect=(400,),
    )
    if bad_type.get("error", {}).get("details", {}).get("reason") != "material_type_denied":
        failures.append(f"材料类型白名单没生效：{bad_type}")

    # -- 4) 继续修改（DSH 会话 2） --------------------------------------
    def message_call(name: str, instruction: str, *, submit: bool) -> dict[str, Any]:
        """「继续修改」；DSH 会话失败（502/504）时**如实重试一次**（状态不会被改坏）。"""
        payload: Any = {}
        for attempt in range(1, 3):
            payload = call(
                name if attempt == 1 else f"{name}（重试）",
                "POST",
                f"/v1/scenarios/tasks/{task_id}/messages",
                json_body={"instruction": instruction, "submit": submit},
                expect=(200, 502, 504),
            )
            if isinstance(payload, dict) and "error" not in payload:
                return payload
            print(f"    DSH 会话失败（{payload.get('error', {}).get('code')}），重试一次")
        failures.append(
            f"{name}: 连续两次 DSH 会话失败：{json.dumps(payload, ensure_ascii=False)[:800]}"
        )
        return payload if isinstance(payload, dict) else {}

    message = message_call(
        "继续修改（DSH 会话 2）生成本轮新 revision",
        "把正文第三段改成三点式，并补一句依据材料第十条",
        submit=False,
    )
    print(
        f"    revision={message.get('revision')} state={message.get('state')} "
        f"session={message.get('session_id')}"
    )
    if message.get("state") not in ("draft", "pending_review"):
        failures.append(f"继续修改后状态异常：{message.get('state')!r}")

    # 产品口径：DSH 任务书要求"落稿后提交审批"。模型自己提交了 → 这就是「提交」这一步；
    # 没提交（校验没过）→ 起草人手动 `POST /submit`。两种都如实记录。
    if message.get("state") == "pending_review":
        ai_submitted = True
        review_one = ((detail_of().get("pending_review") or {}).get("id"))
        print("    本轮由 AI 会话自行提交（DSH 契约要求落稿后提交），review_id="
              f"{review_one}")
    else:
        ai_submitted = False
        submitted = call("提交审核（起草人手工提交）", "POST", f"/v1/scenarios/tasks/{task_id}/submit")
        review_one = submitted.get("review_id")
        print(f"    review_id={review_one}")
    if not review_one:
        failures.append("没有拿到待审单（review_id）：人审入口没接上")

    # -- 5) 待审时不许改 / 不许加材料（不绕过人审） ----------------------
    blocked = call(
        "待审时继续修改必须 409",
        "POST",
        f"/v1/scenarios/tasks/{task_id}/messages",
        json_body={"instruction": "想跳过审核再改一版"},
        expect=(409,),
    )
    if blocked.get("error", {}).get("code") != "state_conflict":
        failures.append(f"待审时未按 409 拦截继续修改：{blocked}")
    blocked_mat = call(
        "待审时加材料必须 409",
        "POST",
        f"/v1/scenarios/tasks/{task_id}/materials",
        json_body={"name": "x.md", "text": "y"},
        expect=(409,),
    )
    if blocked_mat.get("error", {}).get("code") != "state_conflict":
        failures.append(f"待审时未按 409 拦截材料：{blocked_mat}")

    queue = call("待审队列（审核人）", "GET", "/v1/scenarios/reviews", headers=REVIEWER)
    if not any(item.get("review_id") == review_one for item in queue.get("items", [])):
        failures.append("待审队列里没有本轮 review_id")
    rejected = call(
        "审核人驳回（要素缺失）",
        "POST",
        f"/v1/scenarios/reviews/{review_one}/decide",
        headers=REVIEWER,
        json_body={
            "decision": "reject",
            "reason_code": "要素缺失",
            "reason_text": "缺少标准联系方式块（联系人/联系电话）",
        },
    )
    if rejected.get("state") != "rejected":
        failures.append(f"驳回后状态应为 rejected，实际 {rejected.get('state')!r}")

    # -- 6) 按驳回意见继续改 → 提交（DSH 会话 3） ------------------------
    second = message_call(
        "按驳回意见继续修改并提交（DSH 会话 3）",
        "按驳回意见补齐联系方式块，其他不要改",
        submit=True,
    )
    print(
        f"    revision={second.get('revision')} state={second.get('state')} "
        f"review_id={second.get('review_id')}"
    )
    if second.get("state") != "pending_review":
        failures.append(f"继续修改+提交后应为 pending_review，实际 {second.get('state')!r}")
    review_two = second.get("review_id") or (
        (detail_of().get("pending_review") or {}).get("id")
    )
    if not review_two:
        failures.append("驳回后的第二轮没有待审单")
        _write(out_dir, base, steps, None, failures)
        return 1

    # -- 7) 审核人批准 → 起草人定稿 ------------------------------------
    approved = call(
        "审核人批准",
        "POST",
        f"/v1/scenarios/reviews/{review_two}/decide",
        headers=REVIEWER,
        json_body={"decision": "approve"},
    )
    if approved.get("state") != "approved":
        failures.append(f"批准后应为 approved，实际 {approved.get('state')!r}")
    finalized = call("起草人定稿", "POST", f"/v1/scenarios/tasks/{task_id}/finalize")
    final_revision = finalized.get("final_revision")
    if finalized.get("state") != "final":
        failures.append(f"定稿后应为 final，实际 {finalized.get('state')!r}")

    # -- 8) 审核人证据：diff / 校验 / 会话 / 事件 / 审计 -----------------
    final_detail = detail_of()
    diff = call(
        "正文 diff（r1 → final）",
        "GET",
        f"/v1/scenarios/tasks/{task_id}/diff?from=1&to={final_revision}",
        headers=REVIEWER,
    )
    call(
        "final 版本校验",
        "GET",
        f"/v1/scenarios/tasks/{task_id}/revisions/{final_revision}",
        headers=REVIEWER,
    )
    sessions_final = call(
        "会话证据（定稿后）",
        "GET",
        f"/v1/scenarios/tasks/{task_id}/sessions",
        headers=REVIEWER,
    )
    events = call(
        "SSE 快照（follow=0）",
        "GET",
        f"/v1/scenarios/tasks/{task_id}/events?follow=0",
        expect=(200,),
        raw=True,
    )
    if isinstance(events, str) and "event: end" not in events:
        failures.append("SSE 快照没有 end 事件")
    review_audit = call(
        "review 审计链", "GET", f"/v1/scenarios/audit?task_id={task_id}", raw=True
    )
    control_audit = call(
        "control 审计链", "GET", f"/v1/audit/export?task_id={task_id}", raw=True
    )
    call("轨迹", "GET", f"/v1/tasks/{task_id}/trajectory")

    # -- 9) 机器校验：join / 指令 / 材料 / 审计 --------------------------
    items = sessions_final.get("items", []) or []
    if sessions_final.get("generation_status") != "committed":
        failures.append(
            f"最新会话不是 committed：{sessions_final.get('generation_status')!r}"
        )
    for item in items:
        if item.get("business_task_id") != task_id:
            failures.append(f"会话没绑到本任务：{item.get('label')} -> {item.get('business_task_id')}")
        target = item.get("target_revision")
        expected_call = f"{task_id}:r{target}"
        if item.get("dsh_call_id") != expected_call:
            failures.append(
                f"会话 {item.get('label')} 的 _dsh.call_id={item.get('dsh_call_id')!r} != {expected_call!r}"
            )
        if item.get("exit_code") != 0 or item.get("timed_out"):
            failures.append(f"会话 {item.get('label')} 失败：exit={item.get('exit_code')}")
    revisions = [int(rev["revision"]) for rev in final_detail.get("revisions", [])]
    covered = {
        rev: any(
            isinstance(item.get("target_revision"), int)
            and item["target_revision"] <= rev
            for item in items
        )
        for rev in revisions
    }
    if not all(covered.values()):
        failures.append(f"这些 revision 没有会话覆盖：{[rev for rev, ok in covered.items() if not ok]}")
    head_rev = int(final_detail.get("current_revision") or 0)
    if not any(item.get("target_revision") == head_rev for item in items):
        failures.append(f"head r{head_rev} 没有对应的会话（最近一次写不是 DSH 写的）")

    revise_sessions = [item for item in items if item.get("stage") == "revise"]
    instructions = [item.get("instruction") for item in revise_sessions]
    if not any("三点式" in (text or "") for text in instructions):
        failures.append(f"第一条指令没落进会话证据：{instructions}")
    if not any("联系方式" in (text or "") for text in instructions):
        failures.append(f"驳回后的指令没落进会话证据：{instructions}")
    materials_in_session = [
        doc for item in revise_sessions for doc in (item.get("material_doc_ids") or [])
    ]
    if "mat-001" not in materials_in_session:
        failures.append(f"材料没进 revise 会话证据：{materials_in_session}")
    refs = [ref.get("doc_id") for ref in (final_detail.get("input") or {}).get("references", [])]
    if "mat-001" not in refs:
        failures.append(f"材料没写进任务输入 references：{refs}")

    review_records = [
        json.loads(line)
        for line in str(review_audit if isinstance(review_audit, str) else "").splitlines()
        if line.strip()
    ]
    review_kinds = [row["kind"] for row in review_records]
    for kind in ("review.submitted", "review.decided", "revision.created", "task.finalized"):
        if kind not in review_kinds:
            failures.append(f"review 链缺 {kind}")
    wrong_task = [row.get("task_id") for row in review_records if row.get("task_id") != task_id]
    if wrong_task:
        failures.append(f"review 链里有别的 task_id：{wrong_task[:5]}")

    control_records = [
        json.loads(line)
        for line in str(control_audit if isinstance(control_audit, str) else "").splitlines()
        if line.strip()
    ]
    control_task_ids = {row.get("task_id") for row in control_records if row.get("task_id")}
    if control_task_ids and control_task_ids != {task_id}:
        failures.append(f"control 链 task_id 不是单一本任务：{control_task_ids}")
    tool_executed = [row for row in control_records if row.get("kind") == "tool.executed"]
    if not tool_executed:
        failures.append("control 链没有 tool.executed（业务写没留痕）")

    join = {
        "task_id": task_id,
        "engine": (meta.get("engine") or {}).get("kind"),
        "engine_mock": (meta.get("engine") or {}).get("mock"),
        "ai_submitted_first_revision": ai_submitted,
        "recovered_from_state": recovered_from,
        "sessions_total": len(items),
        "revisions": revisions,
        "final_revision": final_revision,
        "sessions": [
            {
                "label": item.get("label"),
                "session_id": item.get("session_id"),
                "dsh_call_id": item.get("dsh_call_id"),
                "stage": item.get("stage"),
                "target_revision": item.get("target_revision"),
                "tool_calls": item.get("tool_calls"),
                "elapsed_s": item.get("elapsed_s"),
                "instruction": item.get("instruction"),
                "material_doc_ids": item.get("material_doc_ids"),
                "event_types": sorted({ev.get("type") for ev in item.get("event_items", [])}),
                "evidence_files": [row.get("name") for row in item.get("evidence_files", [])],
            }
            for item in items
        ],
        "review_audit_kinds": review_kinds,
        "review_audit_events": len(review_records),
        "control_audit_kinds": [row["kind"] for row in control_records],
        "control_task_ids": sorted(control_task_ids),
        "tool_executed": len(tool_executed),
        "diff_stats": (diff or {}).get("stats"),
        "materials": final_detail.get("materials"),
    }
    _write(out_dir, base, steps, join, failures)
    print("\n=== join ===")
    print(json.dumps(join, ensure_ascii=False, indent=2)[:6000])
    if failures:
        print("\n=== FAILURES ===")
        for item in failures:
            print(" -", item)
        return 1
    print("\nOK: B3 HTTP 走查通过（会话/指令/材料/审计 join 100%）")
    return 0


def _write(
    out_dir: Path,
    base: str,
    steps: list[dict[str, Any]],
    join: dict[str, Any] | None,
    failures: list[str],
) -> None:
    summary = {
        "kind": "wp13-b3-http-accept",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "base_url": base,
        "steps": steps,
        "join": join,
        "failures": failures,
        "ok": not failures,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "http-accept.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="B3 浏览器等价 HTTP 走查")
    parser.add_argument("--base", default="http://127.0.0.1:3082")
    parser.add_argument("--out", default=str(ROOT / "_wp13_b3"))
    args = parser.parse_args(argv)
    return run(args.base, Path(args.out))


if __name__ == "__main__":
    raise SystemExit(main())
