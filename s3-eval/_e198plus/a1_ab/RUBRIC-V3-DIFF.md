# rubric v3 草案：与 v2 的逐行 diff + 依据（不替换 v2）

- 基线：`judge_rubric_v2.md`（**冻结，未改动**；MD5 见下方复核命令）
- 草案：`_e198plus/a1_ab/judge_rubric_v3_draft.md`（md5 `13b9d4ae72ff0e071e7096cb89c38b47`）
- 完整 unified diff：`_e198plus/a1_ab/rubric-v3.diff`
- 机器校验（`arm_e3_1.load_rubric` 读 v3 后逐块比对）：`CORE / S1 / S2 / S4 / S5 / CASES / OUTPUT / E0` **8 块与 v2 逐字节相同**，只有 `S3` 变。
  ```
  blocks ['CASES','CORE','E0','OUTPUT','S1','S2','S3','S4','S5']  md5 13b9d4ae72ff0e071e7096cb89c38b47
  CORE same= True   S1 same= True   S2 same= True   S4 same= True
  S5 same= True     CASES same= True  OUTPUT same= True  E0 same= True
  v2 system 3129 chars → v3 system 3747 chars（+618，全部落在 S3 分支段）
  ```

## 1. 唯一的行为改动：S3 `structure` 轴按体例分支

### 1.1 改动前的 v2（RUBRIC:S3 提示词块原文）

```
【S3 会议纪要/汇报改写】轴：faithfulness（…）、tense（…）、owner（…）、structure（“会议确定”起笔+分条+不得逐句全录）。
…
- 全录/碎条化（条目数远超材料要点、逐句转写）→ structure ≤3，严重者 ≤2 并记 transcription。
```

问题：`structure` 的定义是**岱岳确定体**的形态，却被当成 S3（5 体例混编）的唯一标准。rev-C 71 条的实测后果：

| 体例 | judge v2 合格率 | 主因 |
|---|---|---|
| 解读体（历下 15） | **0/15** | 14 条 `structure=2`；`lx-0001`、`lx-0006` 其余三轴全 4 分，仅因「没写会议确定」被判不合格 |
| 议程体（茌平 4） | 0/4 | 同上（`（一）听取了…` 被当结构不合规） |
| 叙事体（德城 32） | 18.8% | `structure≤2` 命中 16 条 |
| 确定体（岱岳 20） | 45.0% | 也有 3 条是「确定体×领学」被误扣 |

### 1.2 diff（7 处，全部在 S3）

```diff
 【S3 会议纪要/汇报改写】轴：faithfulness（事实溯源：数字/单位/地名逐项可在材料中找到）、tense（完成态 vs 待办态）、owner（牵头/配合归属）、
-structure（“会议确定”起笔+分条+不得逐句全录）。
+structure（按体例分支判结构，见下第 6 条）。
 …
 - 全录/碎条化（条目数远超材料要点、逐句转写）→ structure ≤3，严重者 ≤2 并记 transcription。
+- 【structure 按体例分支（v3 唯一改动）】先判定输出属于哪种体例，再只用对应那一条判 structure；拿另一种体例的标准扣分即误判。
+  · 确定体（岱岳式议题纪要）：「会议确定，原则同意…」起笔 + 责任单位牵引句 + 分条「一要/二要」换行 + 不逐句全录 = 达标。确定体 × 领学议题（材料为传达/学习上级会议精神）的规范起笔是「会议要求，深入学习领会…」，与「会议确定」同为合规起笔，不得因缺「会议确定」扣 structure。
+  · 叙事体：会议叙事句起笔（「会议听取了{单位}关于{事项}的汇报。」「会议传达了{事项}。」）+「经研究决定：一是…；二是…」行内枚举、不分行、不用「一要」= 达标；不得用「会议确定」起笔要求扣分。
+  · 解读体：材料自述式陈述句起笔（如「今年以来，我区…」，不写会议结论句）+ 段落式陈述、不编号、不写责任单位牵引句 = 达标；解读体写成会议纪要（出现「会议确定/会议要求/会议听取/会议指出」结论句、分条「一要」、牵引句）→ structure ≤2；解读体没写「会议确定」不扣分。
+  · 议程体：「（一）听取了{单位}关于{事项}的汇报」起笔 + 第二段「会议强调，…」行内分点、共 2 段 = 达标。
+  · 各体例通用：条目数远超材料要点、逐句转写（全录/碎条化）→ structure ≤3，严重者 ≤2 并记 transcription；体例不改变这一条。
```

文档层同步改了 3 处（不影响提示词，`RUBRIC:*` 之外的散文）：标题 v2→v3、版本行、§3 `structure` 轴的括号说明，并新增 **§0 v3 改动单** 记录理由与「不改清单」。设计文档 §3 也补了同一条分支块（与提示词块措辞一致，避免文档/代码漂移）。

### 1.3 为什么把「确定体 × 领学」写成子句（一处需要 lead 裁定的判断）

v2 在这个情形上**自相矛盾**：同为「确定体×kind=领学、以『会议要求，深入学习领会』起笔」，
`s3-real-0016` 判合格（structure=4），`s3-real-0004`/`0013`/`0020` 却因「未先写会议确定」被扣到 `structure=3`（→ 边界）。

但要注意：评测 query 对所有 20 条都写「先写『会议确定』的结论」，而 runner 的 `fill_opening` 对 (确定体×领学) 强制输出「会议要求，深入学习领会」。所以**根因在 runner，不在 rubric**。v3 把领学起笔写成合规，等于**用 rubric 给 runner 的 kind 逻辑兜底**。

- 若 lead 认为「query 说了会议确定就必须写」→ 删掉该子句（其余分支不动），并把修复放到 runner 的 kind 判定上。
- 若 lead 认可「领学议题本就该用会议要求起笔」→ 保留，并在 runner 侧把 20 条的 kind 重新审一遍（现在 `0016` 与 `0004/0013/0020` 口径不一致本身就是问题）。

## 2. 没有改的东西

判定阶梯（§1）、编造阈值（§2）、S1/S2/S4/S5 分支、10 条校准判例（C1–C10）、CALIB-1/2、E0 证据规则（§5）、投票（§6）、输出契约（§7）、冒烟口径（§8）、`confidence`/`evidence` 口径 —— **全部逐字保留**（机器比对 8 块 same=True）。

`arm_e3_1.py` 一行未改：v3 通过 `E.load_rubric(path)` 的现成参数传入，`judge_e198.py` 只做「换 rubric 路径 + 换输出目录」，`arm_e3_1.py`、`judge_rubric_v2.md` 的 mtime 与内容均未变（见复核命令）。

## 3. 复核命令

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval
# 1) 只 S3 变、其余块逐字一致
python -c "import sys; sys.path.insert(0,'.'); import arm_e3_1 as E; b,_=E.load_rubric('_e198plus/a1_ab/judge_rubric_v3_draft.md'); b2,_=E.load_rubric('judge_rubric_v2.md'); [print(k, 'same=', b[k]==b2[k]) for k in b]"
# 2) 完整 diff
python -c "import difflib,pathlib; print(''.join(difflib.unified_diff(pathlib.Path('judge_rubric_v2.md').read_text(encoding='utf-8').splitlines(True), pathlib.Path('_e198plus/a1_ab/judge_rubric_v3_draft.md').read_text(encoding='utf-8').splitlines(True),'v2','v3',n=2)))"
# 3) v2 与 arm_e3_1.py 未被改动
(Get-FileHash judge_rubric_v2.md -Algorithm MD5).Hash
(Get-FileHash arm_e3_1.py -Algorithm MD5).Hash
```
