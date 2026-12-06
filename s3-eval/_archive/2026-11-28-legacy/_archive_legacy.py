# -*- coding: utf-8 -*-
"""把早期试跑/临时探针产物移入 _archive/（只移动，不删除）。

安全约束：任何以 s1 / s2 / S1- / S2- 开头的文件都不动（子代理正在写）。
"""
import shutil
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(r"C:\Users\ASUS\Desktop\agent开发项目\s3-eval")
ARCH = DIR / "_archive" / "2026-11-28-legacy"

# 模型编造输出（含早期吹风会试跑里编造的会议地点），与"不收伪造数据"冲突
FABRICATED = ["output.md", "output_v2.md"]

# 早期试跑的提示词/结果/源码快照，不是评测数据
TRIAL = ["prompt.txt", "prompt_v2.txt", "score.json", "score_v2.json", "stats.json", "raw.html"]

# 一次性探针/调试脚本
PROBES = [
    "_probe_s1.py", "_probe_s2.py", "_probe_s2b.py", "_probe_s2c.py", "_probe_s2d.py",
    "_probe_s2e.py", "_probe_s2f.py", "_probe_s2g.py", "_probe_s2h.py", "_probe_s2i.py",
    "_probe_s2j.py", "_probe_s2k.py", "_probe_s2l.py", "_probe_s2m.py", "_audit_sets.py",
    "probe2.py", "count2.py", "count_decheng.py", "fetch_raw.py", "ay_probe.py",
    "check_decheng.py", "check_docs.py", "check_docx.py", "check_video.py",
    "dbg1.py", "dbg2.py", "dbg3.py", "dbg4.py", "dbg5.py", "dbg6.py", "dbg7.py", "dbg8.py",
]

GUARD = ("s1", "s2", "S1-", "S2-")


def main() -> int:
    ARCH.mkdir(parents=True, exist_ok=True)
    moved, skipped = [], []
    for group, names in (("fabricated", FABRICATED), ("trial", TRIAL), ("probe", PROBES)):
        for name in names:
            src = DIR / name
            if not src.exists():
                continue
            if name.lower().startswith(GUARD):
                skipped.append((name, "受保护前缀"))
                continue
            dest = ARCH / name
            if dest.exists():
                dest.unlink()
            shutil.move(str(src), str(dest))
            moved.append((name, group))
    print(f"移入 {ARCH}：{len(moved)} 个")
    for n, g in moved:
        print(f"  [{g}] {n}")
    if skipped:
        print("跳过：")
        for n, why in skipped:
            print(f"  {n}（{why}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
