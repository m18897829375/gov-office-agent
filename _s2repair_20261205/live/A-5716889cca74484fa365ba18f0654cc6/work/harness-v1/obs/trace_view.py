#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""观测树视图（D1）：从 `obs/obs.db` 渲染**一棵**按时间包含建起来的七层树。

层级目标：`http → task → step → phase/tool → llm/approval/revision`，每层都有耗时。

**建树规则（渲染期父子，不改落库的 `parent_span_id`）**：

1. 根 = `kind=="task"` 的 span（多个取包络最大者）；没有 task 就取时间包络最大的 span；
2. `task` 的直接子节点 = `http` span（按 `start_ns` 升序）——16 条请求全在 task 下；
3. `http` 的子节点 = 被该 http `[start,end]` **完整包含**的其它 span
   （`step/phase/tool/llm/approval/revision`），按 `start_ns` 升序；
   被多个 http 包含（嵌套 / 边界相等）时归给**最内层**（区间最小）那个；
4. 没被任何 http 包含的 span → 挂到 `task` 下并标 `[未归属请求]`（不丢弃、不硬塞）；
5. `step` 的子节点 = 被它包含的 `phase`/`tool`（优先用落库的 `parent_span_id`
   精确边，缺失时用包含关系），因此一次工具调用呈现为 `step → decide / tool`；
6. 每个节点打印 `name · kind · status · duration_ms`，缩进表达层级；
7. JSON 节点带嵌套 `children` 与 `path`（如 `task[0]/http[4]/step[0]/tool[0]`，
   `[i]` 是该父节点下**同 kind 兄弟**的序号）。

`parent_span_id` 仍是落库语义的一部分（`obs/ingest.py` 已把 `tool/phase` 挂到同一
`call_id` 的 `step` 上），但树的上下位由时间包含决定；两者不一致时以渲染期为准，
并在 `meta.orphans` / `meta.step_links` 里留下痕迹。

整条 trace 都没有时间戳时（例如只有 DSH `--json` 事件、没有 session），退化为
**按 kind 隐式层级**建树（`meta.layout="kind_level_fallback"`），不会渲染成空树。

耗时口径：nearest-rank 分位（`ceil(q*n)-1`）。**分母只取 `duration_ms > 0` 的点**——
0 ms 点事件（`revision` / `phase` / `approval`）照原样留在树里，但不进分母，否则 p50
会被压成 0.0，看起来像伪造。同时给出 `duration_points` / `all_points` 与分 kind 耗时表。

D4 追加（**最小**、且只在库里真有 `obs_links` 行时生效）：`tool` 节点若能在 `obs_links`
找到对应行，节点行尾追加 `join=exact(idempotency_key) dsh=chatcmpl-tool-… gw=tc-0001`；
找不到就看工具名映射——只读工具标 `join=readonly`，其余标 `join=unmatched`。
两侧节点（网关 `tc-xxxx` 的 gov 侧 + DSH `chatcmpl-tool-…` 的 dsh 侧）会带上**同一行**
join 文本，因此树不再断在 `tc-xxxx`。没有 links 的库（如 D1 的 `obs/obs.db`）输出逐字节不变。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from obs.store import KINDS, ObsStore  # noqa: E402
from obs.ingest import map_tool  # noqa: E402

#: kind → 隐式层级（fallback 建树 / 同起点排序用）
LEVEL: dict[str, int] = {
    "http": 0,
    "task": 1,
    "step": 2,
    "phase": 3,
    "tool": 3,
    "llm": 4,
    "approval": 4,
    "revision": 4,
}

#: 会被挂到 `step` 下的 kind（其余 kind 直接挂在 http/task 下）
STEP_CHILD_KINDS = ("phase", "tool")


def percentile(values: Iterable[float], q: float) -> float | None:
    """nearest-rank（与 `obs.trace_tree._percentile` 同一口径与同一取整）。"""
    vals = sorted(float(value) for value in values)
    if not vals:
        return None
    if not (0.0 < q <= 1.0):
        raise ValueError(f"percentile q out of range: {q}")
    index = max(0, min(len(vals) - 1, math.ceil(q * len(vals)) - 1))
    return round(vals[index], 3)


# ---------------------------------------------------------------------------
# 区间工具
# ---------------------------------------------------------------------------


def _envelope(span: Mapping[str, Any]) -> tuple[int, int] | None:
    """`(start, end)`；两端都缺 → None。单端缺失按点事件处理（start=end）。"""
    start, end = span.get("start_ns"), span.get("end_ns")
    if start is None and end is None:
        return None
    if start is None:
        start = end
    if end is None:
        end = start
    return (int(start), int(end))


def _width(env: tuple[int, int]) -> int:
    return env[1] - env[0]


def _contains(outer: tuple[int, int], inner: tuple[int, int]) -> bool:
    return outer[0] <= inner[0] and inner[1] <= outer[1]


def _order_key(span: Mapping[str, Any], env: tuple[int, int] | None) -> tuple[Any, ...]:
    """按起点升序；没有时间戳的排最后（同 kind 稳定兜底）。"""
    if env is None:
        return (1, 0, LEVEL.get(str(span["kind"]), 9), str(span["name"]), span["span_id"])
    return (0, env[0], LEVEL.get(str(span["kind"]), 9), str(span["name"]), span["span_id"])


# ---------------------------------------------------------------------------
# 建树
# ---------------------------------------------------------------------------


def _new_nodes(spans: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    nodes: dict[str, dict[str, Any]] = {}
    for span in spans:
        nodes[span["span_id"]] = {
            "span_id": span["span_id"],
            "name": span["name"],
            "kind": span["kind"],
            "status": span["status"],
            "start_ns": span["start_ns"],
            "end_ns": span["end_ns"],
            "duration_ms": span["duration_ms"],
            "duration_available": span["duration_available"],
            "task_id": span["task_id"],
            "tenant_id": span["tenant_id"],
            "revision": span["revision"],
            "attrs": span["attrs"],
            "source_refs": span["source_refs"],
            "seq_in_source": span["seq_in_source"],
            "attach": "root",
            "orphan": False,
            "unattributed_request": False,
            "children": [],
            "path": "",
            "depth": 0,
        }
    return nodes


def _pick_root(
    spans: list[dict[str, Any]], envs: dict[str, tuple[int, int] | None]
) -> dict[str, Any] | None:
    """根：task span（包络最大者）；无 task 时取包络最大的 span。"""
    tasks = [span for span in spans if span["kind"] == "task"]
    candidates = tasks if tasks else [span for span in spans if envs[span["span_id"]]]
    timed = [span for span in candidates if envs[span["span_id"]] is not None]
    if not timed:
        return candidates[0] if candidates else None
    return max(
        timed,
        key=lambda span: (_width(envs[span["span_id"]]), -envs[span["span_id"]][0]),
    )


def _build_kind_level_tree(
    spans: list[dict[str, Any]],
    nodes: dict[str, dict[str, Any]],
    task_span: dict[str, Any] | None,
    envs: dict[str, tuple[int, int] | None],
) -> dict[str, Any]:
    """退化布局：没有任何时间戳时按 kind 隐式层级 + `parent_span_id` 建树。"""
    by_id = {span["span_id"]: span for span in spans}
    roots: list[dict[str, Any]] = []
    for span in sorted(spans, key=lambda item: _order_key(item, envs[item["span_id"]])):
        node = nodes[span["span_id"]]
        parent_id = span["parent_span_id"]
        if span["kind"] in ("http", "task"):
            node["attach"] = "root"
            roots.append(node)
            continue
        if parent_id and parent_id in by_id and parent_id != span["span_id"]:
            node["attach"] = "explicit"
            nodes[parent_id]["children"].append(node)
            continue
        if parent_id and parent_id not in by_id:
            node["orphan"] = True
            node["missing_parent_span_id"] = parent_id
        node["attach"] = "implicit"
        if task_span is not None and task_span["span_id"] != span["span_id"]:
            nodes[task_span["span_id"]]["children"].append(node)
        else:
            roots.append(node)
    return {"roots": roots, "layout": "kind_level_fallback", "step_links": {"explicit": 0, "containment": 0}}


def _build_containment_tree(
    spans: list[dict[str, Any]],
    nodes: dict[str, dict[str, Any]],
    root_span: dict[str, Any],
    envs: dict[str, tuple[int, int] | None],
) -> dict[str, Any]:
    """按时间包含建树：task → http → (step → phase/tool) / llm / approval / revision。"""
    root_id = root_span["span_id"]
    root_env = envs[root_id]

    http_spans = [
        span
        for span in spans
        if span["kind"] == "http" and span["span_id"] != root_id
        and envs[span["span_id"]] is not None
    ]
    http_envs = {span["span_id"]: envs[span["span_id"]] for span in http_spans}

    others = [
        span
        for span in spans
        if span["kind"] not in ("http", "task") and span["span_id"] != root_id
    ]
    step_spans = [span for span in others if span["kind"] == "step" and envs[span["span_id"]]]

    # 1) 每个非 http 节点归到"最内层包含它的 http"；没有则归 task（未归属请求）
    container: dict[str, str | None] = {}
    for span in others:
        span_id = span["span_id"]
        env = envs[span_id]
        container[span_id] = None
        if env is None:
            continue
        best: tuple[int, int] | None = None
        for http_span in http_spans:
            http_env = http_envs[http_span["span_id"]]
            if not _contains(http_env, env):
                continue
            # 最内层：区间最小；区间相同取起点更晚（更具体）者
            rank = (_width(http_env), -http_env[0])
            if best is None or rank < best:
                best = rank
                container[span_id] = http_span["span_id"]

    # 2) phase/tool 再挂到 step 下：落库的精确边（同一 call_id 的 journal step）优先，
    #    没有精确边才用时间包含兜底 —— 0 ms 的 step 是点区间，严格包含会漏掉同刻的子节点。
    step_links = {"explicit": 0, "containment": 0}
    step_by_id = {step["span_id"]: step for step in step_spans}
    step_parent: dict[str, str] = {}
    for span in others:
        if span["kind"] not in STEP_CHILD_KINDS:
            continue
        span_id = span["span_id"]
        env = envs[span_id]
        bucket = container.get(span_id)
        explicit = span["parent_span_id"]
        if explicit and explicit in step_by_id and container.get(str(explicit)) == bucket:
            step_parent[span_id] = str(explicit)
            step_links["explicit"] += 1
            continue
        if env is None:
            continue
        candidates = [
            step
            for step in step_spans
            if container.get(step["span_id"]) == bucket
            and _contains(envs[step["span_id"]], env)
        ]
        if not candidates:
            continue
        innermost = min(
            candidates,
            key=lambda step: (
                _width(envs[step["span_id"]]),
                -envs[step["span_id"]][0],
                step["span_id"],
            ),
        )
        step_parent[span_id] = innermost["span_id"]
        step_links["containment"] += 1

    # 3) 组装 children
    def collect(parent_id: str | None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for span in others:
            span_id = span["span_id"]
            if step_parent.get(span_id) is not None:
                continue  # 已被 step 收走
            if container.get(span_id) == parent_id:
                items.append(span)
        return items

    buckets: dict[str | None, list[dict[str, Any]]] = {}
    for key in [None, *[span["span_id"] for span in http_spans]]:
        buckets[key] = collect(key)

    unassigned: list[str] = []
    for http_span in http_spans:
        http_id = http_span["span_id"]
        children = sorted(buckets.get(http_id) or [], key=lambda item: _order_key(item, envs[item["span_id"]]))
        nodes[http_id]["children"] = [nodes[item["span_id"]] for item in children]
        nodes[http_id]["attach"] = "containment"
        for item in children:
            if nodes[item["span_id"]]["attach"] == "root":
                nodes[item["span_id"]]["attach"] = "containment"
        if not (root_env and _contains(root_env, http_envs[http_id])):
            nodes[http_id]["outside_task_envelope"] = True

    # 4) 没被任何 http 包含的 → task 下的"未归属请求"桶（不丢弃）
    #    该 trace 一条 http 都没有时（老证据 / DSH-only），不逐条标"未归属"——
    #    没请求可归属不等于每条都掉链，改在 meta/markdown 里说明"无 http 证据"。
    has_http = bool(http_spans)
    task_children = sorted(
        buckets.get(None) or [], key=lambda item: _order_key(item, envs[item["span_id"]])
    )
    for item in task_children:
        child = nodes[item["span_id"]]
        child["attach"] = "unattributed" if has_http else "containment"
        if has_http:
            child["unattributed_request"] = True
            unassigned.append(item["span_id"])

    # 5) phase/tool 挂到 step 下（落库的精确边优先，其次包含关系）
    for span in others:
        parent_step = step_parent.get(span["span_id"])
        if parent_step is None:
            continue
        nodes[parent_step]["children"].append(nodes[span["span_id"]])
        nodes[span["span_id"]]["attach"] = "step"

    # step 自身的子节点排序
    for step in step_spans:
        nodes[step["span_id"]]["children"] = sorted(
            nodes[step["span_id"]]["children"],
            key=lambda item: _order_key(
                item, _envelope({"start_ns": item["start_ns"], "end_ns": item["end_ns"]})
            ),
        )

    http_nodes = sorted(http_spans, key=lambda item: _order_key(item, envs[item["span_id"]]))
    root_children = [nodes[item["span_id"]] for item in http_nodes] + [
        nodes[item["span_id"]] for item in task_children
    ]
    nodes[root_id]["children"] = root_children

    return {
        "roots": [nodes[root_id]],
        "layout": "time_containment",
        "step_links": step_links,
        "unattributed_request": sorted(unassigned),
        "http_children": len(http_nodes),
        "direct_task_children": len(task_children),
    }


def _assign_paths(roots: list[dict[str, Any]]) -> None:
    """给节点写 `path`（`task[0]/http[4]/step[0]/tool[0]`，同 kind 兄弟计数）与 `depth`。"""

    def walk(node: dict[str, Any], parent_path: str, depth: int, counters: dict[str, int]) -> None:
        kind = str(node["kind"])
        index = counters.get(kind, 0)
        counters[kind] = index + 1
        node["path"] = f"{parent_path}/{kind}[{index}]" if parent_path else f"{kind}[{index}]"
        node["depth"] = depth
        child_counters: dict[str, int] = {}
        for child in node["children"]:
            walk(child, node["path"], depth + 1, child_counters)

    counters: dict[str, int] = {}
    for root in roots:
        walk(root, "", 0, counters)


def _count_nodes(roots: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []

    def walk(node: Mapping[str, Any]) -> None:
        seen.append(str(node["span_id"]))
        for child in node["children"]:
            walk(child)

    for item in roots:
        walk(item)
    return seen


# ---------------------------------------------------------------------------
# D4：join 注解（只追加字段，不改已有结构）
# ---------------------------------------------------------------------------


def _join_text(row: Mapping[str, Any]) -> str:
    kind = str(row.get("join_kind") or "unmatched")
    method = row.get("join_method")
    head = f"join={kind}({method})" if method else f"join={kind}"
    parts = [head]
    if row.get("dsh_call_id"):
        parts.append(f"dsh={row['dsh_call_id']}")
    if row.get("gateway_call_id"):
        parts.append(f"gw={row['gateway_call_id']}")
    return " ".join(parts)


def annotate_joins(
    nodes: dict[str, dict[str, Any]], links: Iterable[Mapping[str, Any]]
) -> dict[str, int]:
    """给 `tool` 节点挂 join 事实（`obs_links` 是唯一依据）。"""
    by_gateway: dict[str, Mapping[str, Any]] = {}
    by_dsh: dict[str, Mapping[str, Any]] = {}
    for row in links:
        if row.get("gateway_call_id"):
            by_gateway[str(row["gateway_call_id"])] = row
        if row.get("dsh_call_id"):
            by_dsh[str(row["dsh_call_id"])] = row

    annotated = 0
    unmatched = 0
    readonly = 0
    for node in nodes.values():
        if node["kind"] != "tool":
            continue
        attrs = node.get("attrs") or {}
        row: Mapping[str, Any] | None = None
        gateway_key = attrs.get("tool_call_id") or attrs.get("gateway_call_id")
        if gateway_key:
            row = by_gateway.get(str(gateway_key))
        if row is None:
            dsh_key = attrs.get("call_id") or attrs.get("dsh_call_id")
            if dsh_key:
                row = by_dsh.get(str(dsh_key))
        if row is not None:
            node["join"] = {
                "join_kind": row.get("join_kind"),
                "join_method": row.get("join_method"),
                "dsh_call_id": row.get("dsh_call_id"),
                "gateway_call_id": row.get("gateway_call_id"),
            }
            node["join_text"] = _join_text(row)
            annotated += 1
            continue
        mapped = map_tool(attrs.get("tool_name_mapped") or node.get("name"))
        if mapped is not None and mapped[1] == "readonly":
            node["join"] = {"join_kind": "readonly", "join_method": None}
            node["join_text"] = "join=readonly"
            readonly += 1
        else:
            node["join"] = {"join_kind": "unmatched", "join_method": None}
            node["join_text"] = "join=unmatched"
            unmatched += 1
    return {"annotated": annotated, "readonly": readonly, "unmatched": unmatched}


def build_view(
    spans: list[dict[str, Any]],
    trace_id: str,
    links: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """把扁平 span 列表拼成一棵树；返回可直接 JSON 序列化的 dict。

    `links` 为 None / 空时**完全不注解**（`obs/obs.db` 这类没有 links 的库输出逐字节不变，
    `obs/api.py` 的两参调用也照旧）。有 links 时只给 `tool` 节点追加 `join` / `join_text`。
    """
    links = list(links or [])
    nodes = _new_nodes(spans)
    envs = {span["span_id"]: _envelope(span) for span in spans}
    by_id = {span["span_id"]: span for span in spans}
    task_spans = [span for span in spans if span["kind"] == "task"]
    task_span = _pick_root(task_spans, envs) if task_spans else None
    root_span = _pick_root(spans, envs)

    if root_span is None:
        built: dict[str, Any] = {"roots": [], "layout": "empty", "step_links": {"explicit": 0, "containment": 0}}
    elif task_span is not None and envs[root_span["span_id"]] is not None:
        built = _build_containment_tree(spans, nodes, root_span, envs)
    else:
        built = _build_kind_level_tree(spans, nodes, task_span, envs)

    roots: list[dict[str, Any]] = built["roots"]

    # 兜底：任何没进树的 span 都不能消失 → 挂到根下并标 leftover
    reached = set(_count_nodes(roots))
    leftovers = [span for span in spans if span["span_id"] not in reached]
    if leftovers and roots:
        root_node = roots[0]
        for span in sorted(
            leftovers, key=lambda item: _order_key(item, envs[item["span_id"]])
        ):
            node = nodes[span["span_id"]]
            node["attach"] = "leftover"
            node["unattributed_request"] = True
            node["leftover"] = True
            root_node["children"].append(node)
        built["leftovers"] = [span["span_id"] for span in leftovers]

    if roots:
        _assign_paths(roots)

    # ---- D4：join 注解（只在库里有 links 时才动节点）----
    join_meta: dict[str, int] | None = None
    if links:
        join_meta = annotate_joins(nodes, links)

    # ---- meta：计数 / 分位数 / 分 kind ----
    all_durations = [
        float(span["duration_ms"]) for span in spans if span["duration_ms"] is not None
    ]
    points = [value for value in all_durations if value > 0]
    counts: dict[str, int] = {kind: 0 for kind in KINDS}
    for span in spans:
        counts[span["kind"]] = counts.get(span["kind"], 0) + 1
    per_kind: dict[str, dict[str, Any]] = {}
    for kind in KINDS:
        kind_spans = [span for span in spans if span["kind"] == kind]
        if not kind_spans:
            continue
        kind_all = [
            float(span["duration_ms"])
            for span in kind_spans
            if span["duration_ms"] is not None
        ]
        kind_points = [value for value in kind_all if value > 0]
        per_kind[kind] = {
            "spans": len(kind_spans),
            "duration_points": len(kind_points),
            "all_points": len(kind_all),
            "p50_ms": percentile(kind_points, 0.50),
            "p95_ms": percentile(kind_points, 0.95),
            "max_ms": round(max(kind_points), 3) if kind_points else None,
        }

    return {
        "trace_id": trace_id,
        "root": roots[0] if roots else None,
        "roots": roots,
        "meta": {
            "db": None,
            "generated_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
            "spans": len(spans),
            "counts": counts,
            "kinds_present": [kind for kind in KINDS if counts.get(kind)],
            "kinds_missing": [kind for kind in KINDS if not counts.get(kind)],
            "layout": built.get("layout"),
            "root_span_id": roots[0]["span_id"] if roots else None,
            "root_kind": roots[0]["kind"] if roots else None,
            "http_children": built.get("http_children", 0),
            "direct_task_children": built.get("direct_task_children", 0),
            "unattributed_request": built.get("unattributed_request", []),
            "step_links": built.get("step_links", {"explicit": 0, "containment": 0}),
            "leftovers": built.get("leftovers", []),
            "nodes_in_tree": len(_count_nodes(roots)),
            "duration_points": len(points),
            "all_points": len(all_durations),
            "duration_p50_ms": percentile(points, 0.50),
            "duration_p95_ms": percentile(points, 0.95),
            "duration_max_ms": round(max(points), 3) if points else None,
            "per_kind": per_kind,
            "orphans": sorted(
                span["span_id"]
                for span in spans
                if span["parent_span_id"]
                and span["parent_span_id"] not in by_id
            ),
            **({"joins": {**join_meta, "links": len(links)}} if join_meta else {}),
        },
    }


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------


def _duration_text(node: Mapping[str, Any]) -> str:
    value = node.get("duration_ms")
    return "n/a" if value is None else f"{value} ms"


def _num(value: Any) -> str:
    return "n/a" if value is None else f"{value}"


def _node_flags(node: Mapping[str, Any]) -> str:
    flags: list[str] = []
    if node.get("kind") == "task" and (node.get("attrs") or {}).get("synthetic"):
        flags.append("synthetic")
    if node.get("unattributed_request"):
        flags.append("未归属请求")
    if node.get("orphan"):
        flags.append("orphan")
    if node.get("leftover"):
        flags.append("leftover")
    if node.get("outside_task_envelope"):
        flags.append("超出 task 包络")
    return f"  [{'/'.join(flags)}]" if flags else ""


def render_markdown(view: Mapping[str, Any]) -> str:
    meta = view["meta"]
    lines = [f"# 观测树：`{view['trace_id']}`", ""]
    lines.append(
        "- spans：**{spans}**（{counts}）".format(
            spans=meta["spans"],
            counts=" / ".join(
                f"{kind} {count}" for kind, count in meta["counts"].items() if count
            )
            or "空",
        )
    )
    lines.append(
        "- 布局：`{layout}`（按时间包含建树；落库的 `parent_span_id` 未改。"
        "task 下 {http} 条 http、直接挂 task 的子节点 {direct} 条（其中未归属请求 {unattr} 条{note}）)".format(
            layout=meta["layout"],
            http=meta["http_children"],
            direct=meta.get("direct_task_children", 0),
            unattr=len(meta["unattributed_request"]),
            note="；该 trace 无 http 证据，子节点直接挂 task"
            if not meta["http_children"]
            else "",
        )
    )
    lines.append(
        "- 耗时 p50 / p95 / max：**{p50} / {p95} / {maxv} ms**"
        "（nearest-rank，duration_points={points} / all_points={allv}；"
        "0 ms 点事件照原样留在树里，不进分位数分母）".format(
            p50=_num(meta["duration_p50_ms"]),
            p95=_num(meta["duration_p95_ms"]),
            maxv=_num(meta["duration_max_ms"]),
            points=meta["duration_points"],
            allv=meta["all_points"],
        )
    )
    lines.append(f"- kinds_missing：`{meta['kinds_missing']}`")
    if meta.get("joins"):
        joins = meta["joins"]
        lines.append(
            "- join：`obs_links` {links} 行；tool 节点注解 {annotated}"
            "（readonly {readonly} / unmatched {unmatched}）".format(
                links=joins.get("links", 0),
                annotated=joins.get("annotated", 0),
                readonly=joins.get("readonly", 0),
                unmatched=joins.get("unmatched", 0),
            )
        )
    if meta["orphans"]:
        lines.append(f"- orphan（`parent_span_id` 悬空）：`{meta['orphans']}`")
    lines.append("")
    lines.append("## 分 kind 耗时（nearest-rank，分母 = `duration_ms > 0` 的点）")
    lines.append("")
    lines.append("| kind | spans | duration_points | all_points | p50 ms | p95 ms | max ms |")
    lines.append("|---|---|---|---|---|---|---|")
    for kind, item in meta["per_kind"].items():
        lines.append(
            "| {kind} | {spans} | {points} | {allv} | {p50} | {p95} | {maxv} |".format(
                kind=kind,
                spans=item["spans"],
                points=item["duration_points"],
                allv=item["all_points"],
                p50=_num(item["p50_ms"]),
                p95=_num(item["p95_ms"]),
                maxv=_num(item["max_ms"]),
            )
        )
    lines.append("")
    lines.append(
        "> 注：`task` 行是合成 rollup（子 span 的 min/max 包络），与子 span 不独立；"
        "看单层耗时请用上面的分 kind 表，聚合 p95 会被它拉高。"
    )
    lines.append("")
    lines.append("## 树（task → http → step → phase/tool，llm/approval/revision 挂在包含它的 http 下）")
    lines.append("")

    def walk(node: Mapping[str, Any], depth: int) -> None:
        indent = "  " * depth
        join_text = node.get("join_text")
        lines.append(
            f"{indent}- `{node['name']}` · {node['kind']} · {node['status']} · "
            f"{_duration_text(node)}{_node_flags(node)}"
            + (f"  {join_text}" if join_text else "")
        )
        for child in node["children"]:
            walk(child, depth + 1)

    if not view["roots"]:
        lines.append("- （该 trace 无 span）")
    for root in view["roots"]:
        walk(root, 0)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="观测树视图（七层，md/json）")
    parser.add_argument("--db", default="obs/obs.db", help="SQLite 路径（默认 obs/obs.db）")
    parser.add_argument("--trace-id", required=True, help="例如 tr-task-0001")
    parser.add_argument("--format", choices=["md", "json"], default="md")
    parser.add_argument("--out", default="", help="输出文件（默认打印到 stdout）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"[trace_view] ERROR: db not found: {db_path}", file=sys.stderr)
        return 2
    store = ObsStore(db_path)
    try:
        spans = store.spans(trace_id=args.trace_id)
        trace_ids = store.trace_ids()
        links = store.links(trace_id=args.trace_id)
    finally:
        store.close()
    if not spans:
        print(
            f"[trace_view] ERROR: trace not found: {args.trace_id}（已知 trace: {trace_ids[:10]}）",
            file=sys.stderr,
        )
        return 2
    view = build_view(spans, args.trace_id, links)
    view["meta"]["db"] = str(db_path)
    if args.format == "json":
        text = json.dumps(view, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    else:
        text = render_markdown(view)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(
            f"[trace_view] trace={args.trace_id} spans={view['meta']['spans']} "
            f"layout={view['meta']['layout']} nodes={view['meta']['nodes_in_tree']} "
            f"kinds={view['meta']['kinds_present']} out={out}"
        )
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
