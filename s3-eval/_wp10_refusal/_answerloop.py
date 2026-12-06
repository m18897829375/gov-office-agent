# -*- coding: utf-8 -*-
"""答案回路启动器：复用 WP7 runner，但把产物写到 `_wp10_refusal/runs/`。

不做逻辑改动，只覆盖模块级常量 `OUT_ROOT`（`run_s1_rag_eval_wp7.py:71`），
避免把本次候选的 run 目录写进 `_wp7_e198/eval-100/runs/`。
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent

sys.path.insert(0, str(S3 / "_wp7_e198"))
sys.path.insert(0, str(S3))

import run_s1_rag_eval_wp7 as R  # noqa: E402

R.OUT_ROOT = HERE / "runs"

if __name__ == "__main__":
    sys.argv = ["run_s1_rag_eval_wp7.py"] + sys.argv[1:]
    raise SystemExit(R.main())
