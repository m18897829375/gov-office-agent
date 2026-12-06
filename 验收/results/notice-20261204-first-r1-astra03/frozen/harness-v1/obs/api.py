#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""观测 API（D5）：`/obs/traces` / `/obs/traces/{trace_id}` / `/obs/alerts` 的只读 router。

- 建树**直接复用** `obs.trace_view.build_view()`：同一套 `time_containment` 七层树，
  不复制建树逻辑，也不改 `obs/trace_view.py` 的既有行为与 CLI 输出（该文件零改动）。
- **不挂进 `api/` 包、不改 `api/openapi.json`**：只有 `scripts/web_server.py` 给了
  `--obs-db` 时才 `include_router(make_router(...))`。
- `db_path` 不存在 → `make_router` 直接抛 `FileNotFoundError`（启动即报错，
  不静默返回 200 空树）。

端点：

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/obs/traces?limit=&task_id=` | `{"traces":[…],"count":n,"total":m}` |
| GET | `/obs/traces/{trace_id}` | `{"trace_id","tree","meta"}`；不存在 → 404 `trace_not_found` |
| GET | `/obs/alerts?run_dir=` | `obs.alerts.evaluate(...)` 的结果 |

`tree` 是 `trace_view` 的**根节点**（带嵌套 `children`）；极少数多根布局
（`meta.layout="kind_level_fallback"` 且 http/task 各自成根）会用一个
`_synthetic_root=true` 的包装节点包住全部根，保证**不丢节点**
（`meta.synthetic_root=true` 明示这层包装不是 span）。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from fastapi import APIRouter, Query  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from obs.alerts import evaluate  # noqa: E402
from obs.store import KINDS, ObsStore  # noqa: E402
from obs.trace_view import build_view  # noqa: E402


def _error(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def _duration_ms(start_ns: int | None, end_ns: int | None) -> float | None:
    if start_ns is None or end_ns is None:
        return None
    delta = int(end_ns) - int(start_ns)
    if delta < 0:
        return None
    return round(delta / 1_000_000, 3)


def _summaries(spans: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """按 trace 聚合：spans / kinds / 时间包络 / 总耗时 / task_id。"""
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for span in spans:
        grouped.setdefault(str(span["trace_id"]), []).append(span)

    traces: list[dict[str, Any]] = []
    for trace_id, items in grouped.items():
        starts = [int(item["start_ns"]) for item in items if item.get("start_ns") is not None]
        ends = [int(item["end_ns"]) for item in items if item.get("end_ns") is not None]
        start_ns = min(starts) if starts else None
        end_ns = max(ends) if ends else None
        kinds = {kind: 0 for kind in KINDS}
        for item in items:
            kind = str(item["kind"])
            kinds[kind] = kinds.get(kind, 0) + 1
        task_ids: dict[str, int] = {}
        for item in items:
            value = item.get("task_id")
            if value:
                task_ids[str(value)] = task_ids.get(str(value), 0) + 1
        task_id = (
            sorted(task_ids.items(), key=lambda pair: (-pair[1], pair[0]))[0][0]
            if task_ids
            else None
        )
        traces.append(
            {
                "trace_id": trace_id,
                "spans": len(items),
                "kinds": kinds,
                "start_ns": start_ns,
                "end_ns": end_ns,
                "duration_ms": _duration_ms(start_ns, end_ns),
                "task_id": task_id,
                "task_ids": sorted(task_ids),
            }
        )
    traces.sort(
        key=lambda item: (
            item["start_ns"] is None,
            item["start_ns"] if item["start_ns"] is not None else 0,
            item["trace_id"],
        )
    )
    return traces


def _synthetic_root(trace_id: str, roots: list[dict[str, Any]]) -> dict[str, Any]:
    """多根布局的包装节点：只为"不丢节点"，字段与 trace_view 的节点同形。"""
    return {
        "span_id": None,
        "name": trace_id,
        "kind": "trace",
        "status": "ok",
        "start_ns": None,
        "end_ns": None,
        "duration_ms": None,
        "duration_available": False,
        "task_id": None,
        "tenant_id": None,
        "revision": None,
        "attrs": {},
        "source_refs": [],
        "seq_in_source": None,
        "attach": "root",
        "orphan": False,
        "unattributed_request": False,
        "children": roots,
        "path": "trace[0]",
        "depth": 0,
        "_synthetic_root": True,
    }


def make_router(
    db_path: str | Path,
    *,
    run_dir: str | Path | None = None,
    report_path: str | Path | None = None,
) -> APIRouter:
    """构造 `/obs/**` 只读 router；`db_path` 不存在直接报错（不静默 200 空树）。"""
    db = Path(db_path)
    if not db.is_file():
        raise FileNotFoundError(f"obs db not found: {db}")
    default_run_dir = Path(run_dir) if run_dir else None
    report = Path(report_path) if report_path else None
    router = APIRouter(tags=["obs"])

    @router.get("/obs/traces")
    def list_traces(
        limit: int = Query(50, ge=1, le=500, description="最多返回多少条 trace"),
        task_id: str | None = Query(None, description="只保留含该 task_id 的 trace"),
    ) -> dict[str, Any]:
        store = ObsStore(db)
        try:
            spans = store.spans()
        finally:
            store.close()
        traces = _summaries(spans)
        if task_id:
            traces = [item for item in traces if task_id in item["task_ids"]]
        for item in traces:
            item.pop("task_ids", None)
        return {"traces": traces[:limit], "count": len(traces[:limit]), "total": len(traces)}

    @router.get("/obs/traces/{trace_id}")
    def get_trace(trace_id: str) -> Any:
        store = ObsStore(db)
        try:
            spans = store.spans(trace_id=trace_id)
        finally:
            store.close()
        if not spans:
            return JSONResponse(
                status_code=404,
                content=_error("trace_not_found", f"trace not found: {trace_id}"),
            )
        view = build_view(spans, trace_id)
        view["meta"]["db"] = str(db)
        roots = view["roots"]
        if len(roots) == 1:
            tree = roots[0]
        else:
            tree = _synthetic_root(trace_id, roots)
            view["meta"]["synthetic_root"] = True
        view["meta"]["roots"] = len(roots)
        return {"trace_id": trace_id, "tree": tree, "meta": view["meta"]}

    @router.get("/obs/alerts")
    def get_alerts(
        run_dir: str | None = Query(None, description="覆盖启动时的 --obs-run-dir")
    ) -> Any:
        effective = Path(run_dir) if run_dir else default_run_dir
        try:
            return evaluate(db_path=db, report_path=report, run_dir=effective)
        except FileNotFoundError as exc:  # 库在运行期被删掉
            return JSONResponse(
                status_code=503, content=_error("obs_db_missing", str(exc))
            )

    return router


__all__ = ["make_router"]
