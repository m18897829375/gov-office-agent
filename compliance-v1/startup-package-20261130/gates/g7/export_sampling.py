#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G7 导出件标识抽样 20 份：从真实产物的导出边界取副本，逐份机检三层标识。

为什么不是"另写一份带标识的样例"：门禁判的是**导出路径有没有加标识**。本脚本因此
只做三件事，每件都可核对：

1. **确定总体**：`harness-v1/**/artifacts/<task>/r<NNNN>/(draft|final).md`（真实跑盘产物，
   逐份列进 `population.txt`，可复算）；
2. **确定性抽样**：`random.Random(seed=20261130).sample(总体, 20)`（种子写死在脚本里，
   同样的总体得同样的 20 份）；
3. **走导出函数**：`scenarios.artifacts.export_marked(...)` —— 只读原件、写带标识副本，
   再对副本跑 `scenarios.ai_marking.verify_mark`（显式声明行 / 文末标识块 / 零宽水印 /
   正文摘要），并复核**原件 sha256 未变**。

用法（在 `harness-v1/` 的上级目录或任意目录均可）：
    python compliance-v1/startup-package-20261130/gates/g7/export_sampling.py
产物：
    exports/              20 份带标识导出件
    sampling-20.md        抽样表（人读）
    sampling-20.json      抽样表（机读，含每份的四项布尔与摘要）
    raw/export-sampling.txt  原始控制台输出
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATES = HERE.parent
PKG = GATES.parent
COMPLIANCE = PKG.parent
ROOT = COMPLIANCE.parent
HARNESS = ROOT / "harness-v1"
for _p in (HARNESS / "src", HARNESS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from scenarios.artifacts import export_marked  # noqa: E402
from scenarios.ai_marking import MARKING_FIELDS  # noqa: E402

SEED = 20261130
SAMPLE_SIZE = 20
ARTIFACT_RE = re.compile(r"^(?P<artifact>draft|final)\.md$")
REV_RE = re.compile(r"^r(?P<rev>\d{4})$")


def discover_population() -> list[dict]:
    """扫描真实产物总体：<run_root>/artifacts/<task>/r<NNNN>/(draft|final).md。"""
    found: list[dict] = []
    for path in sorted(HARNESS.rglob("*.md")):
        if "node_modules" in path.parts:
            continue
        art = ARTIFACT_RE.match(path.name)
        if not art:
            continue
        rev_dir = path.parent
        task_dir = rev_dir.parent
        if rev_dir.parent.parent.name != "artifacts":
            continue
        rev_match = REV_RE.match(rev_dir.name)
        if not rev_match:
            continue
        run_root = rev_dir.parent.parent.parent
        found.append(
            {
                "run_root": run_root,
                "run": run_root.relative_to(HARNESS).as_posix(),
                "task_id": task_dir.name,
                "revision": int(rev_match.group("rev")),
                "artifact": path.name,
                "source": path.relative_to(HARNESS).as_posix(),
            }
        )
    return found


def export_one(item: dict, dest_root: Path, index: int) -> dict:
    """每一份抽样导出到独立子目录，避免不同 run 的同名产物互相覆盖。"""
    dest = dest_root / f"{index:02d}"
    receipt = export_marked(
        item["run_root"],
        task_id=item["task_id"],
        revision=item["revision"],
        artifact=item["artifact"],
        dest_dir=dest,
        scenario="G7-sampling",
        # 历史产物没有可考的复核人：**留空**，标识就写"复核状态见文末"，不编一个复核人
        approver="",
        finalized_at="",
    )
    marking = receipt["marking"]
    row = {
        **{k: item[k] for k in ("run", "task_id", "revision", "artifact", "source")},
        "export": Path(receipt["export"]["path"]).relative_to(dest_root).as_posix(),
        "source_sha256": receipt["source"]["sha256"],
        "export_sha256": receipt["export"]["sha256"],
        "source_unchanged": receipt["source_unchanged"],
        "lines_preserved": receipt["lines_preserved"],
        "marking": {name: bool(marking[name]) for name in MARKING_FIELDS},
        "marked": bool(marking["ok"]),
    }
    return row


def render_markdown(rows: list[dict], seed: int, population: int, generated_at: str) -> str:
    complete = sum(1 for r in rows if r["marked"])
    rate = complete / len(rows) if rows else 0.0
    lines = [
        "# G7 导出件标识抽样（20 份）",
        "",
        f"- 生成时间：{generated_at}",
        f"- 总体：`harness-v1/**/artifacts/<task>/r<NNNN>/(draft|final).md` 共 **{population}** 份（逐份见 `population.txt`）",
        f"- 抽样方法：`random.Random({seed}).sample(总体, {len(rows)})`，种子固定可复算",
        "- 标识三层：①首行显式声明 ②文末标识块（任务/版本/复核人/摘要）③零宽水印（编码正文 sha256 前 16 位）",
        f"- **标识齐全：{complete}/{len(rows)}（{rate * 100:.0f}%）**",
        "",
        "| # | 源 run | 任务 | 版本 | 文件 | 源 sha256 | 导出件 | 显式声明 | 文末标识块 | 零宽水印 | 正文摘要一致 | 标识齐全 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for index, row in enumerate(rows, 1):
        mark = row["marking"]
        lines.append(
            "| {} | `{}` | {} | r{:04d} | {} | `{}` | `{}` | {} | {} | {} | {} | {} |".format(
                index,
                row["run"],
                row["task_id"],
                row["revision"],
                row["artifact"],
                row["source_sha256"].split(":", 1)[1][:12],
                row["export"],
                "✓" if mark["declaration_ok"] else "✗",
                "✓" if mark["footer_ok"] else "✗",
                "✓" if mark["watermark_ok"] else "✗",
                "✓" if mark["digest_match"] else "✗",
                "**✓**" if row["marked"] else "**✗**",
            )
        )
    lines += [
        "",
        "## 附加核对（证明「加标识」没有动原件）",
        "",
        f"- 原件 sha256 导出前后一致：{sum(1 for r in rows if r['source_unchanged'])}/{len(rows)}",
        f"- 原件正文逐行保留在导出件中：{sum(1 for r in rows if r['lines_preserved'])}/{len(rows)}",
        "",
        "> 说明：导出件是**副本**，`write_artifact` 写下的原件与既有断言（含摘要、行数、校验）完全未改动。",
        "> 本表是**技术验证材料**，签字后方可作为 G7 门禁证据。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="G7 导出件标识抽样 20 份")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--size", type=int, default=SAMPLE_SIZE)
    ap.add_argument("--out", default=str(HERE))
    args = ap.parse_args(argv)
    out = Path(args.out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    (out / "exports").mkdir(parents=True, exist_ok=True)

    population = discover_population()
    if len(population) < args.size:
        print(f"[g7] 总体不足：{len(population)} < {args.size}", file=sys.stderr)
        return 1
    (out / "population.txt").write_text(
        "\n".join(item["source"] for item in population) + "\n", encoding="utf-8"
    )

    rng = random.Random(args.seed)
    picked = rng.sample(population, args.size)
    rows = [export_one(item, out / "exports", index) for index, item in enumerate(picked, 1)]

    generated_at = datetime.now().isoformat(timespec="seconds")
    for row in rows:
        print(
            "[g7] {status} {task} r{rev:04d} {artifact} -> {export} 标记={flag} 原件未变={same} 行保留={kept}".format(
                status="OK " if row["marked"] else "BAD",
                task=row["task_id"],
                rev=row["revision"],
                artifact=row["artifact"],
                export=row["export"],
                flag="齐全" if row["marked"] else "缺失",
                same=row["source_unchanged"],
                kept=row["lines_preserved"],
            )
        )
    complete = sum(1 for r in rows if r["marked"])
    print(
        f"[g7] 标识齐全率 {complete}/{len(rows)} = {complete / len(rows) * 100:.0f}%"
    )

    payload = {
        "generated_at": generated_at,
        "seed": args.seed,
        "sample_size": len(rows),
        "population_size": len(population),
        "population_file": "population.txt",
        "marking_complete": complete,
        "marking_rate": round(complete / len(rows), 4),
        "rows": rows,
    }
    (out / "sampling-20.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    markdown = render_markdown(rows, args.seed, len(population), generated_at)
    (out / "sampling-20.md").write_text(markdown, encoding="utf-8")

    text = "\n".join(
        [
            f"generated_at={generated_at}",
            f"population={len(population)} sample={len(rows)} seed={args.seed}",
            f"marking_complete={complete}/{len(rows)}",
            f"source_unchanged={sum(1 for r in rows if r['source_unchanged'])}/{len(rows)}",
            f"lines_preserved={sum(1 for r in rows if r['lines_preserved'])}/{len(rows)}",
        ]
    ) + "\n"
    (out / "raw" / "export-sampling.txt").write_text(text, encoding="utf-8")
    print(f"[g7] 抽样表：{out / 'sampling-20.md'}")
    return 0 if complete == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
