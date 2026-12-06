"""约束探针与自动评分（M5-a）。

背景：E73 明确「第 9 轮约束探针、摘要保真仍未自动评分」。本模块把"压缩后关键约束还在不在"
变成可重复执行的检查：

- 探针 spec 是数据（``probes/spec.json``），支持 ``contains_all`` / ``contains_any`` /
  ``absent`` / ``regex`` 四种；
- 评分输出 ``pass_rate`` 与逐条 ``hit/miss``，可直接进 ``eval/gate.py`` 的报告；
- **只做确定性文本判定**，不调模型、不做语义判断（语义判定属 judge，需人工校准）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


@dataclass(frozen=True)
class Probe:
    id: str
    description: str
    kind: str
    patterns: tuple[str, ...]
    source: str = ""
    weight: float = 1.0


def load_spec(path: str | Path) -> list[Probe]:
    """读取探针 spec，返回 ``Probe`` 列表。"""

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw.get("probes") if isinstance(raw, dict) else raw
    probes: list[Probe] = []
    for item in items or []:
        kind = str(item["kind"])
        if kind not in {"contains_all", "contains_any", "absent", "regex"}:
            raise ValueError(f"probe {item.get('id')}: unknown kind {kind!r}")
        probes.append(
            Probe(
                id=str(item["id"]),
                description=str(item.get("description", "")),
                kind=kind,
                patterns=tuple(str(p) for p in item.get("patterns", ())),
                source=str(item.get("source", "")),
                weight=float(item.get("weight", 1.0)),
            )
        )
    return probes


def _check(probe: Probe, text: str) -> tuple[bool, dict[str, Any]]:
    if probe.kind == "contains_all":
        missing = [p for p in probe.patterns if p not in text]
        return (not missing, {"missing": missing})
    if probe.kind == "contains_any":
        hit = [p for p in probe.patterns if p in text]
        return (bool(hit), {"hit": hit})
    if probe.kind == "absent":
        found = [p for p in probe.patterns if p in text]
        return (not found, {"found": found})
    if probe.kind == "regex":
        try:
            hit = bool(re.search("|".join(f"(?:{p})" for p in probe.patterns), text))
        except re.error as exc:  # spec 写错要显式失败，不静默算 miss
            raise ValueError(f"probe {probe.id}: bad regex: {exc}") from exc
        return (hit, {"matched": hit})
    raise ValueError(f"probe {probe.id}: unknown kind {probe.kind!r}")


def score(text: str, probes: Sequence[Probe]) -> dict[str, Any]:
    """对文本执行全部探针，返回 pass_rate 与逐条结果。"""

    results: list[dict[str, Any]] = []
    passed = 0.0
    total_weight = 0.0
    for probe in probes:
        ok, detail = _check(probe, text)
        total_weight += probe.weight
        if ok:
            passed += probe.weight
        results.append(
            {
                "id": probe.id,
                "description": probe.description,
                "kind": probe.kind,
                "ok": ok,
                "source": probe.source,
                "weight": probe.weight,
                "detail": detail,
            }
        )
    count = len(probes)
    hard_fail = [r["id"] for r in results if not r["ok"]]
    return {
        "total": count,
        "passed": sum(1 for r in results if r["ok"]),
        "pass_rate": round(sum(1 for r in results if r["ok"]) / count, 4) if count else 1.0,
        "weighted_pass_rate": round(passed / total_weight, 4) if total_weight else 1.0,
        "misses": hard_fail,
        "results": results,
    }


def render_messages_text(messages: Iterable[Mapping[str, Any]]) -> str:
    """把 messages 还原成可探针的纯文本（保留角色与工具调用信息）。"""

    parts: list[str] = []
    for msg in messages:
        role = msg.get("role", "?")
        content = msg.get("content")
        if isinstance(content, str):
            body = content
        elif content is None:
            body = ""
        else:
            body = json.dumps(content, ensure_ascii=False)
        parts.append(f"<{role}>\n{body}")
        for call in msg.get("tool_calls") or []:
            parts.append(json.dumps(call, ensure_ascii=False))
    return "\n".join(parts)
