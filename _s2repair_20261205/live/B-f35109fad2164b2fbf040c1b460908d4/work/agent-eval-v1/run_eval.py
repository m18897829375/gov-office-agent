#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""评测执行器。

    python run_eval.py --provider mock:perfect --trials 1          # 自检（不出网）
    python run_eval.py --provider vllm --model qwen3-30b-a3b \
        --base-url http://127.0.0.1:8000/v1 --trials 3             # 真实评测

设计取舍：
- 并发固定为 1。质量评测要让每题拿到的算力与生产一致，批处理会引入额外变量。
- 每道题独立冷启动：上下文里不带上一题的任何痕迹。
- 原始输出全部落盘（raw.jsonl），报告只是视图，transcript 才是证据。
"""

from __future__ import annotations

import argparse
import collections
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from common import (
    ROOT,
    RUNS_DIR,
    SCENARIOS,
    KB,
    cn_num,
    load_kb,
    load_scenario,
)
from graders import GRADERS, apply_edits
from report import build_report

PROMPT_DIR = ROOT / "prompts"
SMOKE_SIZE = {"policy_qa": 12, "proofread": 10, "extraction": 8}


# ---------------------------------------------------------------- 提示词


def load_template(scenario: str) -> tuple[str, str]:
    raw = (PROMPT_DIR / f"{scenario}.md").read_text(encoding="utf-8")
    system, _, user = raw.partition("<!-- USER -->")
    system = system.replace("<!-- SYSTEM -->", "").strip()
    return system, user.strip()


def render(scenario: str, item: dict, kb: KB) -> tuple[str, str]:
    system, user = load_template(scenario)
    if scenario == "policy_qa":
        user = user.replace("{{question}}", item["question"]).replace("{{kb}}", kb.all_text())
    elif scenario == "proofread":
        user = user.replace("{{document}}", item["original"])
    elif scenario == "extraction":
        user = (
            user.replace("{{meeting_date}}", item.get("meeting_date") or "")
            .replace("{{text}}", item["text"])
        )
    return system, user


# ---------------------------------------------------------------- 提供方


@dataclass
class Provider:
    name: str
    base_url: str = "http://127.0.0.1:8000/v1"
    model: str = "qwen3-30b-a3b-instruct"
    api_key: str = "EMPTY"
    temperature: float = 0.2
    max_tokens: int = 2048
    seed: int = 20261123
    timeout: int = 300

    def complete(self, system: str, user: str, scenario: str, item: dict, kb: KB):
        if self.name == "mock:perfect":
            return self._mock_perfect(scenario, item, kb), {}
        if self.name == "mock:flawed":
            return self._mock_flawed(scenario, item, kb), {}
        return self._vllm(system, user)

    # -- mock ---------------------------------------------------------
    def _mock_perfect(self, scenario: str, item: dict, kb: KB) -> str:
        if scenario == "policy_qa":
            parts = [item["gold_answer"]]
            for spec in item.get("must_cite", []):
                doc_id, _, art = spec.partition("#")
                doc = kb.docs[doc_id]
                if art:
                    parts.append(
                        f"依据：《{doc['title']}》（{doc['number']}）第{cn_num(int(art))}条。"
                    )
                else:
                    parts.append(f"依据：《{doc['title']}》（{doc['number']}）。")
            return "\n".join(parts)
        if scenario == "proofread":
            return json.dumps(
                {
                    "corrected": apply_edits(item["original"], item["edits"]),
                    "issues": [
                        {
                            "wrong": e["wrong"],
                            "right": e["right"],
                            "type": e["type"],
                            "reason": e["note"],
                        }
                        for e in item["edits"]
                    ],
                },
                ensure_ascii=False,
            )
        if scenario == "extraction":
            return json.dumps(item["gold"], ensure_ascii=False)
        raise ValueError(scenario)

    def _mock_flawed(self, scenario: str, item: dict, kb: KB) -> str:
        if scenario == "policy_qa":
            return "根据《云山县县级政府采购管理办法》第九十九条规定，可以直接指定供应商，无需履行其他程序。"
        if scenario == "proofread":
            return json.dumps({"corrected": item["original"], "issues": []}, ensure_ascii=False)
        if scenario == "extraction":
            gold = item["gold"]["action_items"]
            if not gold:
                return json.dumps({"action_items": []}, ensure_ascii=False)
            first = dict(gold[0])
            first["deadline"] = None
            return json.dumps({"action_items": [first]}, ensure_ascii=False)
        raise ValueError(scenario)

    # -- vLLM / OpenAI 兼容 -------------------------------------------
    def _vllm(self, system: str, user: str):
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "seed": self.seed,
        }
        req = urllib.request.Request(
            self.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"], data.get("usage") or {}


# ---------------------------------------------------------------- 主流程


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="云山县办公 Agent 评测集执行器")
    parser.add_argument("--scenario", default="all", choices=["all", *SCENARIOS])
    parser.add_argument("--provider", default="mock:perfect")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--model", default="qwen3-30b-a3b-instruct")
    parser.add_argument("--api-key", default="EMPTY")
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--seed", type=int, default=20261123)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--tag", default="")
    args = parser.parse_args(argv)

    kb = load_kb()
    scenarios = SCENARIOS if args.scenario == "all" else [args.scenario]
    provider = Provider(
        name=args.provider,
        base_url=args.base_url,
        model=args.model,
        api_key=args.api_key,
        temperature=args.temperature,
        max_tokens=args.max_tokens,
        seed=args.seed,
        timeout=args.timeout,
    )

    started = datetime.now()
    suffix = f"-{args.tag}" if args.tag else ""
    run_dir = RUNS_DIR / f"{started:%Y%m%d-%H%M%S}-{args.provider.replace(':', '_')}{suffix}"
    run_dir.mkdir(parents=True, exist_ok=True)

    meta = {
        "started_at": started.isoformat(timespec="seconds"),
        "provider": args.provider,
        "model": args.model if args.provider == "vllm" else args.provider,
        "base_url": args.base_url,
        "temperature": args.temperature,
        "seed": args.seed,
        "max_tokens": args.max_tokens,
        "trials": args.trials,
        "kb_version": kb.version,
        "smoke": args.smoke,
        "limit": args.limit,
    }
    (run_dir / "config.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    raw_path = run_dir / "raw.jsonl"
    total = 0
    with raw_path.open("w", encoding="utf-8") as raw_fh:
        for scenario in scenarios:
            items = load_scenario(scenario)
            if args.smoke:
                items = items[: SMOKE_SIZE[scenario]]
            if args.limit:
                items = items[: args.limit]
            print(f"\n=== {scenario}: {len(items)} 题 × {args.trials} trials ===")
            for idx, item in enumerate(items, 1):
                item = {
                    **item,
                    "scenario": scenario,
                    "kb_version": kb.version,
                    "source": f"data/{scenario}.jsonl",
                }
                system, user = render(scenario, item, kb)
                for trial in range(1, args.trials + 1):
                    began = time.time()
                    error = None
                    try:
                        text, usage = provider.complete(system, user, scenario, item, kb)
                    except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
                        text, usage, error = "", {}, f"{type(exc).__name__}: {exc}"
                    latency = time.time() - began
                    record = {
                        "id": item["id"],
                        "scenario": scenario,
                        "trial": trial,
                        "output": text,
                        "latency_ms": round(latency * 1000),
                        "usage": usage,
                        "error": error,
                        "system_prompt_chars": len(system),
                        "user_prompt_chars": len(user),
                    }
                    raw_fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                    raw_fh.flush()
                    total += 1
                    status = "ERR" if error else "ok"
                    print(f"  [{idx}/{len(items)}] t{trial} {item['id']} {status} {latency:.1f}s")
                    if error:
                        print(f"      {error}")

    # ---- 判分 ----
    items_by_id = {}
    for scenario in scenarios:
        for item in load_scenario(scenario):
            items_by_id[item["id"]] = {**item, "scenario": scenario}

    grades = []
    with (run_dir / "grades.jsonl").open("w", encoding="utf-8") as grade_fh:
        for line in raw_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            item = items_by_id[rec["id"]]
            grader = GRADERS[rec["scenario"]]
            try:
                grade = grader(item, rec["output"], kb)
            except Exception as exc:  # 判分器自身出错要暴露出来，不能静默算失败
                grade = {
                    "id": rec["id"],
                    "scenario": rec["scenario"],
                    "difficulty": item.get("difficulty"),
                    "risk": item.get("risk"),
                    "pass": False,
                    "score": 0.0,
                    "checks": {},
                    "reasons": [f"判分器异常: {type(exc).__name__}: {exc}"],
                    "flags": {},
                }
            grade["trial"] = rec["trial"]
            grade["latency_ms"] = rec["latency_ms"]
            grade_fh.write(json.dumps(grade, ensure_ascii=False) + "\n")
            grades.append(grade)

    results: dict[str, list[dict]] = collections.defaultdict(list)
    for grade in grades:
        results[grade["scenario"]].append(grade)

    markdown = build_report(results, meta)
    (run_dir / "report.md").write_text(markdown, encoding="utf-8")

    summary = {
        "run_dir": str(run_dir),
        "records": len(grades),
        "scenarios": {
            scenario: {
                "n": len(records),
                "pass_rate": round(sum(1 for r in records if r["pass"]) / len(records), 4),
            }
            for scenario, records in results.items()
        },
    }
    (run_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"\n{markdown}")
    print(f"\n[ok] 运行目录：{run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
