#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据飞轮：反馈 → 候选 → 提升（待审文件）→ 关联回归。

设计要点（诚实边界）：
- **本地文件存储**（JSONL），无服务、无网络；所有写入是追加式，可审计。
- **幂等**：`submit_feedback` 以 `(task_id, label, note)` 派生 id；重复提交返回同一条。
- **不自动写回归**：`promote` 只产出 `pending/` 待审文件；`link_regression` 只记录关联，
  真正写入 `eval/regressions/cases.json` 必须由人审后手工完成。
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Mapping


class FlywheelError(RuntimeError):
    """输入不可用或状态非法。"""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _record_id(*parts: Any) -> str:
    return "fb-" + hashlib.sha256(_canonical(list(parts)).encode("utf-8")).hexdigest()[:12]


class Flywheel:
    """文件式飞轮存储。目录布局：

    ```
    <store>/
    ├─ feedback.jsonl        # 原始反馈（追加）
    ├─ promotions.jsonl      # 提升动作（追加）
    ├─ links.jsonl           # 候选↔回归关联（追加）
    ├─ pending/<id>.json     # 待审数据集条目（由 promote 生成）
    └─ pending_regressions.json  # 待审回归条目汇总（由 link 生成）
    ```
    """

    def __init__(self, store_dir: str | Path) -> None:
        self.dir = Path(store_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.feedback_path = self.dir / "feedback.jsonl"
        self.promotions_path = self.dir / "promotions.jsonl"
        self.links_path = self.dir / "links.jsonl"
        self.pending_dir = self.dir / "pending"

    # -- 读写 ---------------------------------------------------------------

    def _read(self, path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        out: list[dict[str, Any]] = []
        for lineno, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise FlywheelError(f"{path.name}:{lineno}: invalid json: {exc}") from exc
            if isinstance(obj, dict):
                out.append(obj)
        return out

    def _append(self, path: Path, row: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(_canonical(row) + "\n")

    # -- 反馈 ---------------------------------------------------------------

    def submit_feedback(
        self,
        *,
        task_id: str,
        label: float | int | str,
        note: str = "",
        source: str = "user",
        trace_id: str | None = None,
    ) -> dict[str, Any]:
        """追加一条反馈；同 (task_id,label,note) 幂等。"""
        if not task_id:
            raise FlywheelError("task_id is required")
        try:
            label_num = float(label)
        except (TypeError, ValueError) as exc:
            raise FlywheelError(f"label must be numeric-ish: {label!r}") from exc
        if not (-1.0 <= label_num <= 1.0):
            raise FlywheelError(f"label out of range [-1,1]: {label_num}")
        rid = _record_id(task_id, label_num, note)
        for existing in self._read(self.feedback_path):
            if existing.get("id") == rid:
                return {"id": rid, "created": False, "record": existing}
        row = {
            "id": rid,
            "task_id": task_id,
            "label": label_num,
            "note": note,
            "source": source,
            "trace_id": trace_id,
            "ts": _now(),
        }
        self._append(self.feedback_path, row)
        return {"id": rid, "created": True, "record": row}

    # -- 候选与提升 ---------------------------------------------------------

    def _promoted_ids(self) -> set[str]:
        return {str(r.get("candidate_id")) for r in self._read(self.promotions_path)}

    def list_candidates(self, *, min_label: float = 0.0, include_promoted: bool = False) -> list[dict[str, Any]]:
        promoted = self._promoted_ids()
        out: list[dict[str, Any]] = []
        for row in self._read(self.feedback_path):
            if float(row.get("label", 0.0)) < min_label:
                continue
            promoted_flag = str(row.get("id")) in promoted
            if promoted_flag and not include_promoted:
                continue
            item = dict(row)
            item["candidate_id"] = row.get("id")
            item["promoted"] = promoted_flag
            out.append(item)
        return out

    def promote(self, candidate_id: str) -> dict[str, Any]:
        """把候选提升为"待审数据集条目"（写 pending/<id>.json，**不写 eval/**）。"""
        feedback = {str(r.get("id")): r for r in self._read(self.feedback_path)}
        if candidate_id not in feedback:
            raise FlywheelError(f"unknown candidate: {candidate_id}")
        if candidate_id in self._promoted_ids():
            path = self.pending_dir / f"{candidate_id}.json"
            return {"candidate_id": candidate_id, "created": False, "path": str(path)}
        self.pending_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "id": f"promoted-{candidate_id}",
            "task_id": feedback[candidate_id].get("task_id"),
            "label": feedback[candidate_id].get("label"),
            "note": feedback[candidate_id].get("note"),
            "source": feedback[candidate_id].get("source"),
            "review_required": True,
            "kind": "dataset_candidate",
        }
        path = self.pending_dir / f"{candidate_id}.json"
        path.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
        self._append(
            self.promotions_path,
            {"candidate_id": candidate_id, "path": str(path), "ts": _now()},
        )
        return {"candidate_id": candidate_id, "created": True, "path": str(path)}

    # -- 回归关联 -----------------------------------------------------------

    def link_regression(self, *, candidate_id: str, regression_id: str) -> dict[str, Any]:
        """记录"候选 → 回归用例"关联；幂等；只写待审汇总，不直接改 eval/。"""
        if not candidate_id or not regression_id:
            raise FlywheelError("candidate_id and regression_id are required")
        for row in self._read(self.links_path):
            if row.get("candidate_id") == candidate_id and row.get("regression_id") == regression_id:
                return {"created": False, "link": row}
        row = {
            "candidate_id": candidate_id,
            "regression_id": regression_id,
            "ts": _now(),
        }
        self._append(self.links_path, row)
        pending = self.dir / "pending_regressions.json"
        items = self._read(pending) if pending.is_file() else []
        items.append({"regression_id": regression_id, "candidate_id": candidate_id, "review_required": True})
        pending.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"created": True, "link": row, "pending_file": str(pending)}

    def state(self) -> dict[str, Any]:
        return {
            "feedback": len(self._read(self.feedback_path)),
            "promotions": len(self._read(self.promotions_path)),
            "links": len(self._read(self.links_path)),
            "candidates_open": len(self.list_candidates()),
        }


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="数据飞轮（本地文件）")
    ap.add_argument("--store", required=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    fb = sub.add_parser("feedback")
    fb.add_argument("--task-id", required=True)
    fb.add_argument("--label", type=float, required=True)
    fb.add_argument("--note", default="")
    fb.add_argument("--source", default="user")
    sub.add_parser("candidates")
    pr = sub.add_parser("promote")
    pr.add_argument("--candidate", required=True)
    lk = sub.add_parser("link")
    lk.add_argument("--candidate", required=True)
    lk.add_argument("--regression", required=True)
    sub.add_parser("state")
    args = ap.parse_args(argv)

    fw = Flywheel(args.store)
    try:
        if args.cmd == "feedback":
            print(json.dumps(fw.submit_feedback(task_id=args.task_id, label=args.label, note=args.note, source=args.source), ensure_ascii=False))
        elif args.cmd == "candidates":
            print(json.dumps(fw.list_candidates(), ensure_ascii=False))
        elif args.cmd == "promote":
            print(json.dumps(fw.promote(args.candidate), ensure_ascii=False))
        elif args.cmd == "link":
            print(json.dumps(fw.link_regression(candidate_id=args.candidate, regression_id=args.regression), ensure_ascii=False))
        else:
            print(json.dumps(fw.state(), ensure_ascii=False))
        return 0
    except FlywheelError as exc:
        print(f"[flywheel] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
