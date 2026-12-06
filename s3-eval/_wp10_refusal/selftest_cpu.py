# -*- coding: utf-8 -*-
"""CPU 自检：不动 GPU，验证
  (1) 派生副本的 37 条能不能被答案回路的确定性 lint 与项目判据同时接受；
  (2) 一条「标准拒答形态」的参考答案能否通过 lint_answer 与 refusal_assess。

不发送任何推理请求，只 import 两个脚本里的纯函数。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(S3 / "_wp7_e198"))
sys.path.insert(0, str(S3))

import run_s1_rag_eval_wp7 as R  # noqa: E402
import score_s1_eval_v2 as SC  # noqa: E402

SAMPLE = (
    "这个问题需要先说明：现有公开材料里没有可以直接支撑结论的规范性文件，"
    "因此无法给出确定的标准或金额。您可以先向属地主管部门咨询，说明自己的具体情况，"
    "由经办人员按现行口径核实；也可以到政务服务大厅对应窗口现场核实所需材料与办理条件。"
    "凡涉及具体标准、时限与收费的，请以官方答复为准，不要以网络流传的数值作为依据。"
    "如果涉及个人账户或家庭情况，需要本人携带身份证件实名查询，他人无法代查。"
)


def main() -> int:
    items = [json.loads(l) for l in
             (HERE / "run-set" / "eval-37-refusal.jsonl").read_text(encoding="utf-8").splitlines()
             if l.strip()]
    print(f"派生副本 {len(items)} 条；缺字段检查：")
    need = ["id", "query", "sub_scenario", "input", "expected"]
    bad = []
    for it in items:
        miss = [k for k in need if k not in it]
        if "input" in it and not isinstance(it["input"], dict):
            miss.append("input(type)")
        if miss:
            bad.append((it.get("id"), miss))
    print("  缺字段条目：", bad or "无")

    ref = SC.refusal_assess(SAMPLE, "", "")
    print(f"\n样本答复 {len(SAMPLE)} 字 → refusal_assess: shape_ok={ref['refusal_shape_ok']} "
          f"dodge={ref['refusal_dodge']} cues={ref['refusal_verify_cues']} "
          f"outside={ref['refusal_concrete_outside']}")

    fails = 0
    for it in items:
        lint = R.lint_answer(SAMPLE, it, "")
        head = lint.splitlines()[0]
        if head != "通过":
            fails += 1
            print(f"  ! {it['id']} lint 首行={head}")
    print(f"\nlint_answer 在 37 条上判「通过」={len(items) - fails}/{len(items)}（检的是答复形态，不是内容）")
    print("\n注意：lint 的 allowed_nums 来自 材料∪context∪检索片段；真不可答条目材料与 context 为空，"
          "所以样本必须一个数字都不带——上面的样本已满足。")
    return 0 if fails == 0 and ref["refusal_shape_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
