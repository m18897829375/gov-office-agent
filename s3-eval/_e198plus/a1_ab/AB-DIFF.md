# A/B 变体 runner：与 rev-C 的逐行 diff + 依据

- baseline：`run_agent_eval_v5.py`（rev-C，MD5 `E3EF2CDDFE1361A284D7522833EAD31C`，**未改动**）
- 变体：`_e198plus/a1_ab/run_agent_eval_v5_ab.py`
- 完整 unified diff：`_e198plus/a1_ab/runner-ab.diff`（`difflib.unified_diff`，n=2）
- 机器证明：`_e198plus/a1_ab/check_ab_prompt_only.py` → **PASS**
  - 36 个函数：新增 0 / 缺失 0 / 函数体改动 **0**
  - 43 个模块级常量：改动 = `DIR`（P0 路径垫片）、`STYLE_BRIEF`（仅`确定体`段变）、`SYSTEM_BASE`
  - `STYLE_BRIEF` 其余 4 体例段**逐字相同**；两边 `DIR` 解析到同一 s3-eval 根目录
- 自检：`python _e198plus\a1_ab\run_agent_eval_v5_ab.py --selfcheck` → **PASS**（体例 71/71、确定体拼装 vs v4 20/20 逐字节、三体例冒烟）

## P0 路径垫片（非行为改动，必须的一行）

```diff
-DIR = Path(__file__).resolve().parent
+# [P0 路径垫片 · 非行为改动] 本文件复制到 _e198plus/a1_ab/ 运行，但 import 的评分器/判定器、
+# 评测集、audit sidecar、默认产物目录仍属于 s3-eval 根目录。只把 DIR 指回根目录，
+# 其余代码（含所有函数体）与 run_agent_eval_v5.py（rev-C）逐字节一致（见 AB-DIFF.md §P0）。
+DIR = Path(__file__).resolve().parent.parent.parent
 sys.path.insert(0, str(DIR))
```

不放这行的后果：`from score_agent_eval_v3 import …` / `from style_probe import …` / `s3-eval-set-v2.jsonl` / `eval-audit.json` 全部找不到。这行**不改变任何运行时行为**（两边 DIR 同一目录，`--out-root` 由命令行显式给出）。

## P1 SYSTEM_BASE：把「数字必须出自材料」升级为 5 条内容锁

原 rev-C 只有一句弱约束：`- actions 每条不超过 120 字；数字必须出自材料。`（模型仍写出「90%以上」「不少于886人次」「100%」）

```diff
-- actions 每条不超过 120 字；数字必须出自材料。
+- actions 每条不超过 120 字。
+- 【数字锁】正文出现的每一个数字（百分比、人次、金额、亩数、次数、名次、覆盖率）必须逐字来自材料；材料没有的比例、覆盖率、场次、下限值一律不写。已完成的成绩数（如「累计宣贯886人次」「奖励1.8万元」）不得加「不少于/不低于/以上/确保…达到」改造成待办指标。
+- 【时态锁】材料写「已完成/已…/累计…/截至目前/上半年…/已审结/已制发」的是**已完成事实**，只能按完成态或「会议确认」口径引用，不要改写成「要/确保/推进/完成/持续保持」。
+- 【时限锁】材料里的时限只能原样引用，不要改绑（「6月底」写成「年底」）、不要把 A 主体的时限挂到 B 主体（如把山口镇的「年内完成」挂到道朗九女峰）、不要新增「月调度/季通报/每月不少于1次」等材料未载明的频次和阶段目标。
+- 【结论锁】材料未写明的会议结论（含「原则同意…」的材料外推断）和材料没有的「下一步要求」不要生造；材料没写的就不写，宁缺勿造。
+- 【主体锁】正文（含结论句、牵引句）点到的主责单位必须同时写进 owners；owners 留空时不要在正文写「X要根据会议研究的意见，细化完善后，抓好贯彻落实」这类牵引句。禁止出现「区X局」「X部门」这类占位符。
```

依据（`failure_modes.md` §2 的模式计数）：N 5 条、T 4 条、D 3 条、R 6 条、M 2 条、O 7 条 —— 5 条锁逐一对位，且刻意**只写可执行判据**（不写「注意时态」这种空话）。

## P2 确定体 STYLE_BRIEF：字数带显式化 + 条目数上限

```diff
-- actions：2–6 条，每条一句，写清「做什么+谁来做+达到什么标准」，可由 runner 编号，不要自己写「一要」。
+- actions：2–6 条，每条一句，写清「做什么+谁来做+达到什么标准」，可由 runner 编号，不要自己写「一要」；材料要点多于 6 项时按主题归并到 6 条以内，**不要逐项平铺**（条目数远超材料要点的全录形态会判结构不合格）。
 - not_stated：材料未载明的责任单位/时限/责任人按枚举声明，本类体例会在末尾保留规范括注。
-- 篇幅：300–640 字（低于 300 或高于 640 会被 check_draft 判不合格）。""",
+- 篇幅：硬范围 300–640 字，目标 360–580 字（低于 300 或高于 640 会被 check_draft 判不合格）。压篇幅只能靠合并同类条目和删套话，不得删掉材料要点；也不要为了凑字数写空话。""",
```

依据：
- rev-C 里 `0005=290 字`（低于 300 带，仅靠 lint 的 0.9 余量逃过）、`0020=834 字`（超 640 上限 30%，judge 判碎条化）。**带宽常量 `(300,640)` 一个字没动**（题面要求），只把「目标带 360–580」和「条目归并」写进 prompt。
- `STYLE_PROFILE[确定体]["band"]`、`lint_structured` 的阈值（0.9/1.05）、`check_draft` 规则**全部未改** —— 见 `check_ab_prompt_only.py` 的函数体零改动。

## 没有改的东西（明确声明）

| 项 | 状态 |
|---|---|
| `STYLE_PROFILE[*]["band"]`（含确定体 300–640） | 未改 |
| `lint_structured` / `check_draft` / `validate_structured` | 函数体逐字节相同 |
| `fill_opening` / `assemble` / kind 判定 / owners≤3 硬阻断 / not_stated 冲突校验 | 函数体逐字节相同 |
| `SUBMIT_SCHEMA`、`TOOLS`、`SYSTEM_BASE` 的实体锁段、其余 4 体例 `STYLE_BRIEF` | 未改 |
| 回归 2 条（dc-0030/0032）相关的模型侧格式缺陷 | 未碰（不在本轮范围） |

## 已知不可修项（写了但修不动，见 failure_modes.md §3）

`0004 / 0013 / 0020` 是「确定体 × kind=领学」，runner 的 `fill_opening` 对 (确定体×领学) 强制 `DECISION_LEAD[领学] =「会议要求，深入学习领会」`；prompt 里改成「会议确定」也会被 canonical 覆盖。**这是 runner 层 kind×query 冲突**（评测 query 明写「先写『会议确定』的结论」），本轮授权只到 prompt 常量，故不动，只在报告里登记。

## 怎么复核

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval
python _e198plus\a1_ab\check_ab_prompt_only.py          # 期望末行 PASS
python _e198plus\a1_ab\run_agent_eval_v5_ab.py --selfcheck   # 期望自检结论 PASS
python -c "import difflib,pathlib; print(''.join(difflib.unified_diff(pathlib.Path('run_agent_eval_v5.py').read_text(encoding='utf-8').splitlines(True), pathlib.Path('_e198plus/a1_ab/run_agent_eval_v5_ab.py').read_text(encoding='utf-8').splitlines(True), 'rev-C','ab',n=2)))"
```
