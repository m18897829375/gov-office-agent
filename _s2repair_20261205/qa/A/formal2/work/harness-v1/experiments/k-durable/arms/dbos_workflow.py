#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K 臂 C（DBOS Transact 3.x + SQLite system database）的三步工作负载。

- `K_CRASH_ON_WRITE=1`：第 2 步副作用落盘后 `os._exit(9)`（模拟进程崩溃）
- 恢复：新进程 `DBOS.launch()` 会自动恢复未完成的 workflow；第 3 步写 `done.txt` 作为完成标记
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from dbos import DBOS, DBOSConfig

BASE = Path(os.environ.get("K_BASE", "/root/autodl-tmp/harness-k-durable"))
ROUND = os.environ.get("K_ROUND", "dbos-r1")


def _dirs() -> tuple[Path, Path, Path, Path]:
    work = BASE / "runs" / ROUND
    work.mkdir(parents=True, exist_ok=True)
    return work, work / "ledger.ndjson", work / "claim.lock", work / "done.txt"


def configure() -> None:
    dbpath = (BASE / "dbos" / f"{ROUND}.sqlite").resolve()
    DBOS(
        config=DBOSConfig(
            name="k-durable-dbos",
            system_database_url=f"sqlite:///{dbpath.as_posix()}",
        )
    )


@DBOS.step()
def read_doc(step: int) -> str:
    return f"doc-read-{step}"


@DBOS.step()
def write_claim(text: str) -> dict:
    _, ledger, claim, _ = _dirs()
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
        os._exit(9)
    return {"dedup": False, "ledger_lines": len(ledger.read_text(encoding="utf-8").splitlines())}


@DBOS.step()
def confirm(step: int) -> str:
    _, _, _, done = _dirs()
    done.write_text(f"confirmed-{step}\n", encoding="utf-8")
    return f"confirmed-{step}"


@DBOS.workflow()
def k_workflow(payload: str) -> dict:
    return {
        "steps": [read_doc(1), write_claim(payload), confirm(3)],
    }


def _ensure_dbdir() -> None:
    (BASE / "dbos").mkdir(parents=True, exist_ok=True)


def main() -> int:
    _ensure_dbdir()
    configure()
    DBOS.launch()
    mode = os.environ.get("K_MODE", "run")
    if mode == "run":
        result = k_workflow(os.environ.get("K_PAYLOAD", "dbos-payload"))
        print(json.dumps({"mode": "run", "result": result}, ensure_ascii=False))
    else:
        # recover 模式：launch() 已触发恢复，等到 done.txt 出现即视为完成
        _, _, _, done = _dirs()
        import time

        deadline = time.time() + 60
        while time.time() < deadline and not done.exists():
            time.sleep(0.05)
        print(json.dumps({"mode": "recover", "done": done.exists()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
