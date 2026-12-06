#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K 臂 B（Temporal）的工作负载与 worker。

同一个三步工作负载：
  1) read_doc（可重放）
  2) write_claim（副作用；崩溃点：写完后 os._exit(9) 杀掉 worker）
  3) confirm（确认）

幂等：activity 用 `O_EXCL` 抢 claim 文件，抢到才写账本；重试时 claim 已存在 → 直接返回 dedup。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy
from temporalio.worker import Worker

TASK_QUEUE = "k-durable-queue"
BASE = Path(os.environ.get("K_BASE", "/root/autodl-tmp/harness-k-durable"))


def _dirs() -> tuple[Path, Path, Path]:
    work = BASE / "runs" / os.environ.get("K_ROUND", "r1")
    work.mkdir(parents=True, exist_ok=True)
    return work, work / "ledger.ndjson", work / "claim.lock"


@activity.defn
async def read_doc(step: int) -> str:
    return f"doc-read-{step}"


@activity.defn
async def write_claim(text: str) -> dict[str, Any]:
    _, ledger, claim = _dirs()
    try:
        fd = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return {"dedup": True, "ledger_lines": len(ledger.read_text(encoding="utf-8").splitlines())}
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("claimed\n")
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"text": text}, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    if os.environ.get("K_CRASH_ON_WRITE") == "1":
        # 模拟 worker 崩溃：副作用已落盘、activity 尚未返回
        os._exit(9)
    return {"dedup": False, "ledger_lines": len(ledger.read_text(encoding="utf-8").splitlines())}


@activity.defn
async def confirm(step: int) -> str:
    return f"confirmed-{step}"


@workflow.defn
class KWorkflow:
    @workflow.run
    async def run(self, payload: str) -> dict[str, Any]:
        opts = {
            "start_to_close_timeout": dt.timedelta(seconds=2),
            "retry_policy": RetryPolicy(
                maximum_attempts=4, initial_interval=dt.timedelta(milliseconds=100)
            ),
        }
        r1 = await workflow.execute_activity(read_doc, 1, **opts)
        r2 = await workflow.execute_activity(write_claim, payload, **opts)
        r3 = await workflow.execute_activity(confirm, 3, **opts)
        return {"steps": [r1, r2, r3]}


async def run_worker(address: str) -> None:
    client = await Client.connect(address)
    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[KWorkflow],
        activities=[read_doc, write_claim, confirm],
    )
    await worker.run()


if __name__ == "__main__":
    address = os.environ.get("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    asyncio.run(run_worker(address))
