# rev-B 修复清单（A3 议程体 / 回归 2 条）——改动、依据、前后对照

> 触发：rev-A live 首跑（19:18–19:28，**污染窗口内，已作废作对照**）暴露 3 类问题。
> 约束：本轮**只改离线代码**，未调用 6017；带宽依据仍是 E190 金标实测（议程体 120–210）。
> 文件：`run_agent_eval_v5.py`（runner）、`assert_v5.py`（断言口径）。
> 复现：`python _e197_v5/_revb_preview.py` → `_e197_v5/_revb_preview/`（用 live 已提交的
> 结构化对象 + rev-B 装配重放；lint 对模型的影响无法离线复现，故 cp-0002 的字数不会自动变）。

---

## 1. A3 议程体超带（rev-A：3/4 = 75%，n=4 需 4/4）

### 1.1 根因（两条，都不是带宽问题）

| # | 根因 | 证据 |
|---|---|---|
| 1 | **lint 下限太松**：旧阈值 `lo*0.75 = 90`，议程体拼装 116/108 字都判「通过」，模型拿不到「过短」反馈 | rev-A 提交上跑旧 lint：cp-0002(116)、cp-0003(108) 均无篇幅问题；改成精确带后 → cp-0002 报「篇幅过短 116 字」 |
| 2 | **prompt 把模型往短推**：议程体 brief 原文写「actions 1–2 条、每条 ≤50 字……**宁短勿长**」 | 4 条议程体 action 数都是 2，拼装长度 116–133，全部压在下限附近 |

> 带宽本身**未动**：`STYLE_PROFILE["议程体"]["band"] = (120, 210)`，与 E190 §4.4 一致，
> 且 `band_gold = (120, 203)` 由金标实测复算（`assert_v5.py --offline` 的 A3-机制断言会校验）。

### 1.2 改点

```diff
# run_agent_eval_v5.py :: lint_structured
-    lo, hi = profile["band"]
-    if n < int(lo * 0.75):          # 议程体 90、解读体 97、确定体 225…
-        issues.append(f"篇幅过短（按{style}拼装后 {n} 字），本类体例应 {lo}–{hi} 字")
-    if n > int(hi * 1.2):
-        issues.append(f"篇幅过长（按{style}拼装后 {n} 字），本类体例应 {lo}–{hi} 字")
+    lo, hi = profile["band"]
+    # 短带（议程/解读，lo≤220）用精确阈值：116 vs 120 这种擦边必须报出来；
+    # 长带（确定/叙事/领学）留 10%/5% 余量：金标叙事体本身 181–1177，30 字偏差属正常波动
+    if lo <= 220:
+        lo_lint, hi_lint = lo, hi
+    else:
+        lo_lint, hi_lint = int(lo * 0.9), int(hi * 1.05)
+    if n < lo_lint:
+        issues.append(f"篇幅过短（按{style}拼装后 {n} 字），本类体例应 {lo}–{hi} 字")
+    if n > hi_lint:
+        issues.append(f"篇幅过长（按{style}拼装后 {n} 字），本类体例应 {lo}–{hi} 字")
```

```diff
# run_agent_eval_v5.py :: STYLE_BRIEF[议程体]
- - actions：1–2 条、每条 ≤50 字，段数固定 2 段；宁短勿长。
- - 篇幅：120–210 字（本类体例最短，超过 210 字会被 check_draft 判不合格）。
+ - actions：1–2 条、每条 40–60 字，段数固定 2 段。
+ - 篇幅：**目标 150–200 字，硬范围 120–210 字**。下限 120 是硬指标：低于 120 字会被
+   check_draft 判「篇幅过短」，请补足「会议强调」句的要求内容（不要靠编造单位或数字凑字数）。
```

### 1.3 前后对照

| 项 | rev-A（旧） | rev-B（新） |
|---|---|---|
| lint(cp-0002, 116 字) | 通过（仅报时限问题） | **篇幅过短（116 字），应 120–210 字** |
| lint(cp-0003, 127 字) | 通过 | 通过（在带内） |
| 精确带阈值 | 议程/解读 90 起判 | 120 起判 |
| 长带阈值 | 确定 225 / 叙事 225 / 领学 187 起判 | 确定 270 / 叙事 270 / 领学 225 起判 |
| 在 live 提交上的误报量 | — | 8/71（过短 4、过长 4；旧阈值 0/71，等于完全不报） |
| 议程体带宽 | 120–210（E190 实测） | **未改**，120–210 |

> 为什么不用「把带宽改宽」过关：带宽来自 E190 金标实测（min 120 / max 203），改宽等于
> 自造口径。cp-0002 的 116 字距下限只差 4 字，属模型「少写一句要求」，应由 lint 反馈修正，
> 不能由带宽迁就。
>
> 为什么长带留余量：若所有体例都用精确带，rev-B 在 live 提交上会报 16/71（叙事体 10 条
> 过短，多在 273–298 字，而金标叙事体本身 181–1177），会把「正常波动」当缺陷，逼模型注水。

---

## 2. 回归 `s3-dc-0032`（ghost=1）—— **真回归**，已改 runner

### 2.1 定性

v5 把模型写的叙事首句原样保留（`opening_rule=model`），而该首句里有材料中不存在的单位
「市委办公室」：
`会议听取了市委办公室关于中央经济工作会议精神…的汇报。`
v4 因为强制把首句替换成「会议确定，原则同意…」而从未暴露此问题；这是**体例改造引入的真回归**
（`r5_ghost_orgs` 同时是严格与宽松口径的硬信号）。

### 2.2 改点（两步）

```diff
# run_agent_eval_v5.py :: 新增
+ def _decision_ghosts(d: str, wl_orgs: list) -> list:
+     """模型首句里出现的非白名单单位（泛称除外）"""
+     wl = set(wl_orgs or [])
+     return [u for u in extract_orgs(d or "") if not GENERIC.search(u) and not org_hit(u, wl)]
+
+ _NARR_SUBJ_RE = re.compile(r"^(会议(?:听取|分别听取|首先听取|书面听取)了)(.+?)关于(.*)$")
+
+ def _drop_ghost_subject(sentence: str, wl_orgs: list):
+     """叙事体只删编造单位、保留议题名（整体回退模板会把字数压到带外）"""
+     m = _NARR_SUBJ_RE.match(sentence or "")
+     if not m or not _decision_ghosts(m.group(2), wl_orgs):
+         return None
+     return m.group(1) + "关于" + m.group(3)
```

```diff
# run_agent_eval_v5.py :: fill_opening
+     # 议程体例外：议程条目结构就是「（X）听取了{单位}…」，报送单位常来自页面上下文
+     # 而非材料正文；此处拦截会误伤金标形态（曾把 cp-0003 从 127 字压到 92 字掉出带）
+     keep_ok = bool(d) and (style == STYLE_AGENDA or not _decision_ghosts(d, wl_orgs))
...
      if style == STYLE_NARRATIVE:
          if keep_ok and STYLE_OPENING_RE[STYLE_NARRATIVE].match(d):
              return _first_sentence(d), "model", False
+         if d and STYLE_OPENING_RE[STYLE_NARRATIVE].match(d):
+             cleaned = _drop_ghost_subject(_first_sentence(d), wl_orgs)
+             if cleaned:
+                 return cleaned, "ghost_unit_dropped", True
```

### 2.3 前后对照（rev-A 提交重放）

| 项 | rev-A | rev-B |
|---|---|---|
| 首句 | 会议听取了**市委办公室**关于…的汇报。 | 会议听取了关于…的汇报。（只删单位） |
| ghost orgs | 1（市委办公室） | **0** |
| 字数 / 带 | 331 / 300–700 ✓ | 326 / 300–700 ✓ |
| 回归断言 | **FAIL** | **PASS** |

> 说明：`ghost_unit_dropped` 只删「非白名单单位」这一段，保留模型原句的议题名，
> 因此字数不会像「整体回退模板」那样掉到 300 以下（整句回退模板时是 275 字，带外）。

---

## 3. 回归 `s3-dc-0024`（owners_final=15）—— **口径失真**，改断言口径（不放宽阈值）

### 3.1 定性依据

- v5 叙事体按金标体例把单位写进行内枚举，模型提交的 `owners` 槽位只有 **1** 家
  （`["区政府办公室"]`），但成稿里有一句「一是由区政府办公室牵头，组织区建设局、…共 16 家
  单位…」，回归断言 `owners_final` 从「牵头/配合行」解析，于是数出 **15**。
- **金标本身也会这样**（同口径实测）：
  | id | 金标 owners_final | 抽取到的单位 |
  |---|---|---|
  | s3-dc-0002 | 5 | 区农业农村局、区城管局、区市场监管局、区教体局、区民政局 |
  | s3-dc-0029 | 6 | 区司法局、区城管局、区政府办公室、区检察院、区法院、市场监管局 |
  | s3-dc-0031 | 4 | 区安委会办公室、区消安委办、市居民委员会、市社区居民委员会 |
  说明文本代理已不等价于「owners 槽位」，继续用它衡量 v5 叙事体是**量错了对象**。

### 3.2 改点（`assert_v5.py`，阈值 ≤3 不变）

```diff
+ INLINE_STYLES = (STYLE_NARRATIVE, STYLE_AGENDA, STYLE_INTERP)
+
+ def owners_metric(root, pid, out, meta) -> dict:
+     """行内体例取 owners 槽位；确定体/领学体沿用文本解析（与 v4 同口径）"""
+     legacy = S.owners_final(out)
+     if (meta or {}).get("style") in INLINE_STYLES:
+         sp = root / pid / "structured.json"
+         if sp.exists():
+             obj = json.loads(sp.read_text("utf-8"))
+             return {"owners": len(obj.get("owners") or []),
+                     "source": "owners 槽位（行内体例）",
+                     "orgs": obj.get("owners") or [], "legacy": legacy["owners"]}
+     legacy["legacy"] = legacy["owners"]
+     return legacy
...
-        ow = S.owners_final(out)
+        ow = owners_metric(root, pid, out, meta)
```

### 3.3 前后对照

| 项 | 文本口径（v4 遗留） | 槽位口径（rev-B） |
|---|---|---|
| dc-0024 owners | 15 | **1**（`["区政府办公室"]`） |
| 断言阈值 | ≤3 | **≤3（未改）** |
| 结果 | FAIL | PASS |
| 该断言在 v5 全量上的适用性 | 行内 3 体例必然失真 | 仅对确定体/领学体沿用文本口径（与 v4 完全一致） |

> 未删断言、未放宽阈值；`assert_v5.py` 的回归表里同时打印两个口径
> （`owners=1[owners 槽位（行内体例）; 文本口径=15]`），可一眼看出差异。

---

## 4. 附带修掉的 3 个装配缺陷（同批回归/质检暴露）

| # | 缺陷 | 证据 | 修法 |
|---|---|---|---|
| 1 | 叙事体「由X牵头」重复 | dc-0024 曾出现「一是由区政府办公室牵头，**由区政府办公室牵头**，组织…」 | 模型 action 里已有「牵头/负责/主责/配合/统筹」时不再补牵引语 |
| 2 | 网页题名噪声进 opening | dc-0032「中央经济工作会议精神**中央经济工作会议**12月11日…」；cp-0003 书名号后接「起草情况的汇报」截断 | `_topic()` 增加：冒号/破折号截断、书名号内「关于」后取义、重复前缀去重、版记前缀剥离、`汇报+日期` 尾缀截断 |
| 3 | 段落拼接出现「：。」 | 解读体「政策内容主要涉及以下几个方面：。」 | `_sentence_end()`：已以 `。！？：；` 结尾不再补句号 |

---

## 5. 改动后的离线证据（全部在本机可复跑，未用 GPU）

```powershell
python assert_v5.py --offline          # A1 20/20、A2 51/51、A3 机制 PASS、probe OK、mtimes OK
python run_agent_eval_v5.py --selfcheck # 体例判定 71/71、确定体拼装 vs v4 20/20、三体例冒烟
python _e197_v5/_test_runner_loop.py    # 假引擎回路 5 条 + 反向 2 条
python _e197_v5/_check_content_layer.py # 内容层 17 函数 + 8 常量 AST 相同
python _e197_v5/_revb_preview.py        # rev-B 重放（本文件所有「rev-B」数字都出自这里）
```

rev-B 重放（live 提交 + 新装配）：
- 回归 **27/27**（rev-A 26/27）
- 判分 严格 **48/71=67.6%**、宽松 **66/71=93.0%**（rev-A 45/71、62/71；v4 基线 47/71、68/71）
- 岱岳 20 条装配仍逐字节 20/20（确定体分支未动）

> **rev-A 的 live 产物与判分已作废**（污染窗口），保留在 `_e197_v5/runs`、`_e197_v5/score/`
> 作对照；代码已是 rev-B，**待 GPU 空出后按新代码重跑 71 条**才会产出正式 live 数字。
