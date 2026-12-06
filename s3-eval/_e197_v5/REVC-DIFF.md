# rev-C 候选改动（A+B）：diff、依据、离线验证

> 状态：**已改码、离线断言 PASS、未调用 6017**（等 GPU 空出后跑 71 条 rev-C）。
> 约束：带宽与字数阈值**一律未动**（议程体仍 120–210、解读体 130–400）。
> 文件：`run_agent_eval_v5.py`（runner）。

---

## A. 解读体 opening 拒绝抄页面导语

### 依据
rev-B live 中历下 **4/15** 条首句直接是页面导语（`lx-0002/0005/0010/0015`），
形如「2024年8月21日，杨福涛同志主持召开区政府常务会议研究关于…解读如下：」。
根因：`fill_opening` 只在**回退材料首句**时跳过导语；模型自己把导语写成 `decision` 时，
只要不命中「会议确定/会议要求…」黑名单就被原样保留（`opening_rule=model`）。

### diff

```diff
+# 解读体页面导语（不是议题正文）：日期 + 主持召开 + （可选）解读如下
+_LEDE_OPEN = re.compile(r"^\s*(?:\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日\D{0,6})"
+                        r"(?:\S{0,12}主持召开|解读如下)")
+
...
     # 解读体
-    if keep_ok and not _MEETING_VOICE.match(d):
+    if keep_ok and not _MEETING_VOICE.match(d) and not _LEDE_OPEN.match(d):
         return _first_sentence(d), "model", False
```

```diff
+_HEADING_PREFIX = re.compile(r"^（[一二三四五六七八九十]{1,3}）[^。]{2,24}。\s*")
+
 def _interp_first_sentence(material: str) -> str:
-    """解读体 opening：跳过页面导语（主持召开…/解读如下），取首个实质段落首句。"""
+    """解读体 opening：跳过页面导语与「（一）小标题。」，取首个实质段落的首个陈述句。"""
     for para in (material or "").split("\n"):
         p = para.strip()
         if not p or LEDE_HOLD.search(p) or "解读如下" in p:
             continue
+        p = _HEADING_PREFIX.sub("", p).strip()
+        if len(p) < 10:
+            continue
         m = re.search(r"[。；]", p)
         return (p[:m.start() + 1] if m else p)[:80]
     return ""
```

### 前后对照（用 rev-B 已提交对象重放）

| id | rev-B 首句（抄导语） | rev-C 首句 |
|---|---|---|
| s3-lx-0002 | 2024年8月21日，杨福涛同志主持召开区政府常务会议研究关于《…碳达峰工作方案…》编制情况，为方便大… | 力争 2030年前实现碳达峰，2060年前实现碳中和，是以习近平同志为核心的党中央… |
| s3-lx-0005 | 2025年7月17日，赵治文同志主持召开区政府常务会议研究关于全区消防安全工作情况，为方便大家… | 根据历下区实际情况和火灾特点，梳理我区有高层住宅小区，经过上半年排查… |
| s3-lx-0010 | 2026年2月5日，赵治文同志主持召开区政府常务会议研究关于《…法治政府建设报告》起草情况，为方便… | 报告首先梳理党政主要负责人履行法治建设第一责任人职责落实情况… |
| s3-lx-0015 | 2023年12月11日下午，杨福涛同志主持召开了区政府常务会议研究了关于全区安全生产工作情况的问题… | 当前，国内多地发生严重生产安全事故，涉及领域广泛，造成多人伤亡和较大社会影响。 |

（lx-0001 等「model」首句本来就不是导语，行为不变：`opening_rule=model`。）

---

## B. 议程体「actions 1–2 条」条目数 lint

### 依据
rev-B live 的 `s3-cp-0004` 拼装 **254 字 > 上限 203/210**，但 `check_draft` 只报了「篇幅过长」；
模型仍按 **5 条 actions** 提交（`meta.checks=3`）。金标议程体是 **2 段、1–2 条行内分点**
（E190 §4.2），条目数是篇幅的主要来源 —— 给一条**可执行**的条目数提示，比只说「254 字」有效。

### diff

```diff
     if n > hi_lint:
         issues.append(f"篇幅过长（按{style}拼装后 {n} 字），本类体例应 {lo}–{hi} 字")
+    # 议程体：金标是 2 段、1–2 条行内分点（E190 §4.2），条目数是篇幅的主要来源。
+    # 只加「条目数」提示，带宽与字数阈值一律不动（rev-B live cp-0004 = 5 条 actions / 254 字）。
+    if style == STYLE_AGENDA and len(obj["actions"]) > 2:
+        issues.append(f"本类体例 actions 应 1–2 条（当前 {len(obj['actions'])} 条），"
+                      f"请合并或删减到 2 条以内；篇幅仍按 {lo}–{hi} 字判（当前 {n} 字）")
```

### 前后对照

| 场景 | rev-B lint | rev-C lint |
|---|---|---|
| cp-0004 原提交（5 条 / 254 字） | 篇幅过长（254 字），应 120–210 字 | 篇幅过长（254 字）**+ actions 应 1–2 条（当前 5 条）… 篇幅仍按 120–210 字判** |
| cp-0004 裁到 2 条（约 150 字） | — | **通过** |
| 带宽 | 120–210 | **120–210（未改）** |
| 字数阈值（短带精确、长带 0.9/1.05） | 已生效 | **未改** |

---

## 离线验证（改码后立即执行，未用 GPU）

```
python assert_v5.py --offline      -> exit 0：A1 20/20、A1判分 PASS、A2 51/51、A3(机制) PASS、probe OK、mtimes OK
python run_agent_eval_v5.py --selfcheck -> PASS（体例判定 71/71、确定体拼装 vs v4 20/20、三体例冒烟）
python _e197_v5/_test_runner_loop.py    -> PASS（5 条回路 + 2 条反向用例）
python _e197_v5/_check_content_layer.py -> PASS（17 函数 + 8 常量 AST 相同）
```

**rev-C 的验收以 live 为准**；上面只是「改码没改坏」的证据，不是 rev-C 结论。
