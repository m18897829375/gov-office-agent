#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""judge 校准管线：**不伪造 κ**。

协议（`05-评测与指标体系.md`）
------------------------------
1. 从评测集抽 **50 条**代表样本（分层：高/中/低风险各若干）；
2. 两名标注者**独立**给 0/1（或 0–5）分，分歧先各自记录、再裁决；
3. 同一批样本交给 judge（`--judge offline-stub` 仅冒烟；真实校准用 `--judge-url`）；
4. 算 κ：`human↔judge1`（人机一致）、`judge1↔judge2`（机器双路一致）；
5. κ < 0.7 → **不通过**，先改 rubric / 例子再重标。

本脚本的底线：**没有人工标签就只报 `pending_human_labels`，不输出任何"通过"**。
`--allow-synthetic-for-test` 只能用于单测，输出会标 `synthetic=true` 且 `status=synthetic`。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from judge import cohen_kappa, fingerprint_rows, load_labels

HERE = Path(__file__).resolve().parent
DEFAULT_LABELS = HERE / "calibration" / "labels.csv"
MIN_KAPPA = 0.7


def _numeric_pairs(rows: list[dict[str, Any]], left: str, right: str) -> tuple[list[str], list[str]]:
    a: list[str] = []
    b: list[str] = []
    for row in rows:
        lv, rv = row.get(left, ""), row.get(right, "")
        if lv == "" or rv == "":
            continue
        a.append(lv)
        b.append(rv)
    return a, b


def calibrate(
    rows: list[dict[str, Any]],
    *,
    min_kappa: float = MIN_KAPPA,
    allow_synthetic: bool = False,
) -> dict[str, Any]:
    human_rows = [r for r in rows if r.get("human", "") != ""]
    synthetic = False

    if not human_rows:
        if not allow_synthetic:
            return {
                "status": "pending_human_labels",
                "synthetic": False,
                "n_total": len(rows),
                "n_with_human": 0,
                "kappa": {},
                "message": "缺少人工标签：需 50 条双标（human 列），本轮不计算 κ、不声称校准通过",
                "labels_fingerprint": fingerprint_rows(rows),
            }
        # 仅测试：用 judge1 镜像 human，明确标记 synthetic
        for row in rows:
            if row.get("human", "") == "":
                row["human"] = row.get("judge1", "")
        human_rows = [r for r in rows if r.get("human", "") != ""]
        synthetic = True

    h1, j1 = _numeric_pairs(human_rows, "human", "judge1")
    j1b, j2 = _numeric_pairs(human_rows, "judge1", "judge2")
    kappa_human = cohen_kappa(h1, j1)
    kappa_between = cohen_kappa(j1b, j2)

    exact = sum(1 for x, y in zip(h1, j1) if x == y) / len(h1) if h1 else None
    mae = (
        sum(abs(float(x) - float(y)) for x, y in zip(h1, j1)) / len(h1) if h1 else None
    )

    passed = (
        kappa_human is not None
        and kappa_between is not None
        and kappa_human >= min_kappa
        and kappa_between >= min_kappa
    )
    if synthetic:
        status = "synthetic"
    elif passed:
        status = "calibrated"
    else:
        status = "below_threshold"

    return {
        "status": status,
        "synthetic": synthetic,
        "n_total": len(rows),
        "n_with_human": len(human_rows),
        "min_kappa": min_kappa,
        "kappa": {"human_vs_judge1": kappa_human, "judge1_vs_judge2": kappa_between},
        "exact_agreement_human_judge1": exact,
        "mae_human_judge1": mae,
        "disagreements": [
            {"case_id": r.get("case_id"), "human": r.get("human"), "judge1": r.get("judge1")}
            for r in human_rows
            if r.get("human") != r.get("judge1")
        ][:20],
        "message": (
            "仅测试用合成标签，κ 不代表真实校准"
            if synthetic
            else ("κ 达标" if passed else "κ 未达 0.7：先改 rubric/例子再重标，不得放宽阈值")
        ),
        "labels_fingerprint": fingerprint_rows(rows),
    }


def write_report(result: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "calibration.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = ["# judge 校准报告", ""]
    lines.append(f"- 状态：**{result['status']}**（synthetic={result['synthetic']}）")
    lines.append(f"- 标签：{result['n_with_human']}/{result['n_total']} 条含人工分")
    lines.append(f"- 标签指纹：`{result['labels_fingerprint']}`")
    kappa = result.get("kappa") or {}
    lines.append(f"- κ(human↔judge1)：{kappa.get('human_vs_judge1')}")
    lines.append(f"- κ(judge1↔judge2)：{kappa.get('judge1_vs_judge2')}")
    lines.append(f"- 完全一致率：{result.get('exact_agreement_human_judge1')}；MAE：{result.get('mae_human_judge1')}")
    lines.append("")
    lines.append(f"> {result['message']}")
    md = "\n".join(lines)
    (out_dir / "calibration.md").write_text(md, encoding="utf-8")
    return out_dir


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="judge 校准（Cohen's κ；无人工标签不声称通过）")
    ap.add_argument("--labels", default=str(DEFAULT_LABELS))
    ap.add_argument("--min-kappa", type=float, default=MIN_KAPPA)
    ap.add_argument("--out", default=str(HERE / "runs" / "calibration"))
    ap.add_argument(
        "--allow-synthetic-for-test",
        action="store_true",
        help="仅单测：缺 human 时用 judge1 镜像并标 synthetic，绝不声称校准通过",
    )
    args = ap.parse_args(argv)

    labels_path = Path(args.labels)
    if not labels_path.is_file():
        print(f"[calibrate] PENDING：标签文件不存在（{labels_path}），需 50 条双标后重跑", file=sys.stderr)
        return 0

    try:
        rows = load_labels(labels_path)
    except Exception as exc:  # noqa: BLE001
        print(f"[calibrate] CONFIG ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    result = calibrate(rows, min_kappa=args.min_kappa, allow_synthetic=args.allow_synthetic_for_test)
    write_report(result, Path(args.out))
    print(f"[calibrate] status={result['status']} synthetic={result['synthetic']}")
    print(f"  κ(human↔judge1)={result['kappa'].get('human_vs_judge1')}  "
          f"κ(judge1↔judge2)={result['kappa'].get('judge1_vs_judge2')}")
    print(f"  {result['message']}")
    if result["status"] == "below_threshold":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
