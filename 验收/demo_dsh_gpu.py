#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""现场演示：项目 API ↔ DSH ↔ MCP ↔ 网关（真实 GPU 模型）。

只做一件事：向项目 API 提交一个 S2 任务，触发**一次真实 DSH headless 会话**，
然后把「提示词 → 模型工具调用 → MCP→HTTP → 落盘产物 → 审计 → GPU 计数」按顺序打印。

用法（在 harness-v1 目录下，GPU/隧道已就绪）：
    python ../验收/demo_dsh_gpu.py
不联网；除 6017 /metrics 外不访问外部。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "harness-v1"
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from api.app import create_app  # noqa: E402
from api.scenarios import ScenarioOptions  # noqa: E402
from gov_harness.cli import build_runtime  # noqa: E402
from scenarios.e2e.run_e2e import (  # noqa: E402
    CLERK,
    DEV_KEYS,
    SCENARIO_POLICY,
    SystemClock,
    serve_uvicorn,
)
from scenarios.dsh_generator import DSHGenerator  # noqa: E402

OUT = Path(__file__).resolve().parent / "tmp" / f"demo-{time.strftime('%Y%m%d-%H%M%S')}"
RUN_DIR = OUT
RUNTIME = OUT / "runtime"
GPU = "http://127.0.0.1:6017"


def gpu_counts() -> dict[str, float]:
    try:
        text = httpx.get(f"{GPU}/metrics", timeout=5).text
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}
    out: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#") or "{" not in line:
            continue
        name = line.split("{")[0]
        try:
            value = float(line.rsplit(" ", 1)[1])
        except (ValueError, IndexError):
            continue
        if name == "vllm:num_requests_running":
            out[name] = value
        elif name in ("vllm:prompt_tokens_total", "vllm:generation_tokens_total"):
            out[name] = value
        elif name == "vllm:request_success_total" and 'finished_reason="stop"' in line:
            out["request_success(stop)"] = value
    return out


def hr(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def main() -> int:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    holder: dict[str, object] = {}
    opts = ScenarioOptions(generator_factory=lambda _rt: holder["generator"])
    rt = build_runtime(RUNTIME, clock=SystemClock(), policy_path=SCENARIO_POLICY)
    app = create_app(rt, api_keys=DEV_KEYS, openapi_out=None, scenario_options=opts)

    hr("① GPU 引擎（提交前）")
    before = gpu_counts()
    print(json.dumps(before, ensure_ascii=False))

    with serve_uvicorn(app) as base_url:
        print(f"\n项目 HTTP API 已起：{base_url}")
        with httpx.Client(base_url=base_url, timeout=600.0) as client:
            gen = DSHGenerator(
                client,
                run_dir=RUN_DIR,
                api_base=base_url,
                python_exe=sys.executable,
                profile="biz",
                dsh_home=ROOT / "dsh" / "dsh-home",
                timeout_s=300,
                session_tag="demo",
            )
            holder["generator"] = gen

            s2 = gen.samples("S2")
            hr("② 向项目 API 提交 S2 任务（会触发一次真实 DSH 会话）")
            print("POST /v1/scenarios/tasks  body.scenario=S2  assemble=false")
            t0 = time.time()
            resp = client.post(
                "/v1/scenarios/tasks",
                json={"scenario": "S2", "input": s2["input"], "assemble": False},
                headers={**CLERK, "Idempotency-Key": "demo-create-1"},
            )
            dt = time.time() - t0
            print(f"→ HTTP {resp.status_code}，耗时 {dt:.1f}s")
            task = resp.json()
            task_id = task.get("task_id")
            print(f"→ task_id={task_id}  head.revision={task.get('head', {}).get('revision')}")

            sess = sorted((RUN_DIR / "dsh").glob("*"), key=lambda p: p.stat().st_mtime)
            if not sess:
                print("没有 DSH 会话目录（e2e 未跑到 DSH？）")
                return 3
            sdir = sess[-1]
            meta = json.loads((sdir / "meta.json").read_text(encoding="utf-8"))
            hr("③ DSH 会话（真实模型 + 工具调用）")
            print(f"会话目录：{sdir.relative_to(RUN_DIR)}")
            print(
                f"profile={meta.get('profile')} model={meta.get('model', 'moe-a3b')} "
                f"耗时={meta.get('elapsed_s')}s 事件={meta.get('events')} "
                f"写工具={meta.get('write_tools')}"
            )
            print(f"DSH 可执行：{meta.get('dsh_exe')}")
            prompt = (sdir / "prompt.txt").read_text(encoding="utf-8", errors="replace")
            print("\n--- 发给 DSH 的提示词（前 700 字）---")
            print(prompt[:700].replace("\n", " ⏎ "))
            print("\n--- 事件流（模型动作）---")
            for line in (sdir / "events.jsonl").read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                t = ev.get("type")
                if t == "tool_call":
                    name = ev.get("tool") or ev.get("name")
                    args = ev.get("input") or ev.get("args")
                    s = json.dumps(args, ensure_ascii=False) if isinstance(args, (dict, list)) else str(args)
                    dsh = ""
                    if isinstance(args, dict) and isinstance(args.get("_dsh"), dict):
                        dsh = f"  _dsh={json.dumps(args['_dsh'], ensure_ascii=False)}"
                    print(f"[tool_call]   {name}  {s[:180]}{dsh}")
                elif t == "tool_result":
                    r = ev.get("result")
                    s = json.dumps(r, ensure_ascii=False) if isinstance(r, (dict, list)) else str(r)
                    print(f"[tool_result] status={ev.get('status')} {s[:180]}")
                elif t == "text":
                    print(f"[text]        {str(ev.get('text'))[:120]}")

            hr("④ MCP → HTTP（工具如何落到项目 API）")
            links = RUN_DIR / "mcp-links.ndjson"
            for line in links.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                print(
                    f"[{row.get('tool')}] → http_status={row.get('http_status')} "
                    f"req={row.get('http_request_id')} 会话={row.get('dsh_session_id')} "
                    f"call={row.get('dsh_call_id')} join={row.get('join_kind')}"
                )

            hr("⑤ 项目落盘产物（人能读）")
            drafts = sorted((RUNTIME / "artifacts").glob(f"{task_id}/r*/draft.md"))
            if drafts:
                text = drafts[-1].read_text(encoding="utf-8")
                print(f"文件：{drafts[-1].relative_to(RUNTIME)}（{len(text)} 字）")
                print("\n".join(text.splitlines()[:12]))
            else:
                print("未找到 draft.md")

            hr("⑥ 审计与版本来源")
            audit = (RUNTIME / "audit.jsonl").read_text(encoding="utf-8").splitlines()
            print(f"runtime/audit.jsonl 行数={len([x for x in audit if x.strip()])}")
            review = (RUNTIME / "review_audit.jsonl").read_text(encoding="utf-8").splitlines()
            print(f"runtime/review_audit.jsonl 行数={len([x for x in review if x.strip()])}")
            print(f"exec-audit.ndjson 存在={(RUN_DIR / 'exec-audit.ndjson').is_file()}  "
                  f"approval-audit.ndjson 存在={(RUN_DIR / 'approval-audit.ndjson').is_file()}")
            print("audit 事件类型：", end="")
            kinds: dict[str, int] = {}
            for line in audit:
                if line.strip():
                    kind = json.loads(line).get("kind", "?")
                    kinds[kind] = kinds.get(kind, 0) + 1
            print(json.dumps(kinds, ensure_ascii=False))

    hr("⑦ GPU 引擎（提交后）")
    after = gpu_counts()
    print(json.dumps(after, ensure_ascii=False))
    try:
        d_prompt = after["vllm:prompt_tokens_total"] - before["vllm:prompt_tokens_total"]
        d_gen = after["vllm:generation_tokens_total"] - before["vllm:generation_tokens_total"]
        d_req = after["request_success(stop)"] - before["request_success(stop)"]
        print(f"\n本次会话新增：prompt_tokens +{d_prompt:.0f}  generation_tokens +{d_gen:.0f}  成功请求 +{d_req:.0f}")
    except KeyError:
        print("\n（GPU 计数缺失，可能是 6017 不可达）")

    print(f"\n证据目录：{OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
