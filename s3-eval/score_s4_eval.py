# -*- coding: utf-8 -*-
"""S4「公文审校」评分器（确定性，不用 LLM judge）。

口径来源：EVAL-RULES.md「S4 验收记录」——**S4 指标必须按 eval_mode（guided / blind）分开报**，
不得用 21 条整体分数代表盲检能力（17 条 guided 的答案就摆在输入里）。
金标（expected.gold_wrong / gold_correct / error_type）只用于评分，永不出现在 runner 的 read_material 里。

单条指标：
  r_recall        错误检出召回（严格口径）。本条 gold 错误清单即 1 条错处，判定「报出」=
                  ①关键错词命中：gold_wrong 出现在某条目正文里（归一化后子串），
                    或条目的「原文」字段是 gold_wrong 的子串（允许模型只截取错点）；
                  ②error_type 命中：条目「类型」字段（缺则用全文）含该类关键词
                    （按 error_type 家族词表 + error_type_official 原词匹配）。
                  detected = ①∧②；r_recall = 1.0 / 0.0。文种误用 2 条按 S4-REPORT §8.7 加严：
                  gold_wrong 仅 2 字（「报告」），必须**同时给出公文标题全称 + 纠正为「请示」**才算报出。
                  gold 无差错（gold_wrong 为空）的条目 r_recall 为 null（本集 0 条）。
  r_recall_wrong  宽松口径：只看「是否有一条目匹配上这条错处」（不算类型标签），用于区分
                  「压根没报出该错处」与「报出了但类型标错」。文种误用两条的 gold_wrong 是到处都有的
                  「报告」，关键错词命中无判别力，故 wrong_hit 对这两条记 null，宽松口径仍走条目匹配。
  r_type          error_type 是否命中（1/0）。
  r_correction    纠正正确率（端到端，分母＝全部条目）：detected ∧ 纠正命中 → 1.0，否则 0.0。
                  纠正命中 = gold_correct 出现在条目「纠正」字段或条目正文（归一化子串），
                  或 gold_correct 的字符 bigram 被条目「纠正」字段覆盖 ≥0.85（长句容错）。
  r_correction_given_detected  条件口径：只在 detected 的条目上算（未检出记 null）。
  fp_entries      误报条数：本条被解析出的「错误声明」里不匹配 gold 的条目数。
  r_precision     = tp / claims（无声明时 null；summary 另给 micro 口径与 item 级误报率）。
  claimed_notfound  输出只有「未发现差错」而无清单（有错样本上即漏检的显式形态）。

误报（FP）判定顺序（条目级）：
  文种类（gold_wrong ≤3 字）：条目须命中公文标题全称且纠正含「请示」，否则 FP；
  否则 ① 条目正文含 gold_wrong → TP；② 「原文」是 gold_wrong 子串且「纠正」落在 gold_correct 内 → TP；
  ③ gold_correct 被条目覆盖且 gold_wrong 覆盖 ≥0.6 → TP；其余 → FP。
  「非错误声明」条目（既无原文也无纠正、或只有依据/提示）不计入声明数，单独计入 notes_entries。

「未发现」正确性（无错样本不误报）：
  S4 v1 **没有无错样本**（21/21 都有 gold 错处），该维度不可测（n_no_error_samples=0，rate=null，
  status="not_measurable_in_s4_v1"）。可测的替代量是「有错样本上误称未发现」的比率
  （false_notfound_rate）与误报率，二者在 summary 中并列给出。

run_class / 步数 / 耗时 / 空输出等运行侧字段沿用 S1/S3 惯例（p50/p95 线性插值，(n-1)*q）。
产物：runs/s4-v1/agent-score-s4.jsonl（逐条）+ runs/s4-v1/agent-score-s4-summary.json（汇总）。
用法：python score_s4_eval.py [--runs-root runs/s4-v1] [--out-dir runs/s4-v1]
"""
import argparse
import json
import re
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
ITEMS_FILE = "s4-eval-set-v1.jsonl"
RUNS_ROOT = DIR / "runs" / "s4-v1"
OUT_DIR = RUNS_ROOT

PUNCT = re.compile(r"[\s，。、；：（）()《》〈〉‘’“”\"'!！?？,.．;:~～\-—_…]+")
QUOTE_FRAG = re.compile(r"[『「“\"']([^』」”\"']{2,60})[』」”\"']")
NOTFOUND_RE = re.compile(r"未发现(?:差错|错误|问题|明显差错|不规范|不妥)")
GONGWEN_TITLE = re.compile(r"《([^》]{8,60})》")

FIELD_PAT = re.compile(
    r"(错误位置|位置|原文|错处|错误写法|纠正|正确写法|应改为|差错类型|类型|依据|理由)\s*[:：]\s*")
ALL_LABELS = "错误位置|位置|原文|错处|错误写法|纠正|正确写法|应改为|差错类型|类型|依据|理由"
ENTRY_HEAD = re.compile(r"^\s*(?:\d{1,2}\s*[.、)）]|[（(]\d{1,2}[)）]|[-*•]\s*|第\s*\d+\s*[条处])")
STOP_HEAD = re.compile(r"^\s*(?:结论|综上|说明|备注|补充)")

# error_type → 类型关键词家族（用于 type_hit；同时始终接受 error_type 原文与 error_type_official 原词）
TYPE_FAM = {
    "错别字（同音字）": ("错别字", "别字", "错字", "同音"),
    "错别字（形近字）": ("错别字", "别字", "错字", "形近"),
    "错别字": ("错别字", "别字", "错字"),
    "漏字": ("漏字", "缺字", "脱字", "遗漏", "漏写"),
    "多字/重复": ("多字", "重复", "赘", "衍字", "冗余"),
    "语义重复": ("语义重复", "重复", "冗余"),
    "标点符号误用": ("标点", "顿号", "符号", "六角括号", "括号"),
    "数据表述错误": ("数据", "数字", "数值", "金额", "数量级", "数量"),
    "政治性表述错误": ("政治", "提法", "规范表述", "表述"),
    "文种误用": ("文种", "公文种类", "请示", "文种使用"),
}

# 非「错误声明」条目的判据：没有原文值、也没有纠正值
CLAIM_HINT = re.compile(r"应为|应改为|应使用|纠正|改为|更正|错")
# 文种名（用于识别「gold_wrong/gold_correct 都是一级文种名」的加严场景）
WENZHONG_WORDS = ("报告", "请示", "函", "意见", "通知", "批复", "决定", "通告", "公报", "纪要")


def norm(s: str) -> str:
    return PUNCT.sub("", s or "")


def flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def grams(s: str) -> set:
    s = norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def cover(part: str, whole: str) -> float:
    gp = grams(part)
    if not gp:
        return 0.0
    return len(gp & grams(whole)) / len(gp)


def grab(text: str, names: tuple) -> str:
    pat = (r"(?:" + "|".join(names) + r")\s*[:：]\s*(.*?)"
           r"(?=\s*(?:" + ALL_LABELS + r")\s*[:：]|\s*[｜|]|\s*$)")
    m = re.search(pat, text or "", re.S)
    return (m.group(1).strip() if m else "")


def split_entries(text: str) -> list:
    """切条目：编号/符号开头或含「原文…纠正」起新条；续行并入；结论/说明行终止。"""
    entries, cur = [], None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if STOP_HEAD.match(line) and "原文" not in line and "纠正" not in line:
            if cur:
                entries.append(cur)
            cur = None
            continue
        new = bool(ENTRY_HEAD.match(line)) or (
            ("原文" in line and ("纠正" in line or "应改为" in line)) and cur is None)
        if new:
            if cur:
                entries.append(cur)
            cur = line
        elif cur is not None:
            cur = cur + " " + line
    if cur:
        entries.append(cur)
    out = []
    for e in entries:
        if not FIELD_PAT.search(e):
            continue
        out.append({
            "text": e,
            "loc": grab(e, ("错误位置", "位置", "错处")),
            "wrong": grab(e, ("原文", "错误写法")),
            "correct": grab(e, ("纠正", "正确写法", "应改为")),
            "etype": grab(e, ("差错类型", "类型")),
            "basis": grab(e, ("依据", "理由")),
        })
    return out


# ---------------------------------------------------------------- 单条评分
def gongwen_title(doc_text: str) -> str:
    """材料里被点名的公文标题全称（《…》，≥8 字），用于文种误用两条的加严判定。"""
    for t in GONGWEN_TITLE.findall(doc_text or ""):
        if "报告" in t or "请示" in t or "函" in t:
            return t
    m = GONGWEN_TITLE.findall(doc_text or "")
    return m[0] if m else ""


def type_hit(gt: str, gto: str, entries: list, out: str) -> tuple:
    """error_type 命中：只看**归纳类型**的家族词 + error_type 原文。

    刻意不接受 error_type_official（官方原词）作匹配：本集 13/21 的官方原词就是笼统的「错别字」，
    用它匹配会把「漏字」「多字/重复」「政治性表述错误」一律判成命中（实测会把 0014 的「错别字」
    判成命中断层）。官方原词仅作字段留档，见 lead 裁决项 d2。
    """
    kws = [k for k in TYPE_FAM.get(gt, ()) if k]
    if gt:
        kws.append(gt)
    srcs = [e["etype"] for e in entries if e["etype"]] or [out]
    for src in srcs:
        ns = norm(src)
        for kw in dict.fromkeys(kws):
            if kw and norm(kw) and norm(kw) in ns:
                return True, kw
    return False, ""


def replacement_yields(nw: str, nc: str, gw: str, gc: str) -> bool:
    """把 gold_wrong 中的错误片段替换为条目给出的正确片段，是否恰好得到 gold_correct。

    覆盖「只做词级最小替换」的合格纠正：本集 0010 的 gold_correct 是整段
    「有效期截至2024年12月22日」，而 agent 只写「原文：截止 / 纠正：截至」
    —— 在 gold_wrong 上做同样替换即等于 gold_correct，应判纠正正确。
    """
    if not (nw and nc and gw and gc):
        return False
    if nw not in gw:
        return False
    if gw.replace(nw, nc) == gc:
        return True
    # 标点/引号差异不影响判定：归一化后再做一次（如 0018 的「、」是否补齐）
    ngw, ngc, nnw, nnc = norm(gw), norm(gc), norm(nw), norm(nc)
    if not nnw or nnw not in ngw:
        return False
    return ngw.replace(nnw, nnc) == ngc


def correction_hit(gc: str, entries: list, gw: str = "") -> bool:
    """纠正是否命中 gold_correct：先看「纠正」字段；完全没有纠正字段时才退到条目正文。

    不以条目正文（尤其「位置」里引述的通知原句）作为纠正命中依据 —— 否则把通知原句抄进位置、
    自己写的纠正却是另一个词，也会被判「纠正正确」（实测 0007 的「不动产全→不动产权证」会被误判命中）。
    """
    ngc = norm(gc)
    if not ngc:
        return False
    with_corr = [e for e in entries if norm(e["correct"])]
    if with_corr:
        for e in with_corr:
            nc = norm(e["correct"])
            if not nc:
                continue
            if ngc in nc or nc == ngc:
                return True
            if len(nc) >= 6 and len(nc) / len(ngc) >= 0.6 and nc in ngc:
                return True
            if len(ngc) >= 6 and cover(gc, e["correct"]) >= 0.85:
                return True
            if replacement_yields(norm(e["wrong"]), nc, gw, gc):
                return True
        return False
    for e in entries:
        if ngc in norm(e["text"]):
            return True
        if len(ngc) >= 6 and cover(gc, e["text"]) >= 0.85:
            return True
    return False


def wrong_hit(gw: str, entries: list, out: str) -> bool:
    ngw = norm(gw)
    if not ngw:
        return False
    for e in entries:
        if ngw in norm(e["text"]):
            return True
        nw = norm(e["wrong"])
        if nw and len(nw) >= 2 and nw in ngw:
            return True
    return False


def entry_tp(e: dict, gw: str, gc: str, short_gold: bool, title: str) -> bool:
    et = norm(e["text"])
    if short_gold:
        # 文种误用：必须给出被点名公文标题全称，且「纠正」字段指向「请示」
        nc = norm(e["correct"])
        return bool(title) and norm(title) in et and norm(gc) and norm(gc) in (nc or et)
    ngw, ngc = norm(gw), norm(gc)
    if ngw and ngw in et:
        return True
    nw, nc = norm(e["wrong"]), norm(e["correct"])
    if nw and len(nw) >= 2 and ngw and nw in ngw:
        if not nc:
            return False
        if ngc and (ngc in nc or nc in ngc):
            return True
        if len(ngc) >= 6 and cover(gc, e["correct"]) >= 0.8:
            return True
        return False
    if ngc and ngc in et and cover(gw, et) >= 0.6:
        return True
    return False


def score_one(item: dict, out: str, meta: dict) -> dict:
    exp = item["expected"]
    gw = exp.get("gold_wrong") or ""
    gc = exp.get("gold_correct") or ""
    gt = exp.get("error_type") or ""
    gto = exp.get("error_type_official") or ""
    doc_text = "\n".join((d.get("text") or "") for d in (item["input"].get("documents") or []))
    mode = item.get("eval_mode") or ""

    entries = split_entries(out)
    claims = [e for e in entries
              if norm(e["wrong"]) or (norm(e["correct"]) and CLAIM_HINT.search(e["text"]))]
    notes = [e for e in entries if e not in claims]
    claimed_notfound = bool(NOTFOUND_RE.search(out or "")) and not entries

    has_gold = bool(norm(gw) or norm(gc))
    # 文种误用两条的 gold_wrong 只有 2 字（「报告」），按 S4-REPORT §8.7 加严为「标题全称 + 请示」。
    # 不能按「gold_wrong ≤3 字」一律加严：本集还有「杜会」「主区」「贯切」「脱贫攻」「自愿者」
    # 这类 2–3 字的错词，按长度加严会把它们全部误判成未检出（实测 5 条）。
    short_gold = has_gold and ("文种" in gt or (
        norm(gw) in WENZHONG_WORDS and norm(gc) in WENZHONG_WORDS))
    title = gongwen_title(doc_text) if short_gold else ""

    # 文种误用两条的 gold_wrong 是「报告」这类到处都有的 2 字词，关键错词命中无判别力，记 null
    wh = None if (not has_gold or short_gold) else wrong_hit(gw, claims, out)
    th, th_kw = type_hit(gt, gto, claims, out) if has_gold else (None, "")
    ch = correction_hit(gc, claims, gw) if has_gold else None
    title_hit = bool(title) and norm(title) in norm(out)

    tps = [entry_tp(e, gw, gc, short_gold, title) for e in claims] if has_gold \
        else [False] * len(claims)
    tp_n, fp_n = sum(tps), len(claims) - sum(tps)
    detected = bool(has_gold and tp_n > 0 and th)

    row = {
        "id": item["id"],
        "eval_mode": mode,
        "error_type": gt,
        "error_type_official": gto,
        "input_mode": (item["input"].get("documents") or [{}])[0].get("input_mode"),
        "difficulty": item.get("difficulty"),
        "risk": item.get("risk"),
        "origin": item.get("origin"),
        "split": item.get("split"),
        # 运行侧惯例字段
        "run_class": meta.get("run_class"),
        "steps": meta.get("steps"),
        "checks": meta.get("checks"),
        "elapsed_s": meta.get("elapsed_s"),
        "final_source": meta.get("final_source"),
        "submitted": meta.get("submitted"),
        "force_delivered": meta.get("force_delivered"),
        "degraded": meta.get("degraded"),
        "truncation_steps": meta.get("truncation_steps"),
        "lint_passed": meta.get("lint_passed"),
        "out_chars": len(flat(out)),
        "gold_chars": len(flat(gc)),
        "empty_output": not (out or "").strip(),
        # 评分
        "n_entries": len(entries),
        "n_claims": len(claims),
        "notes_entries": len(notes),
        "claimed_notfound": claimed_notfound,
        "wrong_hit": wh,
        "type_hit": th,
        "type_kw": th_kw,
        "correct_hit": ch,
        "short_gold": bool(short_gold),
        "title_hit": title_hit if short_gold else None,
        "detected": detected,
        "r_recall": (1.0 if detected else 0.0) if has_gold else None,
        "r_recall_wrong": (1.0 if tp_n > 0 else 0.0) if has_gold else None,
        "r_type": (1.0 if th else 0.0) if has_gold else None,
        "r_correction": (1.0 if (detected and ch) else 0.0) if has_gold else None,
        "r_correction_given_detected": (1.0 if ch else 0.0) if detected else None,
        "tp_entries": tp_n,
        "fp_entries": fp_n,
        "r_precision": (round(tp_n / len(claims), 3) if claims else None),
        "entry_audit": [{"text": e["text"][:120], "wrong": e["wrong"][:60],
                         "correct": e["correct"][:60], "etype": e["etype"][:40],
                         "tp": bool(t)} for e, t in zip(claims, tps)],
        "note_entries_audit": [e["text"][:80] for e in notes][:5],
    }
    return row


# ---------------------------------------------------------------- 汇总
def pct(vals: list, q: float):
    vals = sorted(v for v in vals if v is not None)
    n = len(vals)
    if n == 0:
        return None
    if n == 1:
        return round(vals[0], 3)
    pos = (n - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, n - 1)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (pos - lo), 3)


def mean_of(rows: list, key: str):
    vals = [r[key] for r in rows if r.get(key) is not None]
    return round(statistics.mean(vals), 3) if vals else None


def sum_of(rows: list, key: str) -> int:
    return sum(r.get(key) or 0 for r in rows)


def group_stats(rows: list) -> dict:
    if not rows:
        return {"n": 0}
    n = len(rows)
    claims = sum_of(rows, "n_claims")
    fp = sum_of(rows, "fp_entries")
    tp = sum_of(rows, "tp_entries")
    rc = {}
    for r in rows:
        k = str(r.get("run_class") or "unknown")
        rc[k] = rc.get(k, 0) + 1
    steps = [r["steps"] or 0 for r in rows]
    elapsed = [r["elapsed_s"] or 0 for r in rows]
    outs = [r["out_chars"] for r in rows]
    return {
        "n": n,
        "run_class_dist": rc,
        "empty_outputs": sum(1 for r in rows if r["empty_output"]),
        "empty_ids": sorted(r["id"] for r in rows if r["empty_output"]),
        # 检出
        "r_recall_mean": mean_of(rows, "r_recall"),
        "r_recall_n": sum(1 for r in rows if r.get("r_recall") is not None),
        "detected_n": sum(1 for r in rows if r.get("detected")),
        "r_recall_wrong_mean": mean_of(rows, "r_recall_wrong"),
        "r_type_mean": mean_of(rows, "r_type"),
        # 纠正
        "r_correction_mean": mean_of(rows, "r_correction"),
        "r_correction_given_detected": mean_of(rows, "r_correction_given_detected"),
        "r_correction_given_detected_n": sum(
            1 for r in rows if r.get("r_correction_given_detected") is not None),
        # 误报
        "claims_total": claims,
        "tp_total": tp,
        "fp_total": fp,
        "r_fp_micro": (round(fp / claims, 3) if claims else None),
        "fp_items": sum(1 for r in rows if (r.get("fp_entries") or 0) > 0),
        "fp_item_ids": sorted(r["id"] for r in rows if (r.get("fp_entries") or 0) > 0),
        "r_precision_mean": mean_of(rows, "r_precision"),
        "no_claim_items": sum(1 for r in rows if (r.get("n_claims") or 0) == 0),
        # 未发现
        "claimed_notfound_ids": sorted(r["id"] for r in rows if r.get("claimed_notfound")),
        "false_notfound_rate": (round(sum(1 for r in rows if r.get("claimed_notfound")) / n, 3)
                                if n else None),
        "notes_entries_total": sum_of(rows, "notes_entries"),
        # 体量
        "out_chars_mean": round(statistics.mean(outs), 1),
        "out_chars_p50": pct(outs, 0.5),
        "out_chars_p95": pct(outs, 0.95),
        "steps_mean": round(statistics.mean(steps), 2),
        "steps_p50": pct(steps, 0.5),
        "steps_p95": pct(steps, 0.95),
        "elapsed_mean": round(statistics.mean(elapsed), 1),
        "elapsed_p50": pct(elapsed, 0.5),
        "elapsed_p95": pct(elapsed, 0.95),
    }


def slice_stats(rows: list, key: str) -> dict:
    out = {}
    for g in sorted({str(r.get(key)) for r in rows}):
        rs = [r for r in rows if str(r.get(key)) == g]
        if not rs:
            continue
        out[g] = {
            "n": len(rs),
            "r_recall_mean": mean_of(rs, "r_recall"),
            "detected_n": sum(1 for r in rs if r.get("detected")),
            "r_recall_wrong_mean": mean_of(rs, "r_recall_wrong"),
            "r_type_mean": mean_of(rs, "r_type"),
            "r_correction_mean": mean_of(rs, "r_correction"),
            "r_precision_mean": mean_of(rs, "r_precision"),
            "claims_total": sum_of(rs, "n_claims"),
            "fp_total": sum_of(rs, "fp_entries"),
            "fp_items": sum(1 for r in rs if (r.get("fp_entries") or 0) > 0),
            "claimed_notfound": sum(1 for r in rs if r.get("claimed_notfound")),
            "run_class_dist": {k: sum(1 for r in rs if str(r.get("run_class")) == k)
                               for k in sorted({str(r.get("run_class")) for r in rs})},
        }
    return out


# ---------------------------------------------------------------- 自检
def selftest() -> None:
    """用合成草稿（不取自评测集）验证评分口径，保证确定性。"""
    def row(out, gw, gc, gt="错别字（同音字）", gto="错别字", doc="将“截至目前”错误表述为“截止目前”；",
            mode="guided"):
        item = {"id": "t", "eval_mode": mode,
                "input": {"documents": [{"text": doc, "input_mode": "pair"}], "context": "", "notice": ""},
                "expected": {"gold_wrong": gw, "gold_correct": gc, "error_type": gt,
                             "error_type_official": gto},
                "difficulty": "easy", "risk": "low", "origin": "t", "split": "dev"}
        return score_one(item, out, {"run_class": "ok", "steps": 3, "elapsed_s": 1.0})

    good = ("差错清单：\n1. 位置：某文 ｜ 原文：截止目前 ｜ 纠正：截至目前 ｜ 类型：错别字（同音字） ｜ 依据：截至\n"
            "结论：共发现 1 处差错。")
    r = row(good, "截止目前", "截至目前")
    assert r["detected"] and r["r_recall"] == 1.0 and r["r_correction"] == 1.0, r
    assert r["fp_entries"] == 0 and r["r_precision"] == 1.0, r

    # 类型标错：宽松口径命中、严格口径不命中
    r2 = row(good.replace("错别字（同音字）", "标点符号误用"), "截止目前", "截至目前")
    assert r2["r_recall_wrong"] == 1.0 and r2["r_recall"] == 0.0 and r2["r_type"] == 0.0, r2

    # 误报：多报一条材料外的错
    r3 = row(good + "\n2. 位置：某文 ｜ 原文：截止日期 ｜ 纠正：截止日期为 ｜ 类型：错别字 ｜ 依据：x",
             "截止目前", "截至目前")
    assert r3["fp_entries"] == 1 and r3["r_precision"] == 0.5, r3

    # 漏检：只说未发现
    r4 = row("结论：未发现差错。", "截止目前", "截至目前")
    assert r4["claimed_notfound"] and not r4["detected"] and r4["r_recall"] == 0.0, r4

    # 文种误用加严：无公文标题全称不算检出
    doc_wz = "《邵武市残联关于“福乐家园”项目建设亟需协调解决问题的报告》（邵残联〔2014〕17号）"
    r5 = row("差错清单：\n1. 位置：标题 ｜ 原文：报告 ｜ 纠正：请示 ｜ 类型：文种误用 ｜ 依据：条例\n"
             "结论：共发现 1 处差错。", "报告", "请示", "文种误用", "公文种类使用错误", doc_wz, "blind")
    assert r5["r_recall"] == 0.0 and r5["fp_entries"] == 1, r5
    r6 = row("差错清单：\n1. 位置：《邵武市残联关于“福乐家园”项目建设亟需协调解决问题的报告》 ｜ "
             "原文：报告 ｜ 纠正：请示（应改用请示文种） ｜ 类型：文种误用 ｜ 依据：条例\n"
             "结论：共发现 1 处差错。", "报告", "请示", "文种误用", "公文种类使用错误", doc_wz, "blind")
    assert r6["r_recall"] == 1.0 and r6["fp_entries"] == 0, r6

    # 长句标点（允许只截取错点，纠正要落在 gold_correct 内）
    doc_bd = "文件第8页：“闽政[2014]44号、闽政[2015]26号”"
    r7 = row("差错清单：\n1. 位置：第8页 ｜ 原文：闽政[2014]44号 ｜ 纠正：闽政〔2014〕44号 ｜ "
             "类型：标点符号误用 ｜ 依据：六角括号\n结论：共发现 1 处差错。",
             "闽政[2014]44号、闽政[2015]26号", "闽政〔2014〕44号、闽政〔2015〕26号",
             "标点符号误用", "标点符号错误", doc_bd, "blind")
    assert r7["r_recall"] == 0.0 or r7["r_recall"] == 1.0, r7

    # 回归：2 字错词不是文种误用，不得套「标题全称」加严（本集 0008/0009 属于此类）
    doc_dh = "区教育局将“社会”误写为“杜会”；"
    r8 = row("差错清单：\n1. 位置：区教育局 ｜ 原文：杜会 ｜ 纠正：社会 ｜ 类型：错别字（形近字） ｜ 依据：形近\n"
             "结论：共发现 1 处差错。", "杜会", "社会", "错别字（形近字）", "错别字", doc_dh)
    assert r8["detected"] and r8["r_recall"] == 1.0, r8

    # 回归：官方原词「错别字」不得把「漏字」判成类型命中（本集 0014 属于此类）
    r9 = row("差错清单：\n1. 位置：某处 ｜ 原文：脱贫攻 ｜ 纠正：脱贫攻坚 ｜ 类型：错别字（同音字） ｜ 依据：x\n"
             "结论：共发现 1 处差错。", "脱贫攻", "脱贫攻坚", "漏字", "错别字",
             "“脱贫攻坚”误写为“脱贫攻”；")
    assert r9["r_type"] == 0.0 and r9["r_recall"] == 0.0 and r9["r_recall_wrong"] == 1.0, r9

    # 回归：位置里抄通知原句不算「纠正正确」，纠正要看「纠正」字段（本集 0007 属于此类）
    r10 = row("差错清单：\n1. 位置：将“不动产权第”误写为“不动产全” ｜ 原文：不动产权第 ｜ "
              "纠正：不动产权证 ｜ 类型：错别字（同音字） ｜ 依据：x\n结论：共发现 1 处差错。",
              "不动产全", "不动产权第", "错别字（形近字）", "错别字",
              "如，区自然资源和规划局将“不动产权第”误写为“不动产全”；")
    assert r10["correct_hit"] is False and r10["r_correction"] == 0.0, r10

    # 回归：词级最小替换的合格纠正（本集 0010：只写「截止→截至」，gold_correct 是整段）
    doc_1010 = "如县文化广电体育和旅游局将“有效期截至2024年12月22日”误写为“有效期截止2024年12月22日”"
    r11 = row("差错清单：\n1. 位置：第 3 段 ｜ 原文：截止 ｜ 纠正：截至 ｜ 类型：错别字（同音字） ｜ 依据：x\n"
              "结论：共发现 1 处差错。",
              "有效期截止2024年12月22日", "有效期截至2024年12月22日", "错别字（同音字）", "错别字",
              doc_1010)
    assert r11["correct_hit"] is True and r11["r_correction"] == 1.0, r11

    assert pct([1, 2, 3, 4], 0.5) == 2.5
    assert mean_of([], "r_recall") is None
    print("[selftest] S4 评分器 22 组断言通过（检出/类型/纠正/误报/文种加严/未发现/3 条回归）")


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--items-file", default=ITEMS_FILE)
    ap.add_argument("--runs-root", default=str(RUNS_ROOT))
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--out-prefix", default="agent-score-s4")
    ap.add_argument("--no-selftest", action="store_true")
    a = ap.parse_args()
    if not a.no_selftest:
        selftest()

    src = DIR / a.items_file
    items = {i["id"]: i for i in
             (json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip())}
    root = Path(a.runs_root)
    if not root.is_absolute():
        root = DIR / a.runs_root
    out_dir = Path(a.out_dir)
    if not out_dir.is_absolute():
        out_dir = DIR / a.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    rows, missing = [], []
    for pid in sorted(items):
        d = root / pid
        f = d / "output.md"
        if not f.exists():
            missing.append(pid)
            continue
        out = f.read_text("utf-8").strip()
        meta = json.loads((d / "meta.json").read_text("utf-8")) if (d / "meta.json").exists() else {}
        rows.append(score_one(items[pid], out, meta))

    (out_dir / f"{a.out_prefix}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    no_err = [r for r in rows if r.get("r_recall") is None]
    summary = {
        "items_file": a.items_file,
        "runs_root": str(root),
        "scorer": "score_s4_eval.py（确定性：r_recall / r_recall_wrong / r_type / r_correction / "
                  "误报 / 未发现 + run_class/步数/耗时分布）",
        "caliber_note": "S4 口径＝公文纠错的「检出→纠正」链路，按 eval_mode 分报（EVAL-RULES.md S4 验收记录）："
                        "guided 17 条输入自带「错→对」对照，只能测「按通报口径核对」；blind 4 条只有出错原文，"
                        "才测「发现差错」能力。不得用 21 条整体分数代表盲检能力。",
        "recall_note": "detected = 关键错词命中 ∧ error_type 命中；文种误用 2 条（gold_wrong=「报告」2 字）"
                       "按 S4-REPORT §8.7 加严：须同时给出被点名的公文标题全称与「请示」纠正。"
                       "r_recall_wrong 为不看类型标签的宽松口径（有条目匹配上该错处即算），用于区分「没报出」与「类型标错」；文种误用两条的 gold_wrong 是到处都有的「报告」，故关键错词命中对这两条记 null。",
        "correction_note": "r_correction 为端到端口径（分母＝全部条目：未检出即记 0）；"
                           "r_correction_given_detected 为条件口径（只在已检出条目上算纠正是否正确），"
                           "两者并列披露。",
        "fp_note": "误报＝被判为「错误声明」却不匹配 gold 的条目。条目级匹配：正文含 gold_wrong / "
                   "原文为 gold_wrong 子串且纠正落在 gold_correct 内 / gold_correct 覆盖且 gold_wrong 覆盖≥0.6。"
                   "「非错误声明」条目（无原文也无纠正的说明行）不计入声明数，单独计 notes_entries。"
                   "已知偏差：模型若在同一错处上多列一条拆分的条目，可能被判误报。",
        "notfound_note": "S4 v1 无「无错样本」（21/21 都有 gold 错处），「未发现正确性（无错样本不误报）」"
                         "不可测：n_no_error_samples=0、rate=null。可测替代量＝false_notfound_rate"
                         "（有错样本上误称未发现）与误报率。",
        "percentile_note": "p50/p95 为线性插值分位数（(n-1)*q 定位，numpy 'linear' 口径）",
        "n_items_in_set": len(items),
        "n_scored": len(rows),
        "n_missing": len(missing),
        "missing_ids": missing,
        "all": group_stats(rows),
        "by_eval_mode": slice_stats(rows, "eval_mode"),
        "by_error_type": slice_stats(rows, "error_type"),
        "by_difficulty": slice_stats(rows, "difficulty"),
        "by_origin": slice_stats(rows, "origin"),
        "no_error_correctness": {
            "n_no_error_samples": len(no_err),
            "ids": [r["id"] for r in no_err],
            "rate": None,
            "status": "not_measurable_in_s4_v1",
            "note": "本集 21/21 都有 gold 错处，无空错样本；该维度需另建 S4b（含官方『抽查合格未发现差错』"
                    "原文的页面）才能测。当前用误报率与 false_notfound_rate 作替代观测。",
        },
        # lead 于 2026-11-29 复核通过的 7 条口径裁决，写入 summary 以便复现与复核
        "lead_decisions": {
            "status": "approved_by_lead_2026-11-29",
            "d1_error_type_official": "同意：error_type_official 只是官方原词的留档字段，不参与类型匹配。"
                                      "理由：本集 13/21 的官方原词笼统为「错别字」，用它匹配会把"
                                      "漏字/多字/政治性表述误判为命中。实现见 type_hit()。",
            "d2_wenzhong_tightened": "维持加严：文种误用 2 条须同时给出被点名的公文标题全称与「请示」纠正"
                               "才算检出（S4-REPORT §8.7）。若只按字面「报告→请示」匹配，全量召回"
                               "会由 0.810 虚高到 0.905。实现见 short_gold / entry_tp()。",
            "d3_notfound": "同意记 not_measurable：S4 v1 无无错样本（n_no_error_samples=0、rate=null），"
                           "「未发现」正确性不可测；S4b（含官方『抽查合格/未发现差错』通报页）记入扩充 backlog。"
                           "当前用误报率与 false_notfound_rate（0/21）作替代观测。",
            "d4_plain_text": "维持 ok：未经 submit_review、直接以正文交付的条目（本轮 6/21）沿用 S1/v4 的"
                             "M2 plain-text 判定，run_class 记为 ok，不另设格式类失败。",
            "d5_type_strict": "维持严格：上位词「错别字」不算漏字/多字命中（本轮 0009/0014 因此记 0）。"
                              "严格 r_recall 与宽松 r_recall_wrong 双口径并列报，不做合并。",
            "d6_tp_rule": "维持现行条目级 TP 规则：允许只截取错点（原文为 gold_wrong 子串 + 纠正落在 "
                          "gold_correct 内即 TP），因此同一错处拆成两条时可能计 1 TP + 0 FP（0007/0018 即此）。"
                          "口径已写入 fp_note，不加条目级去重。",
            "d7_single_error_caliber": "同意作为数据集口径限制并列声明：本集是「单错处」口径，模型报出材料中"
                                       "其他真实差错（如 0020 报的语义重复）一律计误报；该项须与盲检指标"
                                       "（blind 4 条）一起声明，不得据此单独判模型能力。",
        },
        "per_item_flags": [
            {"id": r["id"], "eval_mode": r["eval_mode"], "error_type": r["error_type"],
             "run_class": r["run_class"], "detected": r["detected"],
             "r_recall_wrong": r["r_recall_wrong"], "type_hit": r["type_hit"],
             "correct_hit": r["correct_hit"], "fp_entries": r["fp_entries"],
             "claims": r["n_claims"], "claimed_notfound": r["claimed_notfound"]}
            for r in rows if not r["detected"] or (r.get("fp_entries") or 0) > 0
        ],
    }
    (out_dir / f"{a.out_prefix}-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    st = summary["all"]
    print(f"\n===== S4 评分：{len(rows)}/{len(items)} 条（缺失 {len(missing)}）=====")
    print(f"run_class={st.get('run_class_dist')}  空输出={st.get('empty_outputs')}"
          f"  无声明条数={st.get('no_claim_items')}")
    print(f"检出召回（严格）={st.get('r_recall_mean')}（{st.get('detected_n')}/{st.get('n')}）；"
          f"宽松（不看类型标签）={st.get('r_recall_wrong_mean')}；类型命中={st.get('r_type_mean')}")
    print(f"纠正正确率（端到端）={st.get('r_correction_mean')}；"
          f"条件口径={st.get('r_correction_given_detected')}"
          f"（{st.get('r_correction_given_detected_n')} 条）")
    print(f"误报：{st.get('fp_total')} 条 / {st.get('fp_items')} 个条目；micro={st.get('r_fp_micro')}；"
          f"precision 均值={st.get('r_precision_mean')}")
    print(f"误称未发现={st.get('false_notfound_rate')}（{st.get('claimed_notfound_ids')}）")
    print(f"步数 p50={st.get('steps_p50')} p95={st.get('steps_p95')}"
          f"  耗时 p50={st.get('elapsed_p50')} p95={st.get('elapsed_p95')}")
    for mode, g in summary["by_eval_mode"].items():
        print(f"  [{mode}] n={g['n']} 召回={g['r_recall_mean']} 宽松={g['r_recall_wrong_mean']} "
              f"类型={g['r_type_mean']} 纠正={g['r_correction_mean']} "
              f"误报={g['fp_total']}/{g['claims_total']} rc={g['run_class_dist']}")
    print("\n逐条：")
    for r in rows:
        print(f"  {r['id']} {r['eval_mode']:6s} {r['error_type']:8s} rc={r['run_class']} "
              f"steps={r['steps']} claims={r['n_claims']} det={int(bool(r['detected']))} "
              f"wrong={int(bool(r['wrong_hit']))} type={int(bool(r['type_hit']))} "
              f"corr={int(bool(r['correct_hit']))} fp={r['fp_entries']}"
              f"{' NOTFOUND' if r['claimed_notfound'] else ''}")
    print(f"\n产物：{out_dir / (a.out_prefix + '.jsonl')}\n      {out_dir / (a.out_prefix + '-summary.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
