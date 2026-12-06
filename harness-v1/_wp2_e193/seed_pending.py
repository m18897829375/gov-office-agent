#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E193：预置 3 条待审任务（S2 首稿 / S2 修订稿 / S1 稿）。

- 只用**公开 API**（/v1/scenarios/**），不直接改库；
- 提交人是 clerk（clerk-key），审核人 reviewer（reviewer-key）——两个不同身份键；
- **不做任何裁决**：S2 修订稿用 draft → revise 造出 r2（状态机允许 draft 期修订，
  无需先驳回），三条都停在 pending_review。

    python _wp2_e193/seed_pending.py --base http://127.0.0.1:18301
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

try:  # Python 3.11+
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CLERK = {"Authorization": "Bearer clerk-key"}
REVIEWER = {"Authorization": "Bearer reviewer-key"}


def _client(base: str) -> Any:
    if httpx is None:  # pragma: no cover
        raise SystemExit("httpx is required")
    return httpx.Client(base_url=base, timeout=60.0)


def _post(client: Any, path: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    resp = client.post(
        path,
        json=body,
        headers={**headers, "Idempotency-Key": f"e193-{uuid.uuid4().hex[:12]}"},
    )
    if resp.status_code >= 400:
        raise SystemExit(f"POST {path} -> {resp.status_code}: {resp.text[:600]}")
    return resp.json()


def _sample(client: Any, scenario: str) -> dict[str, Any]:
    resp = client.get(f"/v1/scenarios/samples/{scenario}", headers=CLERK)
    if resp.status_code >= 400:
        raise SystemExit(f"GET samples/{scenario} -> {resp.status_code}: {resp.text[:400]}")
    return resp.json()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:18301")
    ap.add_argument("--out", default=str(ROOT / "_wp2_e193" / "seeded.json"))
    args = ap.parse_args(argv)

    with _client(args.base) as client:
        meta = client.get("/v1/scenarios/meta", headers=CLERK).json()
        print(f"[seed] base={args.base} generator={meta.get('engine', {}).get('kind')}")

        s2_input = _sample(client, "S2")["input"]
        s1_input = _sample(client, "S1")["input"]

        # 1) S2 首稿 → 待审（等人工驳回）
        s2_first = _post(
            client,
            "/v1/scenarios/tasks",
            {"scenario": "S2", "input": s2_input, "assemble": True, "submit": True},
            CLERK,
        )
        # 2) S2 修订稿 → 先建草稿、draft 期 revise 到 r2，再提交 → 待审（等人工批准）
        s2_rev = _post(
            client,
            "/v1/scenarios/tasks",
            {"scenario": "S2", "input": s2_input, "assemble": True, "submit": False},
            CLERK,
        )
        s2_rev2 = _post(
            client,
            f"/v1/scenarios/tasks/{s2_rev['task_id']}/revise",
            {"mode": "regenerate", "assemble": True},
            CLERK,
        )
        s2_rev_submit = _post(
            client,
            f"/v1/scenarios/tasks/{s2_rev['task_id']}/submit",
            {"revision": int(s2_rev2.get("revision") or 2)},
            CLERK,
        )
        # 3) S1 稿 → 待审（等人工批准）
        s1_task = _post(
            client,
            "/v1/scenarios/tasks",
            {"scenario": "S1", "input": s1_input, "submit": True},
            CLERK,
        )

        queue = client.get(
            "/v1/scenarios/reviews", params={"status": "pending_review"}, headers=REVIEWER
        )
        queue_body = queue.json() if queue.status_code == 200 else {"error": queue.text}
        pending = queue_body.get("items") or []

        out = {
            "base": args.base,
            "me": {
                "clerk": meta.get("me"),
            },
            "tasks": {
                "S2-first-reject-me": {
                    "task_id": s2_first.get("task_id"),
                    "review_id": s2_first.get("review_id"),
                    "revision": s2_first.get("revision"),
                    "state": s2_first.get("state"),
                },
                "S2-revision-approve-me": {
                    "task_id": s2_rev.get("task_id"),
                    "review_id": s2_rev_submit.get("review_id"),
                    "revision": s2_rev2.get("revision"),
                    "state": s2_rev_submit.get("state"),
                },
                "S1-approve-me": {
                    "task_id": s1_task.get("task_id"),
                    "review_id": s1_task.get("review_id"),
                    "revision": s1_task.get("revision"),
                    "state": s1_task.get("state"),
                },
            },
            "queue_status": queue.status_code,
            "queue_status_query": "pending_review",
            "queue_count": len(pending),
            "queue": [
                {
                    "review_id": item.get("review_id"),
                    "task_id": item.get("task_id"),
                    "scenario": item.get("scenario_key"),
                    "revision": item.get("revision"),
                    "submitter_id": item.get("submitter_id"),
                }
                for item in pending
            ],
        }
        Path(args.out).write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
