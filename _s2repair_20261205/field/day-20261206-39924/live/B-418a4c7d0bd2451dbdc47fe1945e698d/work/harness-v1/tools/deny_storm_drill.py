"""拒绝风暴护栏取证：`GOV_MAX_DENIES` + 编排层「拒绝即终止」。

结论先行：该能力**已在 P0-04 / E144 实现**（`plugins/gov-pre-execute/lib/index.js`），
本脚本不重复造护栏，只做两件事：
1. 复跑既有 `plugins/gov-pre-execute/test/deny_guard.test.js`（9 条）；
2. 用同一插件跑一个可复现的连续 deny 场景：阈值 N 内第 N 次拒绝立即
   `cancel`/`DENY_LIMIT_REACHED` 并调用 `agent.cancel()`，之后会话 `tripped`，
   任何调用直接 `cancel`/`SESSION_TRIPPED` 且不再派发（`next` 不调用）；
   审计落盘（`GOV_EXEC_AUDIT_PATH`）含 `enforcement=cancel`、`tripped=true`、
   `code=DENY_LIMIT_REACHED` 与 `event=guard-abort`。

口径说明：L1 审计行**没有**一个名为 `blocked` 的字段；“审计落 blocked”在本项目
指 `tripped=true` + `enforcement=cancel`（会话被护栏阻断）这一组合，本脚本按该口径
断言，**不伪造** `blocked` 字段。

用法
----
    python tools/deny_storm_drill.py
    python tools/deny_storm_drill.py --max-denies 3 --calls 5 --json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugins" / "gov-pre-execute"
PLUGIN_ENTRY = PLUGIN_DIR / "lib" / "index.js"
POLICY_JSON = ROOT / "spike" / "m2-pre-execute" / "policy" / "e2e-policy.rules.json"
DEFAULT_OUT = ROOT / "_wp11_gw" / "raw" / "deny-storm.json"

HARNESS_JS = r"""
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const { apply } = await import(process.env.DRILL_PLUGIN_URL);

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'gov-deny-drill-'));
const auditPath = path.join(tmp, 'audit.ndjson');
process.env.GOV_POLICY_JSON = process.env.DRILL_POLICY_JSON;
process.env.GOV_SUBJECT_JSON = JSON.stringify({ roles: ['clerk'], clearance: 'public', tenant_id: 't1' });
process.env.GOV_EXEC_AUDIT_PATH = auditPath;
process.env.GOV_MAX_TOOL_CALLS = '50';
process.env.GOV_MAX_DENIES = String(process.env.DRILL_MAX_DENIES);
delete process.env.GOV_ABORT_MODE;

let handler = null;
apply({ on: (name, fn) => { if (name === 'tools/pre-execute') handler = fn; } });
if (!handler) throw new Error('plugin did not subscribe to tools/pre-execute');

const cancels = [];
const concludes = [];
const agent = {
  session: { id: 's-deny-drill' },
  cancel: (cause, options) => { cancels.push({ cause, options }); },
  ctx: { agents: new Map() },
};
const calls = [];
const total = Number(process.env.DRILL_CALLS);
for (let i = 0; i < total; i += 1) {
  let dispatched = false;
  const exec = {
    name: 'write',
    callId: `c${i}`,
    arguments: { file_path: 'x', content: 'y' },
    agent,
    concludeTurn: () => { concludes.push(true); },
  };
  const out = handler(exec, () => { dispatched = true; return 'NEXT_DISPATCHED'; });
  calls.push({
    index: i,
    kind: out && out.kind,
    code: out && out.info && out.info.code,
    deny_count: out && out.info && out.info.deny_count,
    tripped: out && out.info && out.info.tripped,
    abort_mode: out && out.info && out.info.abort_mode,
    dispatched,
  });
}

const audit = fs.existsSync(auditPath)
  ? fs.readFileSync(auditPath, 'utf8').split('\n').filter(Boolean).map((line) => JSON.parse(line))
  : [];
const decisions = audit.filter((row) => !row.event);
const guardAborts = audit.filter((row) => row.event === 'guard-abort');

console.log(JSON.stringify({
  max_denies: Number(process.env.DRILL_MAX_DENIES),
  calls,
  cancels,
  concludes: concludes.length,
  audit_path: auditPath,
  decisions,
  guard_aborts: guardAborts,
  audit_rows: audit.length,
}, null, 2));
"""


def run_plugin_tests(timeout_s: float = 120.0) -> dict[str, Any]:
    """复跑插件自带 deny_guard 测试（9 条）。"""
    try:
        completed = subprocess.run(
            ["node", "--test", "test/deny_guard.test.js"],
            cwd=str(PLUGIN_DIR),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except FileNotFoundError:
        return {"ok": False, "reason": "node not found", "tests": 0, "passed": 0, "failed": 0}
    text = (completed.stdout or "") + "\n" + (completed.stderr or "")
    counts: dict[str, int] = {}
    for key in ("tests", "pass", "fail", "skipped", "todo"):
        match = re.search(rf"^. {key} (\d+)$", text, re.MULTILINE)
        if match:
            counts[key] = int(match.group(1))
    return {
        "ok": completed.returncode == 0 and counts.get("fail", 1) == 0 and counts.get("pass", 0) > 0,
        "exit_code": completed.returncode,
        "tests": counts.get("tests", 0),
        "passed": counts.get("pass", 0),
        "failed": counts.get("fail", 0),
        "skipped": counts.get("skipped", 0),
        "tail": "\n".join((text or "").strip().splitlines()[-4:]),
    }


def run_drill(*, max_denies: int = 3, calls: int = 5, timeout_s: float = 120.0) -> dict[str, Any]:
    """连续 deny 场景：断言阈值内终止、trip 后不再派发、审计可取证。"""
    if max_denies < 1:
        raise ValueError("max_denies must be >= 1")
    if calls <= max_denies:
        raise ValueError("calls must be > max_denies (need post-trip calls)")

    plugin_url = PLUGIN_ENTRY.resolve().as_uri()
    with tempfile.TemporaryDirectory(prefix="gov-deny-src-") as tmp:
        harness = Path(tmp) / "deny_harness.mjs"
        harness.write_text(HARNESS_JS, encoding="utf-8")
        env = dict(os.environ)
        env.update(
            {
                "DRILL_PLUGIN_URL": plugin_url,
                "DRILL_POLICY_JSON": str(POLICY_JSON),
                "DRILL_MAX_DENIES": str(max_denies),
                "DRILL_CALLS": str(calls),
            }
        )
        completed = subprocess.run(
            ["node", str(harness)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
        )
    if completed.returncode != 0:
        raise RuntimeError(
            f"deny harness failed (exit {completed.returncode}): "
            f"{(completed.stderr or '').strip().splitlines()[-3:]}"
        )
    payload = json.loads(completed.stdout)

    problems: list[str] = []
    rows = payload["calls"]
    for row in rows[: max_denies - 1]:
        if row["kind"] != "deny" or row["dispatched"]:
            problems.append(f"call {row['index']}: expected deny without dispatch, got {row!r}")
        if row["deny_count"] != row["index"] + 1:
            problems.append(f"call {row['index']}: deny_count={row['deny_count']}")
    threshold = rows[max_denies - 1]
    if threshold["kind"] != "cancel" or threshold["code"] != "DENY_LIMIT_REACHED":
        problems.append(f"threshold call: expected cancel/DENY_LIMIT_REACHED, got {threshold!r}")
    if threshold["tripped"] is not True:
        problems.append("threshold call must set tripped=true")
    if threshold["dispatched"]:
        problems.append("threshold call must not dispatch")
    for row in rows[max_denies:]:
        if row["kind"] != "cancel" or row["code"] != "SESSION_TRIPPED":
            problems.append(f"post-trip call {row['index']}: expected SESSION_TRIPPED, got {row!r}")
        if row["dispatched"]:
            problems.append(f"post-trip call {row['index']} must not dispatch")
    if len(payload["cancels"]) != 1:
        problems.append(f"agent.cancel called {len(payload['cancels'])} times, expected 1")
    if payload["concludes"] < 1:
        problems.append("concludeTurn was not attempted")
    decisions = payload["decisions"]
    if len(decisions) != calls:
        problems.append(f"audit decisions={len(decisions)}, expected {calls}")
    tripped_rows = [r for r in decisions if r.get("tripped") is True]
    if not tripped_rows:
        problems.append("audit has no tripped=true row")
    if not any(r.get("enforcement") == "cancel" and r.get("code") == "DENY_LIMIT_REACHED" for r in decisions):
        problems.append("audit missing enforcement=cancel + DENY_LIMIT_REACHED")
    if not payload["guard_aborts"]:
        problems.append("audit missing event=guard-abort")
    elif payload["guard_aborts"][0].get("at") != "threshold":
        problems.append(f"guard-abort.at={payload['guard_aborts'][0].get('at')!r}, expected 'threshold'")

    summary = {
        "drill": "deny_storm",
        "capability_owner": "P0-04 / E144 (plugins/gov-pre-execute)",
        "note": "本脚本只复跑既有护栏，不重复实现；“blocked”按 tripped=true + enforcement=cancel 口径",
        "max_denies": max_denies,
        "calls": calls,
        "calls_result": rows,
        "cancel_count": len(payload["cancels"]),
        "conclude_turn_count": payload["concludes"],
        "audit_decisions": len(decisions),
        "audit_guard_aborts": payload["guard_aborts"],
        "audit_rows_sample": decisions[-1] if decisions else None,
        "plugin_tests": run_plugin_tests(),
        "problems": problems,
        "ok": not problems,
    }
    if not summary["plugin_tests"]["ok"]:
        summary["problems"].append(f"plugin deny_guard tests failed: {summary['plugin_tests']}")
        summary["ok"] = False
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GOV_MAX_DENIES 拒绝风暴护栏取证")
    parser.add_argument("--max-denies", type=int, default=3)
    parser.add_argument("--calls", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)

    try:
        summary = run_drill(max_denies=args.max_denies, calls=args.calls)
    except Exception as exc:  # noqa: BLE001
        print(f"[deny-storm] FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            f"[deny-storm] {'PASS' if summary['ok'] else 'FAIL'} "
            f"max_denies={summary['max_denies']} calls={summary['calls']} "
            f"cancel_at={summary['max_denies']} cancel_count={summary['cancel_count']} "
            f"audit_decisions={summary['audit_decisions']} "
            f"plugin_tests={summary['plugin_tests']['passed']}/{summary['plugin_tests']['tests']}"
        )
        print(f"[deny-storm] audit: {out}")
        if summary["problems"]:
            for problem in summary["problems"]:
                print(f"  ! {problem}", file=sys.stderr)
    return 0 if summary["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
