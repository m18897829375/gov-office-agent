#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""启动前供应链闸门：违规即拒绝启动（fail-closed）。

用途
----
`deploy/serve_api.py`（或任何常驻进程）在绑定端口**之前**调用本模块：

    from startup_guard import guard_or_raise
    guard_or_raise(profile=..., allowlist=..., snapshot=...)

不满足就抛 `SupplyViolation`（带逐条原因），进程不启动。

**本文件不修改 `deploy/serve_api.py`**：接线由部署方在下一个变更里做
（见 `supply/README.md`「接线说明」），避免本任务越界改动 deploy。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from audit_supply import (  # noqa: E402
    DEFAULT_ALLOWLIST,
    EXIT_INPUT_ERROR,
    EXIT_OK,
    EXIT_VIOLATION,
    Report,
    SupplyInputError,
    audit,
)

EXIT_GUARD_BLOCKED = 2


class SupplyViolation(RuntimeError):
    """profile/allowlist 未通过供应链检查。"""

    def __init__(self, report: Report) -> None:
        self.report = report
        lines = [f"{v['code']} [{v['server']}] {v['detail']}" for v in report.violations]
        super().__init__("supply chain check failed:\n  " + "\n  ".join(lines))


def guard(
    profile: str | Path,
    allowlist: str | Path = DEFAULT_ALLOWLIST,
    snapshot: str | Path | None = None,
) -> Report:
    """跑检查并返回报告（不抛错，便于调用方记录）。"""
    return audit(Path(profile), Path(allowlist), Path(snapshot) if snapshot else None)


def guard_or_raise(
    profile: str | Path,
    allowlist: str | Path = DEFAULT_ALLOWLIST,
    snapshot: str | Path | None = None,
) -> Report:
    rep = guard(profile, allowlist, snapshot)
    if not rep.ok:
        raise SupplyViolation(rep)
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="启动前供应链闸门（违规 exit 2）")
    ap.add_argument("--profile", required=True)
    ap.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST))
    ap.add_argument("--snapshot", default="")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    try:
        rep = guard(args.profile, args.allowlist, args.snapshot or None)
    except SupplyInputError as exc:
        print(f"[startup-guard] INPUT-ERROR (fail-closed): {exc}", file=sys.stderr)
        return EXIT_GUARD_BLOCKED

    if args.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))

    if rep.ok:
        print(f"[startup-guard] PASS  ({rep.checked.get('servers_checked', 0)} servers, "
              f"{rep.checked.get('tools_checked', 0)} tools)")
        return EXIT_OK

    print("[startup-guard] BLOCKED: refusing to start", file=sys.stderr)
    for v in rep.violations:
        print(f"  - {v['code']} [{v['server']}] {v['detail']}", file=sys.stderr)
    return EXIT_GUARD_BLOCKED


if __name__ == "__main__":
    raise SystemExit(main())
