#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实模型延迟采集（系统层 SLO 的数据来源）。

为什么需要它
------------
`eval/slo.py` 只有在预测集带 `latency_ms` 且 provider 不是 mock 时才 `applicable=true`。
仓库里此前没有这样的预测集，所以系统层一直"不适用"。本脚本用真实 GPU 端点
（默认 `http://127.0.0.1:6017/v1`，模型 `moe-a3b`）**单并发**跑一次评测题子集，
把每题的真实墙钟延迟、usage、输出落成与 `agent-eval-v1` 兼容的 `raw.jsonl`。

复用而非复制
------------
题集、提示词与渲染全部来自 `agent-eval-v1`（通过路径 import `common` / `run_eval`），
本文件只做"发请求 + 计时 + 落盘 + 采样引擎指标"。

Pacer 背景流量的处理
--------------------
Pacer 的耐久跑会周期性打 soak 流量。本脚本在**每题前后**读 `/metrics` 的
`num_requests_running / num_requests_waiting`：

* 记录每次观测，任一时刻 `waiting>0` → 标记 `waiting_seen=true`；
* 若 `waiting>0` 且持续超过 5 s → 暂停 30 s 再继续（`paused_s` 记入 meta）；
* 采集结束后，`meta.json` 会给出 `background_traffic=true/false`，供 gate 侧判断
  这一轮能不能当 SLO 基线。

用法
----
    python eval/run_latency_eval.py --limit 40 --out eval/latency/<ts>-r1
    python eval/run_latency_eval.py --limit 110 --temperature 0.2 --out ...
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

EVAL_DIR = Path(__file__).resolve().parent
HARNESS_ROOT = EVAL_DIR.parent
AGENT_EVAL_DIR = HARNESS_ROOT.parent / "agent-eval-v1"

if not AGENT_EVAL_DIR.is_dir():
    raise SystemExit(f"agent-eval-v1 not found: {AGENT_EVAL_DIR}")

# 以路径方式复用（不复制代码）
sys.path.insert(0, str(AGENT_EVAL_DIR))

import common  # noqa: E402  (agent-eval-v1/common.py)
import run_eval as agent_eval  # noqa: E402  (agent-eval-v1/run_eval.py)


# ---------------------------------------------------------------- 引擎指标


def read_metrics(base_url: str, timeout: float = 5.0) -> dict[str, float] | None:
    """读 vLLM /metrics 的 running/waiting；不可达返回 None（不伪造 0）。"""
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[: -len("/v1")]
    url = root + "/metrics"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - 指标读不到不应中断采集
        return None
    out: dict[str, float] = {}
    for line in text.splitlines():
        if line.startswith("vllm:num_requests_running"):
            try:
                out["running"] = float(line.rsplit(" ", 1)[1])
            except (IndexError, ValueError):
                pass
        elif line.startswith("vllm:num_requests_waiting"):
            try:
                out["waiting"] = float(line.rsplit(" ", 1)[1])
            except (IndexError, ValueError):
                pass
    return out or None


def wait_until_quiet(base_url: str, *, max_wait_s: float = 30.0, poll_s: float = 1.0) -> dict[str, Any]:
    """若 waiting>0 持续 >5 s，最多等 max_wait_s 让它排空；返回观测记录。"""
    began = time.time()
    seen_nonzero = 0
    paused = 0.0
    while True:
        m = read_metrics(base_url)
        if m is None:
            return {"metrics": None, "paused_s": 0.0, "waited_s": round(time.time() - began, 3)}
        if m.get("waiting", 0.0) <= 0:
            return {"metrics": m, "paused_s": round(paused, 3), "waited_s": round(time.time() - began, 3)}
        seen_nonzero += 1
        if seen_nonzero >= 5 and paused == 0.0:
            # 连续 5 s 非零 → 暂停 30 s（计入 meta，不静默）
            time.sleep(min(30.0, max_wait_s))
            paused = min(30.0, max_wait_s)
            return {"metrics": m, "paused_s": round(paused, 3), "waited_s": round(time.time() - began, 3)}
        if time.time() - began >= max_wait_s:
            return {"metrics": m, "paused_s": round(paused, 3), "waited_s": round(time.time() - began, 3)}
        time.sleep(poll_s)


# ---------------------------------------------------------------- 采样分配


def allocate(counts: dict[str, int], limit: int) -> dict[str, int]:
    """按场景题量比例做**分层分配**（最大余数法），保证总数恰好=limit。

    直接按顺序截断会让 40 题全部落在 policy_qa（60 题）上，系统层延迟会偏科。
    """
    total = sum(counts.values())
    if limit >= total:
        return dict(counts)
    raw = {k: counts[k] * limit / total for k in counts}
    alloc = {k: int(raw[k]) for k in counts}
    remainder = limit - sum(alloc.values())
    order = sorted(counts, key=lambda k: (-(raw[k] - alloc[k]), k))
    for k in order[:remainder]:
        alloc[k] += 1
    return alloc


# ---------------------------------------------------------------- 请求


def post_chat(
    base_url: str, model: str, system: str, user: str, *, temperature: float,
    max_tokens: int, seed: int, timeout: float,
) -> tuple[str, dict[str, Any]]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "seed": seed,
        "stream": False,
    }
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer EMPTY"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"], data.get("usage") or {}


# ---------------------------------------------------------------- 主流程


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="真实模型延迟采集（系统层 SLO 数据源）")
    ap.add_argument("--base-url", default="http://127.0.0.1:6017/v1")
    ap.add_argument("--model", default="moe-a3b")
    ap.add_argument("--limit", type=int, default=40, help="总题数（按场景分层分配）")
    ap.add_argument("--temperature", type=float, default=0.2)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--seed", type=int, default=20261124)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    kb = common.load_kb()
    counts = {name: len(common.load_scenario(name)) for name in common.SCENARIOS}
    alloc = allocate(counts, max(1, args.limit))

    started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    config = {
        "provider": "vllm",
        "model": args.model,
        "base_url": args.base_url,
        "temperature": args.temperature,
        "max_tokens": args.max_tokens,
        "seed": args.seed,
        "timeout_s": args.timeout,
        "limit": args.limit,
        "allocation": alloc,
        "task_counts": counts,
        "trials": 1,
        "started_at": started,
        "tag": args.tag,
        "collector": "harness-v1/eval/run_latency_eval.py",
        "agent_eval_root": str(AGENT_EVAL_DIR),
    }
    (out_dir / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")

    before = read_metrics(args.base_url)
    events: list[dict[str, Any]] = []
    waiting_samples: list[dict[str, Any]] = []
    paused_total = 0.0
    total = sum(alloc.values())
    done = 0

    with (out_dir / "raw.jsonl").open("w", encoding="utf-8") as fh:
        for scenario in common.SCENARIOS:
            items = common.load_scenario(scenario)[: alloc[scenario]]
            if not items:
                continue
            system, user_tpl = agent_eval.load_template(scenario)
            for item in items:
                done += 1
                item_with_meta = {
                    **item,
                    "scenario": scenario,
                    "kb_version": kb.version,
                    "source": f"data/{scenario}.jsonl",
                }
                sys_prompt, user_prompt = agent_eval.render(scenario, item_with_meta, kb)
                quiet = wait_until_quiet(args.base_url)
                paused_total += float(quiet.get("paused_s") or 0.0)
                m_before = quiet.get("metrics") or read_metrics(args.base_url)
                if m_before and m_before.get("waiting", 0.0) > 0:
                    waiting_samples.append({"stage": "before", "id": item["id"], **m_before})

                attempt = 0
                error: str | None = None
                text = ""
                usage: dict[str, Any] = {}
                began = time.time()
                while attempt < 2:
                    attempt += 1
                    try:
                        text, usage = post_chat(
                            args.base_url, args.model, sys_prompt, user_prompt,
                            temperature=args.temperature, max_tokens=args.max_tokens,
                            seed=args.seed, timeout=args.timeout,
                        )
                        error = None
                        break
                    except (urllib.error.URLError, TimeoutError, OSError) as exc:
                        error = f"{type(exc).__name__}: {exc}"
                        if attempt < 2:
                            time.sleep(1.0)
                            continue
                    except KeyError as exc:  # 响应结构不对，不重试
                        error = f"KeyError: {exc}"
                        break
                latency_ms = round((time.time() - began) * 1000, 1)

                m_after = read_metrics(args.base_url)
                if m_after and m_after.get("waiting", 0.0) > 0:
                    waiting_samples.append({"stage": "after", "id": item["id"], **m_after})

                rec = {
                    "id": item["id"],
                    "scenario": scenario,
                    "trial": 1,
                    "output": text,
                    "latency_ms": latency_ms,
                    "usage": usage,
                    "error": error,
                    "attempt": attempt,
                    "model": args.model,
                    "metrics_before": m_before,
                    "metrics_after": m_after,
                    "system_prompt_chars": len(sys_prompt),
                    "user_prompt_chars": len(user_prompt),
                }
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
                events.append(rec)
                status = "ERR" if error else "ok"
                print(f"[{done}/{total}] {item['id']} {status} {latency_ms:.0f} ms", flush=True)
                time.sleep(0.1)

    after = read_metrics(args.base_url)
    latencies = [e["latency_ms"] for e in events if not e.get("error")]
    meta = {
        "collected_at": started,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n": len(events),
        "errors": sum(1 for e in events if e.get("error")),
        "latency_ms": {
            "min": min(latencies) if latencies else None,
            "max": max(latencies) if latencies else None,
            "mean": round(sum(latencies) / len(latencies), 1) if latencies else None,
        },
        "metrics_before": before,
        "metrics_after": after,
        "waiting_samples": waiting_samples,
        "waiting_seen": bool(waiting_samples),
        "paused_total_s": round(paused_total, 2),
        # 只要有非零 waiting 样本，就标注"受背景流量影响"，不当作 SLO 基线
        "background_traffic": bool(waiting_samples) or bool(paused_total),
    }
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"n": meta["n"], "errors": meta["errors"], "latency_ms": meta["latency_ms"],
                      "waiting_seen": meta["waiting_seen"], "out": str(out_dir)},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
