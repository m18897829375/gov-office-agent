#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""API 进程入口（systemd 用）。

    python deploy/serve_api.py --state-dir /var/lib/gov --host 127.0.0.1 --port 8080

环境变量：
    GOV_STATE_DIR     状态目录（默认 ./run）
    GOV_POLICY        policy.yaml 路径（默认 <app>/harness-v1/policy/policy.yaml）
    GOV_API_KEYS      JSON: api-key -> subject claims（**必须**，否则拒绝启动）
    GOV_API_DEV_SUBJECT=1  开发态允许 X-Subject-JSON 直传（默认关）
    GOV_PDP           builtin|opa（默认 builtin）
    GOV_OPA_URL       OPA 地址（GOV_PDP=opa 时必需）
    GOV_DSH_PROFILE       启动前供应链闸门要检查的 DSH profile（**必须**）
    GOV_SUPPLY_ALLOWLIST  供应链 allowlist 路径（**必须**）
    GOV_SUPPLY_SNAPSHOT   工具清单快照（可选；给了就校验工具描述哈希）

启动顺序（**绑定端口之前**，按 fail-closed 排列）：
    1. 供应链闸门（未授权 MCP server / 脚本哈希漂移 / 工具描述漂移）→ exit 2；
    2. API key 预检 → exit 2；
    3. 建 runtime，然后才 uvicorn 监听端口。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _prepend(paths: list[Path]) -> None:
    for p in reversed(paths):
        sys.path.insert(0, str(p))


def _supply_gate(hv: Path) -> int | None:
    """启动前供应链闸门。通过返回 None；拒绝返回退出码 2。"""
    profile = os.environ.get("GOV_DSH_PROFILE", "").strip()
    allowlist = os.environ.get("GOV_SUPPLY_ALLOWLIST", "").strip()
    snapshot = os.environ.get("GOV_SUPPLY_SNAPSHOT", "").strip()
    if not profile or not allowlist:
        print(
            "[serve_api] REFUSING TO START: supply chain gate is mandatory "
            "(set GOV_DSH_PROFILE and GOV_SUPPLY_ALLOWLIST; "
            "optionally GOV_SUPPLY_SNAPSHOT for tool-description hashes)",
            file=sys.stderr,
        )
        return 2

    _prepend([hv])
    try:
        from supply.startup_guard import SupplyViolation, guard_or_raise
    except Exception as exc:  # noqa: BLE001 - 闸门本身加载失败也必须 fail-closed
        print(
            f"[serve_api] REFUSING TO START: cannot load supply gate: {exc}",
            file=sys.stderr,
        )
        return 2

    try:
        rep = guard_or_raise(profile, allowlist, snapshot or None)
    except SupplyViolation as exc:
        print("[serve_api] supply chain gate BLOCKED: refusing to start", file=sys.stderr)
        print(str(exc), file=sys.stderr)
        return 2

    print(
        f"[serve_api] supply gate PASS servers={rep.checked.get('servers_checked', 0)} "
        f"tools={rep.checked.get('tools_checked', 0)}"
    )
    return None


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve()
    app_root = here.parents[1]                 # <target>/app
    hv = app_root / "harness-v1"
    if not hv.is_dir():
        # 仓库内直接跑：<repo>/harness-v1/deploy/serve_api.py
        hv = app_root
    _prepend([hv, hv / "src"])

    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=os.environ.get("GOV_STATE_DIR", str(Path.cwd() / "run")))
    ap.add_argument("--host", default=os.environ.get("GOV_API_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("GOV_API_PORT", "8080")))
    ap.add_argument("--log-level", default=os.environ.get("GOV_LOG_LEVEL", "info"))
    args = ap.parse_args(argv)

    # ---- 1. 供应链闸门（在任何监听/建 runtime 之前）----
    blocked = _supply_gate(hv)
    if blocked is not None:
        return blocked

    keys_raw = os.environ.get("GOV_API_KEYS", "").strip()
    dev = os.environ.get("GOV_API_DEV_SUBJECT") == "1"
    if not keys_raw and not dev:
        print(
            "[serve_api] REFUSING TO START: GOV_API_KEYS is empty "
            "(set api keys, or explicitly set GOV_API_DEV_SUBJECT=1 for a dev box)",
            file=sys.stderr,
        )
        return 2

    from gov_harness.cli import build_runtime  # noqa: E402
    from api.app import create_app              # noqa: E402

    state_dir = Path(args.state_dir).resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    rt = build_runtime(state_dir)
    app = create_app(rt)

    import uvicorn  # noqa: E402

    print(f"[serve_api] state={state_dir} policy_fp={getattr(rt.policy, 'fingerprint', '?')}")
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
