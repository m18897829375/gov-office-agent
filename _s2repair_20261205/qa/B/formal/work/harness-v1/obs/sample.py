#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""确定性采样 + PII 脱敏（T31 = T-20 剩余缺口）。

两个性质必须成立：

1. **确定性**：同一 `(seed, task_id, call_id)` 永远得到同一采样判定 ——
   用 `sha256(f"{seed}|{task_id}|{call_id}")` 的十六进制前缀换算成 [0,1)，
   与记录顺序、文件遍历顺序无关。
2. **脱敏在序列化之前**：对**每个字符串值递归**替换（dict/list 内部同样处理），
   再做 `json.dumps`。反过来（先 dumps 再正则）在 Windows 路径上会漏掉
   `\\` 之后的片段（训练侧 T26 踩过这个坑）。

规则集与 `training/dataset.py` 同源但**不 import**（保持模块独立，避免观测侧
依赖训练侧的演进）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

# 规则顺序有意义：先长后短，避免身份证被手机号规则切碎
REDACTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("id_card", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9]{8,}\b")),
    ("abs_path_win", re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)*[^\\/:*?\"<>|\r\n\s]*")),
    ("abs_path_posix", re.compile(r"(?<![\w.-])/(?:[\w.-]+/)+[\w.-]+")),
)

# 白名单：这些路径片段出现时不脱敏（例如"工作区相对路径"本身不敏感）
PATH_WHITELIST: tuple[str, ...] = ("harness-v1/", "harness-v1\\", "workspace/tasks/")

REDACTED = "<REDACTED>"


@dataclass
class Sampled:
    total: int = 0
    sampled: int = 0
    redaction_hits: dict[str, int] = field(default_factory=dict)
    records: list[dict[str, Any]] = field(default_factory=list)

    @property
    def rate_actual(self) -> float:
        return 0.0 if not self.total else self.sampled / self.total


# ---------------------------------------------------------------------------
# 确定性采样
# ---------------------------------------------------------------------------


def sample_score(seed: int | str, task_id: str, call_id: str) -> float:
    """返回 [0,1) 的确定性分数。同一三元组永远同一值。"""
    key = f"{seed}|{task_id}|{call_id}".encode("utf-8")
    digest = hashlib.sha256(key).hexdigest()
    return int(digest[:16], 16) / float(1 << 64)


def should_sample(
    seed: int | str,
    task_id: str,
    call_id: str,
    rate: float,
) -> bool:
    if not (0.0 <= rate <= 1.0):
        raise ValueError("rate must be in [0, 1]")
    if rate <= 0.0:
        return False
    if rate >= 1.0:
        return True
    return sample_score(seed, task_id, call_id) < rate


# ---------------------------------------------------------------------------
# PII 脱敏
# ---------------------------------------------------------------------------


def redact_text(text: str) -> tuple[str, dict[str, int]]:
    """返回 (脱敏后文本, 规则命中数)。空输入返回原样。"""
    if not text:
        return text, {}
    hits: dict[str, int] = {}
    out = text
    for name, pattern in REDACTION_RULES:
        def _sub(match: re.Match[str], _name: str = name) -> str:
            value = match.group(0)
            if any(w in value for w in PATH_WHITELIST):
                return value
            hits[_name] = hits.get(_name, 0) + 1
            return REDACTED

        out = pattern.sub(_sub, out)
    return out, hits


def redact_obj(obj: Any) -> tuple[Any, dict[str, int]]:
    """递归处理 dict/list/str，**逐字符串**；数字/布尔/None 原样返回。"""
    hits: dict[str, int] = {}

    def walk(value: Any) -> Any:
        if isinstance(value, str):
            new, h = redact_text(value)
            for k, v in h.items():
                hits[k] = hits.get(k, 0) + v
            return new
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, tuple):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            return {str(k): walk(v) for k, v in value.items()}
        return value

    return walk(obj), hits


# ---------------------------------------------------------------------------
# 批处理
# ---------------------------------------------------------------------------


def _iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line:
            continue
        doc = json.loads(line)
        if isinstance(doc, dict):
            yield doc


def _record_keys(rec: Mapping[str, Any]) -> tuple[str, str]:
    """取采样键。

    真实数据有两种形状：
    - `TrajectoryRecord`（顶层 `task_id`/无 call_id，用 `step`）；
    - DSH `--json` 事件 / audit 行（任务 id 在 `body.task_id`，调用 id 在 `body.tool_call_id`）。
    **都拿不到时**退回"记录内容摘要"——既不退化（不会整文件同判），也保持确定性。
    """
    body = rec.get("body") if isinstance(rec.get("body"), Mapping) else {}
    task_id = str(
        rec.get("task_id")
        or rec.get("sessionId")
        or rec.get("session_id")
        or body.get("task_id")
        or ""
    )
    call_id = str(
        rec.get("call_id")
        or rec.get("callId")
        or rec.get("tool_call_id")
        or body.get("tool_call_id")
        or ""
    )
    if not task_id and not call_id:
        canonical = json.dumps(dict(rec), ensure_ascii=False, sort_keys=True)
        call_id = "content:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    elif call_id and not task_id:
        task_id = str(rec.get("session_id") or "")
    return task_id, call_id


def process_records(
    records: Iterable[Mapping[str, Any]],
    *,
    rate: float,
    seed: int | str = 0,
) -> Sampled:
    out = Sampled()
    for rec in records:
        out.total += 1
        task_id, call_id = _record_keys(rec)
        if not should_sample(seed, task_id, call_id, rate):
            continue
        redacted, hits = redact_obj(dict(rec))
        for k, v in hits.items():
            out.redaction_hits[k] = out.redaction_hits.get(k, 0) + v
        out.sampled += 1
        out.records.append(redacted)  # type: ignore[arg-type]
    return out


def process_files(
    paths: Iterable[str | Path],
    *,
    rate: float,
    seed: int | str = 0,
    out: str | Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    """采样 + 脱敏 + 落盘。`dry_run=True` 只统计不写。"""
    all_records: list[dict[str, Any]] = []
    files: list[str] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for f in sorted(p.rglob("*.jsonl")):
                files.append(str(f))
                all_records.extend(_iter_jsonl(f))
        elif p.is_file():
            files.append(str(p))
            all_records.extend(_iter_jsonl(p))
        else:
            raise FileNotFoundError(f"input not found: {p}")

    result = process_records(all_records, rate=rate, seed=seed)
    report: dict[str, Any] = {
        "inputs": files,
        "seed": seed,
        "rate_requested": rate,
        "records_in": result.total,
        "records_out": result.sampled,
        "rate_actual": round(result.rate_actual, 6),
        "redaction_hits": dict(sorted(result.redaction_hits.items())),
        "dry_run": dry_run,
        "out": None if dry_run else str(Path(out) / "sample.jsonl"),
    }
    if not dry_run:
        outdir = Path(out)
        outdir.mkdir(parents=True, exist_ok=True)
        with (outdir / "sample.jsonl").open("w", encoding="utf-8") as fh:
            for rec in result.records:
                fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
        (outdir / "sampling-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return report


# ---------------------------------------------------------------------------
# CLI（可复现入口：证据必须用这个入口生成）
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="sample.py",
        description="确定性采样 + PII 脱敏（离线；不调模型、不联网）",
    )
    ap.add_argument("--events", action="append", default=[], metavar="PATH", help="DSH --json 事件文件（可多次）")
    ap.add_argument("--audit", action="append", default=[], metavar="PATH", help="审计 NDJSON（可多次）")
    ap.add_argument("--trajectory", action="append", default=[], metavar="PATH", help="trajectory.jsonl（可多次）")
    ap.add_argument("--rate", type=float, default=0.1, help="采样率 [0,1]（默认 0.1）")
    ap.add_argument("--seed", default="0", help="采样种子（默认 0；同 seed 同判定）")
    ap.add_argument("--out", default="", help="输出目录（写 sample.jsonl + sampling-report.json）")
    ap.add_argument("--dry-run", action="store_true", help="只统计、不落盘")
    args = ap.parse_args(argv)

    inputs = [*args.events, *args.audit, *args.trajectory]
    if not inputs:
        ap.error("至少提供一个 --events / --audit / --trajectory")
    if not (0.0 <= args.rate <= 1.0):
        ap.error("--rate 必须在 [0,1] 之间")
    if not args.dry_run and not args.out:
        ap.error("非 --dry-run 时必须提供 --out")

    report = process_files(
        inputs,
        rate=args.rate,
        seed=args.seed,
        out=args.out or ".",
        dry_run=args.dry_run,
    )
    print(
        f"[sample] in={report['records_in']} out={report['records_out']} "
        f"rate_actual={report['rate_actual']} dry_run={report['dry_run']}"
    )
    if report["redaction_hits"]:
        print(f"[sample] redaction={report['redaction_hits']}")
    else:
        print("[sample] redaction=<none>")
    if report.get("out"):
        print(f"[sample] out={report['out']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
