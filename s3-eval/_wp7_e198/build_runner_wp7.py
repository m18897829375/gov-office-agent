# -*- coding: utf-8 -*-
"""WP7：生成 `run_s1_rag_eval_wp7.py`（= `run_s1_rag_eval.py` 的 3 行常量改动副本）。

只改 3 处常量，其余逻辑与提示词**逐字不变**（生成后自动 diff 校验）：
  1. DIR        : Path(__file__).parent            -> Path(__file__).resolve().parents[1]
  2. 新增       : OUT_ROOT = <_wp7_e198>/eval-100/runs
  3. out_root   : DIR / "runs" / f"s1-rag-{arm}"   -> OUT_ROOT / f"s1-rag-{arm}"

理由：原运行器把产物固定写到 `s3-eval/runs/s1-rag-<arm>/`，那里已有历史产物
（53 条 output.md），直接跑会「跳过已有产物 → 新旧批次混在一起」并且污染历史目录。
"""
from __future__ import annotations

import difflib
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent
SRC = S3 / "run_s1_rag_eval.py"
DST = OUT / "run_s1_rag_eval_wp7.py"

REPL = [
    ('DIR = Path(__file__).resolve().parent\n',
     'DIR = Path(__file__).resolve().parents[1]  # WP7: 指向 s3-eval 根（原为脚本所在目录）\n'
     'OUT_ROOT = Path(__file__).resolve().parent / "eval-100" / "runs"  # WP7: 新增，隔离产物\n'),
    ('    out_root = DIR / "runs" / f"s1-rag-{args.arm}"\n',
     '    out_root = OUT_ROOT / f"s1-rag-{args.arm}"  # WP7: 改写到 _wp7_e198/eval-100/runs\n'),
]


def main() -> int:
    src = SRC.read_text("utf-8")
    out = src
    for old, new in REPL:
        assert out.count(old) == 1, f"锚点出现 {out.count(old)} 次：{old!r}"
        out = out.replace(old, new)
    hdr = ('# -*- coding: utf-8 -*-\n'
           '# ！！WP7 派生副本：仅 3 处常量与 run_s1_rag_eval.py 不同（见 _wp7_e198/build_runner_wp7.py）。\n'
           '# 原文件未被修改。\n')
    DST.write_text(hdr + out, encoding="utf-8")

    diff = list(difflib.unified_diff(src.splitlines(), out.splitlines(),
                                     "run_s1_rag_eval.py", "run_s1_rag_eval_wp7.py",
                                     lineterm="", n=1))
    (OUT / "RUNNER-DIFF.txt").write_text("\n".join(diff) + "\n", encoding="utf-8")
    print("\n".join(diff))
    print(f"\n写成 {DST.name}；diff 行数 {len(diff)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
