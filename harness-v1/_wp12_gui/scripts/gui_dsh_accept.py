# -*- coding: utf-8 -*-
"""WP12 GUI 验收：用 HTTP 等价模拟"在审批台点【新建任务】"。

步骤（与 `web/app.js` 的 `createTask()` 逐字段一致）：
  1. `GET  /v1/scenarios/samples/S2`         —— 等价 UI 的【加载合成样例】
  2. `POST /v1/scenarios/tasks`              —— 等价 UI 的【创建草稿】
     body = {scenario, input, submit:false, assemble:false} + `Idempotency-Key`
  3. `GET  /v1/scenarios/tasks/{id}`         —— 等价 UI 跳转后的任务详情
  4. `GET  /v1/scenarios/dsh-sessions`       —— 任务详情那行 DSH 证据的数据源

用法：`python _wp12_gui/scripts/gui_dsh_accept.py [http://127.0.0.1:18303]`
输出：`_wp12_gui/raw/gui-step{1..4}-*.json` + 一行 `RESULT {json}`。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
RAW = HERE.parent / "raw"
CLERK = {"Authorization": "Bearer clerk-key"}


def save(name: str, payload) -> None:
    (RAW / name).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"[saved] {name}")


def main(argv: list[str]) -> int:
    base = argv[1] if len(argv) > 1 else "http://127.0.0.1:18303"
    RAW.mkdir(parents=True, exist_ok=True)
    print(f"[gui] base_url = {base}")
    with httpx.Client(base_url=base, timeout=600.0) as client:
        sample = client.get("/v1/scenarios/samples/S2", headers=CLERK)
        print(f"[gui] GET /v1/scenarios/samples/S2 -> {sample.status_code}")
        if sample.status_code != 200:
            print(sample.text[:800])
            return 2
        save("gui-step1-sample-S2.json", sample.json())

        body = {
            "scenario": "S2",
            "input": sample.json()["input"],
            "submit": False,
            "assemble": False,
        }
        idem = f"gui-accept-{int(time.time())}"
        started = time.monotonic()
        created = client.post(
            "/v1/scenarios/tasks", json=body, headers={**CLERK, "Idempotency-Key": idem}
        )
        elapsed_s = round(time.monotonic() - started, 3)
        print(f"[gui] POST /v1/scenarios/tasks -> {created.status_code} (elapsed {elapsed_s}s)")
        created_payload = created.json()
        save("gui-step2-create.json", created_payload)
        if created.status_code != 201:
            print("[gui] FAILED create:", json.dumps(created_payload, ensure_ascii=False)[:1200])
            return 3
        task_id = created_payload["task_id"]
        print(f"[gui] task_id = {task_id}")

        detail = client.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK)
        print(f"[gui] GET /v1/scenarios/tasks/{task_id} -> {detail.status_code}")
        save("gui-step3-task.json", detail.json())

        sessions = client.get("/v1/scenarios/dsh-sessions", headers=CLERK)
        print(f"[gui] GET /v1/scenarios/dsh-sessions -> {sessions.status_code}")
        sessions_payload = sessions.json()
        save("gui-step4-dsh-sessions.json", sessions_payload)
        if sessions.status_code != 200:
            print("[gui] FAILED dsh-sessions:", sessions.text[:800])
            return 4

        detail_payload = detail.json()
        head = detail_payload.get("head") or {}
        output = head.get("output") or {}
        matched = [
            item
            for item in sessions_payload.get("items", [])
            if item.get("business_task_id") == task_id
        ]
        result = {
            "create_status": created.status_code,
            "create_elapsed_s": elapsed_s,
            "task_id": task_id,
            "state": detail_payload.get("state"),
            "current_revision": detail_payload.get("current_revision"),
            "head_revision": head.get("revision"),
            "head_content_len": len(head.get("content") or ""),
            "head_output_draft_md_len": len(str(output.get("draft_md") or "")),
            "head_output_keys": sorted(output) if isinstance(output, dict) else [],
            "head_draft_md_exists": bool(output.get("draft_md")),
            "validation_ok": (head.get("validation") or {}).get("ok"),
            "dsh_sessions_total": sessions_payload.get("total"),
            "dsh_matched": matched,
        }
        print("RESULT " + json.dumps(result, ensure_ascii=False))
        return 0 if matched else 5


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
