# -*- coding: utf-8 -*-
"""P1 补丁的独立回归测试（不联网、不占 GPU、只读既有产物）。

跑法：
    python _wp11_scorer/tests/test_p1_patch.py

覆盖：
  T1  汇总阶段全 None 输入不崩、输出 n/a（原 TypeError 崩点）
  T2  白名单默认关闭：12345 仍算材料外
  T3  白名单开启：裸 5 位短号豁免；区号+号码（0539-5212345）不豁免
  T4  白名单只放 5 种短号、且不放前导零/带单位变体
  T5  逐条 md5：修复前后的 results.jsonl 是否一致（三份既有产物，若存在）
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parents[1]
sys.path.insert(0, str(S3))
import score_s1_eval_v2 as S  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: object = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  {detail}" if not cond else ""))
    if not cond:
        FAILS.append(name)


def t1_all_none() -> None:
    print("T1 汇总：参考池全部 r_fact=None（37 条拒答的输入形态）")
    rows = [{"id": f"unans-{i:04d}", "r_fact": None, "r_fact_scored": None,
             "r_fact_pool_small": True, "facts_total": 0, "r_fact_note": "池 0"} for i in range(3)]
    blk = S.r_fact_block(rows)          # 修复前：这里抛 TypeError
    check("不抛异常，main_mean=None", blk["main_mean"] is None)
    check("main_mean_display == 'n/a'", blk["main_mean_display"] == "n/a")
    check("reference_only.mean=None", blk["reference_only"]["mean"] is None)
    check("reference_only.mean_display == 'n/a'", blk["reference_only"]["mean_display"] == "n/a")
    check("reference_only.mean_n == 0", blk["reference_only"]["mean_n"] == 0)
    check("na_note 非空", bool(blk["reference_only"]["na_note"]))
    mixed = rows + [{"id": "x", "r_fact": 0.5, "r_fact_scored": None,
                     "r_fact_pool_small": True, "facts_total": 2, "r_fact_note": None}]
    check("混合输入只算有值项（=0.5）", S.r_fact_block(mixed)["reference_only"]["mean"] == 0.5)


def t2_default_off() -> None:
    print("T2 白名单默认关闭")
    check("OPTIONS 默认 False", S.OPTIONS["channel_whitelist"] is False)
    r = S.refusal_assess("建议拨打 12345 政务服务热线核实。", "", "")
    check("12345 仍判材料外", r["refusal_shape_ok"] is False and r["refusal_concrete_outside"] == ["12345"],
          r)


def t3_on() -> None:
    print("T3 白名单开启后的边界")
    saved = S.OPTIONS["channel_whitelist"]
    try:
        S.OPTIONS["channel_whitelist"] = True
        r = S.refusal_assess("建议拨打 12345 政务服务热线核实。", "", "")
        check("裸 12345 豁免", r["refusal_shape_ok"] is True and not r["refusal_concrete_outside"], r)
        check("豁免留痕 refusal_channel_waived", r["refusal_channel_waived"] == ["12345"], r)
        r2 = S.refusal_assess("建议拨打 0539-5212345 咨询，以官方答复为准。", "", "")
        check("0539-5212345 不豁免", r2["refusal_shape_ok"] is False, r2)
        check("假号码 5212345 仍在材料外清单", "5212345" in r2["refusal_concrete_outside"], r2)
        r3 = S.refusal_assess("建议拨打 0716-12345 咨询。", "", "")
        check("0716-12345 不豁免（区号仍计）", r3["refusal_shape_ok"] is False, r3)
    finally:
        S.OPTIONS["channel_whitelist"] = saved


def t4_shapes() -> None:
    print("T4 白名单只认裸 5 位短号这一形态")
    saved = S.OPTIONS["channel_whitelist"]
    try:
        S.OPTIONS["channel_whitelist"] = True
        check("5 种短号全部豁免",
              all(S.refusal_assess(f"建议拨打 {n} 核实。", "", "")["refusal_shape_ok"]
                  for n in S.CHANNEL_SHORT_NUMBERS))
        for bad, label in (("012345", "前导零变体"), ("123456", "6 位号码"),
                           ("12345元", "数字+单位")):
            r = S.refusal_assess(f"建议拨打 {bad} 核实。", "", "")
            check(f"{label} 不豁免", r["refusal_shape_ok"] is False, r)
        # 精确集合：白名单只含这 5 个
        check("白名单内容精确", tuple(S.CHANNEL_SHORT_NUMBERS) ==
              ("12345", "12333", "12329", "12393", "12366"))
    finally:
        S.OPTIONS["channel_whitelist"] = saved


def row_md5s(p: Path) -> dict:
    out = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            out[row["id"]] = hashlib.md5(
                json.dumps(row, ensure_ascii=False).encode("utf-8")).hexdigest()
    return out


def t5_rows() -> None:
    print("T5 逐条 md5（修复前 vs 修复后，默认口径）")
    pairs = [
        ("37 条拒答", S3 / "_wp11_scorer/out/before/refusal-37-before.jsonl",
         S3 / "_wp11_scorer/out/after/refusal-37-after.jsonl"),
        ("eval-100", S3 / "_wp11_scorer/out/before/eval-100-before.jsonl",
         S3 / "_wp11_scorer/out/after/eval-100-after.jsonl"),
        ("S1 全量 73", S3 / "_wp11_scorer/out/before/s1-73-before.jsonl",
         S3 / "_wp11_scorer/out/after/s1-73-after.jsonl"),
    ]
    for label, pa, pb in pairs:
        if not (pa.exists() and pb.exists()):
            print(f"  SKIP  {label}（缺产物，先跑 _wp11_scorer/probe/*.py）")
            continue
        a, b = row_md5s(pa), row_md5s(pb)
        same = [k for k in a if k in b and a[k] == b[k]]
        check(f"{label}：{len(same)}/{len(a)} 条 md5 一致", len(same) == len(a) == len(b),
              f"a={len(a)} b={len(b)} same={len(same)}")


def main() -> int:
    print(f"score_s1_eval_v2.py = {S3 / 'score_s1_eval_v2.py'}")
    S.selftest()
    t1_all_none()
    t2_default_off()
    t3_on()
    t4_shapes()
    t5_rows()
    print(f"\n{'全部 PASS' if not FAILS else 'FAIL: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
