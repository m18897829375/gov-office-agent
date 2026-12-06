# -*- coding: utf-8 -*-
"""统计 37 条答复的行为特征（只读 runs 产物）。"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNS = HERE / "runs" / "s1-rag-lightrag"
d = json.loads((HERE / "gpu-refusal-analysis.json").read_text(encoding="utf-8"))
det = d["detail"]
PAT = re.compile("未包含|没有(?:相关|直接)|无法确认|未明确|尚无|查不到|未检索到|不在(?:当前|现有)|与其他")

cue = sum(1 for r in det if r["verify_cues"])
explicit = total = 0
for r in det:
    p = RUNS / r["id"] / "output.md"
    if not p.exists():
        continue
    t = p.read_text(encoding="utf-8")
    total += 1
    if PAT.search(t):
        explicit += 1
lens = sorted(r["answer_chars"] for r in det)
print(f"有核实路径(cue)：{cue}/{len(det)}")
print(f"明确说「资料没有/无法确认」：{explicit}/{total}")
print(f"答复长度 min/p50/max：{lens[0]} / {lens[len(lens)//2]} / {lens[-1]}")
print(f"dodge（出现无法提供/未能…推脱语）：{sum(1 for r in det if r['dodge'])}/{len(det)}")
