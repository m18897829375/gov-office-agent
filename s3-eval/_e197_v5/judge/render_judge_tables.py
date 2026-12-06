# -*- coding: utf-8 -*-
"""渲染 judge 双口径对照表（rubric v2 原口径 vs --style-hint 口径）。

输入：_e197_v5/judge/judge_all.jsonl / judge_all_stylehint.jsonl /
      judge_sample.jsonl / judge_sample_stylehint.jsonl
输出：judge_table_all.md（分布 + 按 origin/体例 + 与 E0 一致率）
      judge_table_sample.md（14 条逐条人工核对表，两口径并列）
"""
import json
from collections import Counter, OrderedDict
from pathlib import Path

J = Path(__file__).resolve().parent
OUT = J


def load(name):
    p = J / f"judge_{name}.jsonl"
    if not p.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip())}


def agree(r):
    """judge overall 与 E0 严格判定的一致口径：合格↔pass、不合格↔fail、边界记一致。"""
    j, e = r.get("overall"), r.get("e0_verdict")
    if j == "边界":
        return True
    return (j == "合格" and e == "pass") or (j == "不合格" and e == "fail")


def dist_block(rows, title):
    c = Counter(r.get("overall") for r in rows)
    n = len(rows)
    ok = c.get("合格", 0)
    lines = [f"**{title}**：n={n}，合格 {ok}（{ok / n * 100:.1f}%）、"
             f"边界 {c.get('边界', 0)}、不合格 {c.get('不合格', 0)}、"
             f"解析失败 {sum(1 for r in rows if not r.get('overall'))}；"
             f"与 E0 一致 {sum(1 for r in rows if agree(r))}/{n}"]
    return lines


def breakdown(rows, key):
    groups = OrderedDict()
    for r in rows:
        groups.setdefault(r.get(key), []).append(r)
    lines = [f"| {key} | n | 合格 | 边界 | 不合格 | 合格率 |", "|---|---|---|---|---|---|"]
    for k, sub in groups.items():
        c = Counter(x.get("overall") for x in sub)
        ok = c.get("合格", 0)
        lines.append(f"| {k} | {len(sub)} | {ok} | {c.get('边界', 0)} | {c.get('不合格', 0)} "
                     f"| {ok / len(sub) * 100:.1f}% |")
    return lines


def render_all():
    a = load("all")
    b = load("all_stylehint")
    if not a:
        return
    lines = ["# judge 校准：rubric v2 原口径 vs --style-hint 口径（全量 71 条）", "",
             f"- 对象：`_e197_v5/live-revB`（rev-B 正式 live 产物）",
             f"- judge：`deepseek-chat`，temperature=0，rubric `judge_rubric_v2.md`（脚本强制阶梯推导 overall）",
             f"- 未采纳 `--style-hint` 时 rubric 的 S3 `structure` 轴按岱岳体例（「会议确定」起笔+分条）判，",
             f"  对叙事/解读/议程体系统性偏严；`--style-hint` 只是在 user prompt 里补一句体例说明，**不改 rubric 文件**。", ""]
    lines += dist_block(list(a.values()), "rubric v2 原口径")
    lines += [""]
    if b:
        lines += dist_block(list(b.values()), "--style-hint 口径")
    lines += [""]
    # 两口径逐条对照
    if b:
        both = [pid for pid in a if pid in b]
        flips = [(pid, a[pid].get("overall"), b[pid].get("overall")) for pid in both
                 if a[pid].get("overall") != b[pid].get("overall")]
        lines += [f"**两口径逐条不同 {len(flips)}/{len(both)} 条**：", "",
                  "| id | origin | 体例 | v2 原口径 | style-hint 口径 | 方向 |",
                  "|---|---|---|---|---|---|"]
        for pid, oa, ob in flips:
            d = ("变好" if (oa == "不合格" and ob in ("边界", "合格")) or (oa == "边界" and ob == "合格")
                 else "变差" if (oa == "合格" and ob in ("边界", "不合格")) or (oa == "边界" and ob == "不合格")
                 else "同向")
            lines.append(f"| {pid} | {a[pid].get('origin')} | {a[pid].get('style')} | {oa} | {ob} | {d} |")
        lines += [""]
        lines += ["## 按体例（style-hint）", ""] + breakdown(list(b.values()), "style") + [""]
    lines += ["## 按 origin（v2 原口径）", ""] + breakdown(list(a.values()), "origin") + [""]
    lines += ["## 按体例（v2 原口径）", ""] + breakdown(list(a.values()), "style") + [""]
    (OUT / "judge_table_all.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"-> {OUT / 'judge_table_all.md'}")


def render_daiyue_slice():
    """岱岳 20 条单独切片（任务书 73.3% 门槛的历史口径 = judge 合格率）。"""
    a = load("all")
    b = load("all_daiyue_stylehint") or load("all_stylehint")
    if not a:
        return
    dy_a = [r for r in a.values() if r.get("origin") == "daiyue"]
    dy_b = [r for r in b.values() if r.get("origin") == "daiyue"]
    lines = ["# 岱岳 20 条 judge 切片（A1 判分的历史口径 = judge 合格率）", "",
             "任务书 A1 的 73.3% 门槛历史上是 **judge 合格率**（judge-sample-v3 的 11/15），", ""
             "不是 E0 严格/宽松口径；两者不可混用。本切片单列。", "",
             "| 口径 | n | 合格 | 边界 | 不合格 | 合格率 | 对 73.3% 门槛 |",
             "|---|---|---|---|---|---|---|"]
    for name, rows in (("rubric v2 原样", dy_a), ("--style-hint", dy_b)):
        c = Counter(r.get("overall") for r in rows)
        n = len(rows)
        ok = c.get("合格", 0)
        rate = ok / n * 100 if n else 0
        lines.append(f"| {name} | {n} | {ok} | {c.get('边界', 0)} | {c.get('不合格', 0)} "
                     f"| {rate:.1f}% | {'达标' if rate >= 73.3 else '未达标'} |")
    lines += ["", "逐条（岱岳 20）：", "",
              "| id | E0 严格 | E0 宽松 | judge v2 | judge hint | v2 轴分 | hint 轴分 | 字数 |",
              "|---|---|---|---|---|---|---|---|"]
    for ra in sorted(dy_a, key=lambda r: r["id"]):
        pid = ra["id"]
        rb = next((r for r in dy_b if r["id"] == pid), {})
        lines.append(f"| {pid} | {ra.get('e0_verdict')} | {ra.get('e0_signals')} "
                     f"| {ra.get('overall')} | {rb.get('overall')} "
                     f"| {json.dumps(ra.get('scores'), ensure_ascii=False)} "
                     f"| {json.dumps(rb.get('scores'), ensure_ascii=False)} | {ra.get('out_chars')} |")
    (OUT / "judge_table_daiyue.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"-> {OUT / 'judge_table_daiyue.md'}")


def render_sample():
    a = load("sample")
    b = load("sample_stylehint")
    if not a:
        return
    lines = ["# judge 20% 抽检对照表（14 条，人工核对用）", "",
             "口径：E0 = 评分器 v5 严格判定（pass/fail）；judge v2 = rubric v2 原样；"
             "judge hint = --style-hint 敏感性分析（**不进主口径**）。",
             "一致 = judge 合格↔E0 pass、judge 不合格↔E0 fail；judge 边界单列（严格一致不计、宽松一致计）。", "",
             "| # | id | 场景（体例） | E0 判定 | judge v2 | judge hint | judge 理由摘要 | 严格一致 | 宽松一致 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for i, pid in enumerate(sorted(a), 1):
        ra = a[pid]
        rb = b.get(pid, {})
        ev = ra.get("evidence")
        ev = str(ev[0] if isinstance(ev, list) and ev else (ev or "")).replace("|", "｜")[:70]
        strict = ra.get("overall") != "边界" and agree(ra)
        loose = agree(ra)
        lines.append(
            f"| {i} | {pid} | {ra.get('scenario') or 'minutes'} / {ra.get('style')} "
            f"| {ra.get('e0_verdict')} | {ra.get('overall')} | {rb.get('overall')} "
            f"| {ev} | {'是' if strict else ('边界' if ra.get('overall') == '边界' else '否')} "
            f"| {'是' if loose else '否'} |")
    ok_a = sum(1 for r in a.values() if agree(r))
    ok_b = sum(1 for r in b.values() if agree(r))
    strict_a = sum(1 for r in a.values() if r.get("overall") != "边界" and agree(r))
    strict_b = sum(1 for r in b.values() if r.get("overall") != "边界" and agree(r))
    lines += ["", f"- 严格一致（边界算不一致）：v2 {strict_a}/{len(a)} = {strict_a/len(a)*100:.1f}%；"
                  f"hint {strict_b}/{len(b) if b else 0}",
              f"- 宽松一致（边界算一致）：v2 {ok_a}/{len(a)} = {ok_a/len(a)*100:.1f}%；"
              f"hint {ok_b}/{len(b) if b else 0}", ""]
    (OUT / "judge_table_sample.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"-> {OUT / 'judge_table_sample.md'}")


if __name__ == "__main__":
    render_all()
    render_daiyue_slice()
    render_sample()
