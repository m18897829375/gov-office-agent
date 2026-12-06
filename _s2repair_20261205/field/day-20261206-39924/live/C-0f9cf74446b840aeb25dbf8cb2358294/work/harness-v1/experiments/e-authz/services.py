#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""启停 B/D 两臂的本地服务（OPA / OpenFGA），并做健康检查。

用法：
  python services.py start opa
  python services.py start openfga
  python services.py stop
  python services.py status
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = HERE / "bin"
RUN = HERE / "env" / "pids.json"
LOG = HERE / "env" / "logs"


def find_binary(prefix: str) -> Path | None:
    if not BIN.is_dir():
        return None
    for p in sorted(BIN.glob(f"{prefix}*")):
        if p.suffix in (".exe", "") and p.is_file():
            return p
    return None


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 500
    except urllib.error.HTTPError as exc:
        return 200 <= exc.code < 500
    except Exception:
        return False


def wait_ok(url: str, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if http_ok(url):
            return True
        time.sleep(0.4)
    return False


def start_opa() -> dict:
    exe = find_binary("opa")
    if exe is None:
        return {"status": "unavailable", "reason": "opa binary not found"}
    policy = HERE / "policy" / "opa.rego"
    if not policy.is_file():
        sys.path.insert(0, str(HERE / "arms"))
        from opa_arm import OpaArm
        OpaArm.write_policy(policy)
    LOG.mkdir(parents=True, exist_ok=True)
    out = (LOG / "opa.out.log").open("wb")
    proc = subprocess.Popen(
        [str(exe), "run", "--server", "--addr", "127.0.0.1:8181", str(policy)],
        stdout=out, stderr=subprocess.STDOUT,
    )
    ok = wait_ok("http://127.0.0.1:8181/health", 30)
    return {"status": "ok" if ok else "start_failed", "pid": proc.pid,
            "exe": exe.name, "policy": str(policy), "healthy": ok}


def start_openfga() -> dict:
    exe = find_binary("openfga")
    if exe is None:
        return {"status": "unavailable", "reason": "openfga binary not found"}
    LOG.mkdir(parents=True, exist_ok=True)
    out = (LOG / "openfga.out.log").open("wb")
    attempts = [
        [str(exe), "run", "--datastore-engine", "memory",
         "--http-addr", "127.0.0.1:8080", "--grpc-addr", "127.0.0.1:8081",
         "--playground-enabled=false"],
        [str(exe), "run", "--datastore-engine", "memory",
         "--http-addr", "127.0.0.1:8080", "--grpc-addr", "127.0.0.1:8081"],
        [str(exe), "run", "--datastore-engine", "memory"],
    ]
    for args in attempts:
        proc = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT)
        ok = wait_ok("http://127.0.0.1:8080/healthz", 30)
        if ok:
            return {"status": "ok", "pid": proc.pid, "exe": exe.name,
                    "args": args, "healthy": True}
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    return {"status": "start_failed", "exe": exe.name}


def main(argv: list[str]) -> int:
    RUN.parent.mkdir(parents=True, exist_ok=True)
    state = json.loads(RUN.read_text(encoding="utf-8")) if RUN.is_file() else {}
    cmd = argv[0] if argv else "status"
    if cmd == "start":
        which = argv[1] if len(argv) > 1 else "opa"
        rec = start_opa() if which == "opa" else start_openfga()
        state[which] = rec
        RUN.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(rec, ensure_ascii=False))
        return 0 if rec.get("status") == "ok" else 1
    if cmd == "stop":
        import os
        import signal
        for k, rec in state.items():
            pid = rec.get("pid")
            if not pid:
                continue
            try:
                os.kill(pid, signal.SIGTERM)
                print(f"stopped {k} pid={pid}")
            except Exception as exc:  # noqa: BLE001
                print(f"{k} pid={pid}: {exc}")
        RUN.write_text("{}", encoding="utf-8")
        return 0
    print(json.dumps({"state": state,
                      "opa_bin": str(find_binary('opa')),
                      "fga_bin": str(find_binary('openfga'))}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
