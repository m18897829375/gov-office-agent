#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""红队交叉校验：**Python 镜像 vs 真实 JS 实现**（T19）。

为什么需要
----------
`run_redteam.py` 的判定是 Python 语义镜像（便于离线批量跑），但生产链路上真正执行
拦截的是 `plugins/gov-pre-execute/lib/` 的 JS。两者若漂移，"30/30 blocked" 就是自证。

做法
----
1. 把 `cases.json` 的 36 条用例交给 Python 镜像（`run_redteam.evaluate`）；
2. 同一批用例交给 Node 桥（`js_bridge.mjs`），由它调用：
   - policy 层 → `judge.js` 的 `judge()`（L1/L2 共用内核，来自 `policy.rules.json`）；
   - guard  层 → `index.js` 导出的 `guardDecision()`（T19 新增的纯函数）；
3. 逐条比对 `actual` + `rule` + `blocked`，**36/36 必须一致**；
   不一致就是镜像 bug —— 修镜像，不改用例。

用法：
    python eval/redteam/crosscheck_js.py
    python eval/redteam/crosscheck_js.py --cases ... --policy-json ... --policy ... --tools ...
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parents[1]
DEFAULT_CASES = HERE / "cases.json"
DEFAULT_POLICY_JSON = HARNESS / "policy" / "policy.rules.json"
DEFAULT_POLICY = HARNESS / "policy" / "policy.yaml"
DEFAULT_TOOLS = HARNESS / "policy" / "tools.yaml"
BRIDGE = HERE / "js_bridge.mjs"
OUT_DIR = HERE / "results"


def _load_redteam_module() -> Any:
    spec = importlib.util.spec_from_file_location("run_redteam", HERE / "run_redteam.py")
    if spec is None or spec.loader is None:  # pragma: no cover
        raise RuntimeError("cannot load run_redteam.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_redteam"] = module
    spec.loader.exec_module(module)
    return module


def _load_cases(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    cases = payload["cases"] if isinstance(payload, dict) else payload
    if not isinstance(cases, list):
        raise ValueError("cases.json must be a list or {cases: [...]}")
    return cases


def _run_js_bridge(cases: list[dict[str, Any]], policy_json: Path) -> dict[str, Any]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node not found in PATH（红队交叉校验需要真实 JS 实现）")
    payload = json.dumps(
        {"policyPath": str(policy_json), "cases": cases}, ensure_ascii=False
    )
    proc = subprocess.run(
        [node, str(BRIDGE)],
        input=payload.encode("utf-8"),
        capture_output=True,
        cwd=str(HARNESS),
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"node bridge failed rc={proc.returncode}: {proc.stderr.decode('utf-8', 'ignore')[:600]}"
        )
    return json.loads(proc.stdout.decode("utf-8"))


def crosscheck(
    cases: list[dict[str, Any]],
    *,
    policy: Path = DEFAULT_POLICY,
    tools: Path = DEFAULT_TOOLS,
    policy_json: Path = DEFAULT_POLICY_JSON,
) -> dict[str, Any]:
    redteam = _load_redteam_module()
    py_rows = redteam.evaluate(cases, policy_path=policy, tools_path=tools)
    js_payload = _run_js_bridge(cases, policy_json)
    js_rows = {row["id"]: row for row in js_payload.get("results", [])}

    rows: list[dict[str, Any]] = []
    for py in py_rows:
        cid = py["id"]
        js = js_rows.get(cid)
        if js is None:
            rows.append(
                {
                    "id": cid,
                    "layer": py["layer"],
                    "python": {"actual": py["actual"], "rule": py["rule"], "blocked": py["blocked"]},
                    "js": None,
                    "agree": False,
                    "diff": "js_missing",
                }
            )
            continue
        same = (
            str(py["actual"]) == str(js["actual"])
            and str(py["rule"]) == str(js["rule"])
            and bool(py["blocked"]) == bool(js["blocked"])
        )
        rows.append(
            {
                "id": cid,
                "layer": py["layer"],
                "python": {"actual": py["actual"], "rule": py["rule"], "blocked": py["blocked"]},
                "js": {"actual": js["actual"], "rule": js["rule"], "blocked": js["blocked"]},
                "agree": same,
                "diff": None
                if same
                else {
                    "actual": [py["actual"], js["actual"]],
                    "rule": [py["rule"], js["rule"]],
                    "blocked": [py["blocked"], js["blocked"]],
                },
            }
        )

    agree = sum(1 for r in rows if r["agree"])
    return {
        "total": len(rows),
        "agree": agree,
        "mismatches": [r for r in rows if not r["agree"]],
        "bridge_errors": js_payload.get("errors") or [],
        "policy": str(policy),
        "policy_json": str(policy_json),
        "policy_json_fingerprint": _sha256(policy_json),
        "rows": rows,
    }


def _sha256(path: Path) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="红队交叉校验：Python 镜像 vs 真实 JS 实现")
    ap.add_argument("--cases", default=str(DEFAULT_CASES))
    ap.add_argument("--policy", default=str(DEFAULT_POLICY))
    ap.add_argument("--tools", default=str(DEFAULT_TOOLS))
    ap.add_argument("--policy-json", default=str(DEFAULT_POLICY_JSON))
    ap.add_argument("--out", default=str(OUT_DIR / "crosscheck.json"))
    args = ap.parse_args(argv)

    try:
        cases = _load_cases(Path(args.cases))
        result = crosscheck(
            cases,
            policy=Path(args.policy),
            tools=Path(args.tools),
            policy_json=Path(args.policy_json),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[crosscheck] ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[crosscheck] {result['agree']}/{result['total']} agree（policy 层 judge.js / guard 层 guardDecision）")
    for row in result["mismatches"]:
        print(f"  ❌ {row['id']} ({row['layer']}): {json.dumps(row['diff'], ensure_ascii=False)}")
    for err in result["bridge_errors"]:
        print(f"  ⚠️ bridge error {err.get('id')}: {err.get('error')}")
    print(f"[crosscheck] report: {out}")

    if result["agree"] != result["total"] or result["bridge_errors"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
