#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""S3 体例自适应探针（离线、确定性、纯标准库）。

三个子命令
----------
labels  对 71 条金标 expected.gold_answer 逐条打体例标签，输出 style-labels.jsonl。
predict 用 eval-audit.json 的 kind + input.documents 的 title/text 正则特征推断体例，
        预测 71 条现有 output.md 在新规则下的首句/篇幅/声明变化，并断言岱岳 20/20 不变。
check   自检标签与 evidence 的一一对应关系、字段完整性、跨区县矛盾是否已解释。

硬约束：不调引擎、不联网、不写任何被保护文件（runner / 评分器 / 评测集 / 金标只读）。
只用标准库：argparse/json/re/pathlib/sys/collections。

用法
----
python style_probe.py labels  --set s3-eval-set-v2.jsonl --out style-labels.jsonl
python style_probe.py predict --runs runs/agent-s3-v4 --labels style-labels.jsonl
python style_probe.py check
"""

import argparse
import json
import re
import sys
from collections import Counter, OrderedDict
from pathlib import Path

# ------------------------------------------------------------------ 常量
STYLE_HUIBAO = "确定体"      # 岱岳汇报：会议确定，原则同意汇报内容。
STYLE_LINGXUE = "领学体"     # 岱岳领学变体：无「原则同意」结论，直接会议要求/会议强调/分条
STYLE_NARRATIVE = "叙事体"   # 德城：会议听取/会议首先由…传达学习
STYLE_INTERP = "解读体"      # 历下：议题解读/汇报材料体，无会议结论句
STYLE_AGENDA = "议程体"      # 茌平：（三）听取了…的汇报

STYLES = [STYLE_HUIBAO, STYLE_LINGXUE, STYLE_NARRATIVE, STYLE_INTERP, STYLE_AGENDA]
CONFIDENCES = ["high", "medium", "low"]

# 篇幅分桶（金标实测用，全角字符按 Python len 计）
BUCKETS = [(200, "≤200"), (300, "201–300"), (500, "301–500"), (700, "501–700")]
BUCKET_TOP = ">700"

# 声明括注：金标里是否出现「材料未载明…」式括注
DECL_RE = re.compile(r"[（(][^）)]{0,40}(?:未载明|未明确|未提及|未见载明)[^）)]{0,40}[）)]")
# 问责表述（排除「负责人」这类非分工表述）
ACCT_RE = re.compile(r"(牵头|配合|负责(?!人)|主责|分工)")
# 分条标记：行首中文序号
ITEM_LINE_RE = re.compile(r"(?m)^[ \t]*(?:[一二三四五六七八九十]+[是要]|（[一二三四五六七八九十]+）)")
ITEM_ANY_RE = re.compile(r"(?:[一二三四五六七八九十]+[是要]|（[一二三四五六七八九十]+）)")
AGENDA_RE = re.compile(r"^（[一二三四五六七八九十]+）\s*听取了")
NARRATIVE_RE = re.compile(r"^会议(?:听取|分别听取|首先听取|书面听取|传达了|首先由|由)")
HUIBAO_RE = re.compile(r"^会议确定")
LINGXUE_LEAD_RE = re.compile(r"^(?:一要|一是|会议要求|会议强调)")

# 段落结构判定
STRUCT_AGENDA = "议程条目"
STRUCT_ITEMIZED = "分条式"
STRUCT_INLINE = "行内枚举"
STRUCT_PARA = "多段直述"
STRUCT_PLAIN = "单段直述"


def bucket_of(n):
    for lim, name in BUCKETS:
        if n <= lim:
            return name
    return BUCKET_TOP


def bucket_rank(name):
    return [b for _, b in BUCKETS] .index(name) if name in [b for _, b in BUCKETS] else len(BUCKETS)


# ------------------------------------------------------------------ 通用读写
def read_jsonl(path):
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def load_set(path):
    return read_jsonl(path)


def index_by_id(rows):
    return {r["id"]: r for r in rows}


def material_text(row):
    docs = row.get("input", {}).get("documents", []) or []
    return "\n".join((d.get("text") or "") for d in docs)


def material_title(row):
    docs = row.get("input", {}).get("documents", []) or []
    return (docs[0].get("title") or "") if docs else ""


# ------------------------------------------------------------------ 首句/切片工具
def first_sentence(text, maxlen=60):
    """返回 (quote, span)。quote 为金标原文精确切片，span=(start,end)。

    句界取首个「。」「\\n」；若句界是换行，则 quote 不含换行符但 span 仍精确闭合。
    """
    m = re.search(r"[。\n]", text)
    if m and m.group() == "\n":
        end = m.start()
    else:
        end = (m.start() + 1) if m else len(text)
    quote = text[:end]
    if len(quote) > maxlen:
        quote = quote[:maxlen]
        end = maxlen
    return quote, (0, end)


def find_quote(text, pattern, ctx=0, limit=40):
    """按正则找第一个命中，返回 (quote, span) 或 None。quote 为原文精确切片。"""
    m = re.search(pattern, text) if isinstance(pattern, str) else pattern.search(text)
    if not m:
        return None
    s = max(0, m.start() - ctx)
    e = min(len(text), m.end() + ctx)
    if e - s > limit:
        e = s + limit
    return text[s:e], (s, e)


def tail_quote(text, n=24):
    s = max(0, len(text) - n)
    return text[s:], (s, len(text))


# ------------------------------------------------------------------ 金标体例分类（labels）
def classify_gold(text):
    """返回 (style, rule_note)。只依据金标首句/结构，确定性。"""
    if AGENDA_RE.match(text):
        return STYLE_AGENDA, "首句=「（X）听取了…的汇报」议程条目"
    if HUIBAO_RE.match(text):
        return STYLE_HUIBAO, "首句=「会议确定，原则同意…」结论句"
    if NARRATIVE_RE.match(text):
        return STYLE_NARRATIVE, "首句=「会议听取/会议首先由…」叙事句"
    if LINGXUE_LEAD_RE.match(text):
        return STYLE_LINGXUE, "首句=会议要求/会议强调/一要，无「原则同意」结论"
    # 解读体为兜底类：既无本区会议结论句，也无德城式导读句
    return STYLE_INTERP, "无会议结论句，议题解读/汇报材料体（兜底类）"


def structure_evidence(text):
    """段落结构证据：优先行首分条标记，其次行内枚举，再次段落边界；均取自原文切片。"""
    m = ITEM_LINE_RE.search(text)
    if m:
        s, e = m.start(), min(len(text), m.start() + 18)
        return text[s:e], (s, e), STRUCT_ITEMIZED
    m = ITEM_ANY_RE.search(text)
    if m:
        s, e = m.start(), min(len(text), m.start() + 18)
        return text[s:e], (s, e), STRUCT_INLINE
    # 无编号：第二自然段段首作为结构证据；只有一段则用结尾句
    idx = text.find("\n")
    if idx >= 0 and idx + 1 < len(text):
        s = idx + 1
        e = min(len(text), s + 18)
        return text[s:e], (s, e), STRUCT_PARA
    q, span = tail_quote(text, 24)
    return q, span, STRUCT_PLAIN


def declaration_evidence(text):
    hit = find_quote(text, DECL_RE, ctx=0, limit=60)
    if hit:
        return {"quote": hit[0], "span": list(hit[1])}, True
    return {"quote": "无", "span": None}, False


def accountability_evidence(text):
    hit = find_quote(text, ACCT_RE, ctx=8, limit=34)
    if hit:
        return {"quote": hit[0], "span": list(hit[1])}
    return {"quote": "无", "span": None}


def label_one(row):
    gold = row["expected"]["gold_answer"]
    style, rule = classify_gold(gold)
    fs_quote, fs_span = first_sentence(gold)
    st_quote, st_span, struct_kind = structure_evidence(gold)
    decl, has_decl = declaration_evidence(gold)
    acct = accountability_evidence(gold)

    note_parts = []
    confidence = "high"

    if style == STYLE_LINGXUE:
        # 岱岳 3 条非典型：分别说明变体
        if gold.startswith("一要"):
            note_parts.append("岱岳非典型①：无会议开场句，直接以「一要」分条领学提纲起笔，"
                              "缺「原则同意」结论与 owners 牵引句")
            confidence = "high"
        elif gold.startswith("会议要求"):
            note_parts.append("岱岳非典型②：以「会议要求，要聚焦…」单段起笔，无编号分条、"
                              "无「原则同意」结论，故不归确定体")
            confidence = "medium"
        elif gold.startswith("会议强调"):
            note_parts.append("岱岳非典型③：以「会议强调，…」替代「会议确定，原则同意…」，"
                              "其余结构（会议要求：+ 一是分条 + 此外收尾）近确定体")
            confidence = "medium"
    if style == STYLE_INTERP and gold.startswith("会议"):
        note_parts.append("解读体边界：首句「会议集体研究…」为议题解读页导语，"
                          "非纪要结论句，故仍归解读体")
        confidence = "medium"
    if style == STYLE_INTERP:
        note_parts.append("金标为议题解读正文自述（与材料 4-gram 重合高），无会议声音、无分条")
    if style == STYLE_AGENDA:
        note_parts.append("金标为会议纪要议程序号条目，序号（X）由纪要序列决定，材料未载明")

    # kind 旁车与金标体例错配（审计 kind=领学 但金标是确定体）
    return {
        "id": row["id"],
        "style": style,
        "evidence": {
            "first_sentence": {"quote": fs_quote, "span": list(fs_span)},
            "structure": {"quote": st_quote, "span": list(st_span)},
            "length": {"chars": len(gold.strip()), "bucket": bucket_of(len(gold.strip()))},
            "declaration": decl,
            "accountability": acct,
        },
        "confidence": confidence,
        "_struct_kind": struct_kind,
        "_rule": rule,
        "_has_decl": has_decl,
        "_note_parts": note_parts,
    }


def cmd_labels(args):
    rows = load_set(args.set)
    audit_path = Path(args.audit)
    kind_map = {}
    if audit_path.exists():
        for r in json.loads(audit_path.read_text("utf-8")):
            if r.get("id") and (r.get("kind") or "").strip():
                k = r["kind"].strip()
                kind_map[r["id"]] = "领学" if k in ("领学", "传达", "学习", "传达学习") else "汇报"

    labelled, unclassified = [], []
    for row in rows:
        lab = label_one(row)
        if lab["style"] == "unknown":
            unclassified.append(row["id"])
            lab["style"] = STYLE_HUIBAO
            lab["confidence"] = "low"
        # kind 错配说明：审计 kind=领学 但金标体例为确定体
        if kind_map.get(row["id"]) == "领学" and lab["style"] == STYLE_HUIBAO:
            lab["_note_parts"].append(
                "审计 kind=领学，但金标首句为「会议确定，原则同意」→ kind 与体例错配，"
                "判定器不得用 kind 选领学体")
        notes = [p for p in lab.pop("_note_parts") if p]
        struct_kind = lab.pop("_struct_kind")
        rule = lab.pop("_rule")
        lab.pop("_has_decl")
        lab["evidence"]["structure"]["kind"] = struct_kind
        lab["note"] = "；".join(notes) if notes else None
        lab["_rule"] = rule
        labelled.append(lab)

    # 输出（去掉内部字段）
    out_rows = []
    for lab in labelled:
        out_rows.append(OrderedDict([
            ("id", lab["id"]),
            ("style", lab["style"]),
            ("evidence", lab["evidence"]),
            ("confidence", lab["confidence"]),
            ("note", lab["note"]),
        ]))
    write_jsonl(args.out, out_rows)

    # ---------------- 统计打印
    n = len(out_rows)
    styles = Counter(r["style"] for r in out_rows)
    confs = Counter(r["confidence"] for r in out_rows)
    print("=" * 78)
    print(f"labels: {n}/{len(rows)} 条已打标 -> {args.out}")
    print(f"unclassified(raw): {len(unclassified)} {unclassified}")
    print("体例分布: " + "  ".join(f"{s}={styles.get(s,0)}" for s in STYLES))
    print("confidence 分布: " + "  ".join(f"{c}={confs.get(c,0)}" for c in CONFIDENCES))
    print()

    # 逐 origin × 体例交叉表
    by_origin = OrderedDict()
    for row, out in zip(rows, out_rows):
        by_origin.setdefault(row["origin"], Counter())[out["style"]] += 1
    print("origin × 体例（仅打印，用于人工复核；判定器不使用 origin）")
    hdr = "origin".ljust(10) + "".join(s.ljust(8) for s in STYLES) + "合计"
    print(hdr)
    for o, c in by_origin.items():
        print(o.ljust(10) + "".join(str(c.get(s, 0)).ljust(8) for s in STYLES) + str(sum(c.values())))
    print()

    # 每类最具区分度的特征（供设计文档引用）
    feat = feature_table(rows, out_rows)
    print(feat)
    return 0


def feature_table(rows, out_rows):
    """按体例统计 5 个维度的实测分布，直接可贴进设计文档。"""
    idx = index_by_id(rows)
    stats = {s: {"n": 0, "buckets": Counter(), "req_colon": 0, "req_comma": 0,
                 "no_req": 0, "decl": 0, "lead_word": 0, "fenTiao": 0,
                 "inline_enum": 0, "narr": 0, "lens": []} for s in STYLES}
    for out in out_rows:
        gold = idx[out["id"]]["expected"]["gold_answer"].strip()
        s = out["style"]
        st = stats[s]
        st["n"] += 1
        st["lens"].append(len(gold))
        st["buckets"][bucket_of(len(gold))] += 1
        if "会议要求：" in gold:
            st["req_colon"] += 1
        elif "会议要求，" in gold:
            st["req_comma"] += 1
        else:
            st["no_req"] += 1
        if DECL_RE.search(gold):
            st["decl"] += 1
        if re.search(r"牵头|配合", gold):
            st["lead_word"] += 1
        if ITEM_LINE_RE.search(gold):
            st["fenTiao"] += 1
        if ITEM_ANY_RE.search(gold):
            st["inline_enum"] += 1
        if re.search(r"[。\n]", gold):
            st["narr"] += 1

    lines = []
    lines.append("体例特征实测表（金标 N=71）")
    lines.append("| 体例 | 条数 | 篇幅中位/区间 | 篇幅众数桶 | 「会议要求：」 | 「会议要求，」 | 无会议要求 | not_stated括注 | 含牵头/配合 | 行首分条 | 含行内枚举 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for s in STYLES:
        st = stats[s]
        if st["n"] == 0:
            lines.append(f"| {s} | 0 | – | – | – | – | – | – | – | – | – |")
            continue
        lens = sorted(st["lens"])
        med = lens[len(lens) // 2]
        mode_bucket = st["buckets"].most_common(1)[0][0]
        lines.append("| {} | {} | {} / {}–{} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            s, st["n"], med, lens[0], lens[-1], mode_bucket,
            st["req_colon"], st["req_comma"], st["no_req"], st["decl"],
            st["lead_word"], st["fenTiao"], st["inline_enum"]))
    lines.append("")
    lines.append("篇幅分桶明细（实测）")
    lines.append("| 体例 | " + " | ".join([b for _, b in BUCKETS] + [BUCKET_TOP]) + " |")
    lines.append("|---|" + "---|" * (len(BUCKETS) + 1))
    for s in STYLES:
        st = stats[s]
        cells = [str(st["buckets"].get(b, 0)) for _, b in BUCKETS] + [str(st["buckets"].get(BUCKET_TOP, 0))]
        lines.append(f"| {s} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


# ------------------------------------------------------------------ 判定器（predict）
DOCX_MARK = re.compile(r"常务会议材料|签发人")
LEDE_HOLD = re.compile(r"主持召开(?:了)?区政府常务会议|主持召开了区政府常务会议")
TITLE_YITI = re.compile(r"议题解读")
TITLE_HUIBAO = re.compile(r"(?:汇报|汇\s+报|说\s+明|说明)\s*$")
# 领学材料题名特征：会议精神/重要文章/重要讲话/学习问答/提纲/召开会议/文献名/领导人名
LINGXUE_TITLE = re.compile(
    r"会议精神|重要文章|重要讲话|讲话精神|学习问答|传达学习|提纲|召开会议|"
    r"习\s*近\s*平|建议》|条例》|决定》|问答》")


def infer_style(title, text):
    """只用材料特征（title/text 正则）推断体例。

    返回 dict(style, rule, confidence, reason, hits)
    优先级：docx 会议材料 > 纪要导语（主持/召开） > 议题解读题名 > 汇报题名 > unknown
    """
    head = text[:200]
    blob = title + "\n" + head
    if DOCX_MARK.search(blob):
        return {"style": STYLE_NARRATIVE, "rule": "R1", "confidence": "high",
                "reason": "材料含「常务会议材料/签发人」docx 版记",
                "hits": ["docx_mark"]}
    if (LINGXUE_TITLE.search(title) and not TITLE_YITI.search(title)
            and not TITLE_HUIBAO.search(title)):
        return {"style": STYLE_NARRATIVE, "rule": "R1b", "confidence": "high",
                "reason": "题名为传达学习/重要文章/会议精神类领学材料（无汇报/解读题名）",
                "hits": ["lingxue_title"]}
    if LEDE_HOLD.search(text[:120]):
        return {"style": STYLE_INTERP, "rule": "R2", "confidence": "high",
                "reason": "材料导语含「主持召开区政府常务会议」纪要式导语",
                "hits": ["lede"]}
    if TITLE_YITI.search(title):
        return {"style": STYLE_HUIBAO, "rule": "R3", "confidence": "high",
                "reason": "题名含「议题解读」，属议题解读页（岱岳式纪要配套页）",
                "hits": ["yiti"]}
    if TITLE_HUIBAO.search(title):
        return {"style": STYLE_AGENDA, "rule": "R4", "confidence": "medium",
                "reason": "web 汇报题名且无 docx 版记、无纪要导语、无议题解读标记 → 排除法归议程体",
                "hits": ["huibao_title"]}
    return {"style": "unknown", "rule": "R5", "confidence": "low",
            "reason": "无任何体例特征命中", "hits": []}


# ------------------------------------------------------------------ 拼装模板（槽位；仅用于预测，不改 runner）
OPEN_LITERAL = {
    (STYLE_HUIBAO, "汇报"): "会议确定，原则同意",
    (STYLE_HUIBAO, "领学"): "会议要求，深入学习领会",
}
TYPE_TOPIC_STRIP = re.compile(r"^(?:关于|全区|关于全区)|(?:的)?(?:议题解读|汇\s+报|说\s+明|情况说明)$")


def title_topic(title):
    t = title.strip()
    t = re.sub(r"^关于", "", t)
    t = re.sub(r"(?:的)?(?:议题解读|汇\s+报|说\s+明|情况说明)\s*$", "", t)
    return t.strip(" ，。、")


def current_owner(output_text):
    """从现有 output.md 第二行抽取牵头单位（内容层沿用，不重算）。"""
    lines = [ln.strip() for ln in output_text.split("\n") if ln.strip()]
    for ln in lines[1:3]:
        m = re.match(r"^(.{2,30}?)(?:牵头|配合)", ln)
        if m:
            return m.group(1).strip()
    return "有关部门"


def current_decl_len(output_text):
    hits = DECL_RE.findall(output_text)
    total = 0
    for m in DECL_RE.finditer(output_text):
        total += len(m.group(0))
    return total, len(hits)


def current_lead_family(output_text):
    return lead_family_of(output_text.strip())


def lead_family_of(t):
    """按首句字面判定首句族（用于换体前后比对）。"""
    if not t:
        return "其他"
    if t.startswith("会议确定"):
        return "确定"
    if t.startswith("会议要求，深入学习领会") or t.startswith("会议要求，深入学习"):
        return "领学决议"
    if re.match(r"^会议(?:听取|分别听取|首先听取|书面听取|传达了|首先由|由)", t):
        return "叙事听取"
    if AGENDA_RE.match(t):
        return "议程条目"
    return "其他"


GOLD_LEAD_FAMILY = {
    STYLE_HUIBAO: "确定",
    STYLE_LINGXUE: "领学决议",
    STYLE_NARRATIVE: "叙事听取",
    STYLE_AGENDA: "议程条目",
    STYLE_INTERP: "其他",
}

RULE_SHORT = {
    "R1": "docx 版记「常务会议材料/签发人」",
    "R1b": "领学材料题名（会议精神/重要文章/讲话）",
    "R2": "纪要式导语「主持召开区政府常务会议」",
    "R3": "题名含「议题解读」",
    "R4": "web 汇报题名（排除法）",
    "R5": "无特征命中→降级",
}


def predicted_opening(style, kind, title, text, owner):
    """按体例预测新规则下的首句字面（用于回归比对与篇幅机械增减）。"""
    if style == STYLE_HUIBAO:
        return OPEN_LITERAL[(STYLE_HUIBAO, kind)]
    topic = title_topic(title)
    if style == STYLE_NARRATIVE:
        if kind == "领学":
            return f"会议首先由分管领导同志传达学习了{topic}"
        return f"会议听取了{owner}关于{topic}的汇报"
    if style == STYLE_AGENDA:
        return f"（一）听取了{owner}关于{topic}的汇报"
    if style == STYLE_INTERP:
        # 解读体：取材料首个实质段落首句（跳过「X月X日，…主持召开…解读如下：」导语）
        for para in text.split("\n"):
            p = para.strip()
            if not p or LEDE_HOLD.search(p) or "解读如下" in p:
                continue
            m = re.search(r"[。；]", p)
            return (p[:m.start() + 1] if m else p)[:80]
        return "（材料首段无实质内容）"
    return ""


def cmd_predict(args):
    set_rows = load_set(args.set)
    idx = index_by_id(set_rows)
    labels = {r["id"]: r for r in read_jsonl(args.labels)}
    audit = {}
    ap = Path(args.audit)
    if ap.exists():
        for r in json.loads(ap.read_text("utf-8")):
            if r.get("id") and (r.get("kind") or "").strip():
                k = r["kind"].strip()
                audit[r["id"]] = "领学" if k in ("领学", "传达", "学习", "传达学习") else "汇报"

    runs = Path(args.runs)
    rows = []
    unknown = []
    agree = 0
    style_match = Counter()
    for row in set_rows:
        rid = row["id"]
        title, text = material_title(row), material_text(row)
        det = infer_style(title, text)
        kind = audit.get(rid, "汇报")
        out_path = runs / rid / "output.md"
        out_text = out_path.read_text("utf-8").strip() if out_path.exists() else ""
        lab = labels.get(rid)
        gold_style = lab["style"] if lab else None
        gold = row["expected"]["gold_answer"].strip()

        cur_family = current_lead_family(out_text)
        pred_open = predicted_opening(det["style"], kind, title, text, current_owner(out_text))
        pred_family = lead_family_of(pred_open) if det["style"] != "unknown" else cur_family
        gold_family = GOLD_LEAD_FAMILY.get(gold_style, "其他")
        if det["style"] == "unknown":
            pred_open = out_text.split("\n")[0].strip() if out_text else ""
            pred_family = cur_family  # 降级：保持现有行为

        if det["style"] == gold_style:
            agree += 1
            style_match["一致"] += 1
        else:
            style_match["不一致"] += 1
        if det["style"] == "unknown":
            unknown.append({"id": rid, "reason": det["reason"]})

        # 首句维度变更判定
        if pred_family == cur_family:
            change = "不变"
        elif pred_family == gold_family:
            change = "会变好"
        else:
            change = "变坏"

        # 篇幅维度：机械增减（首句替换 + 声明括注移除），正文内容保持不变
        cur_line = out_text.split("\n")[0].strip() if out_text else ""
        decl_len, decl_n = current_decl_len(out_text)
        if det["style"] == STYLE_HUIBAO:
            new_line = cur_line            # 确定体：首句字面与 v4 完全一致
            decl_delta = 0                 # 确定体：保留 not_stated 括注（回归保护）
            decl_action = "保留"
        else:
            new_line = pred_open
            decl_delta = -decl_len
            decl_action = "移除" if decl_n else "无"
        pred_len = len(out_text) - len(cur_line) + len(new_line) + decl_delta
        cur_bucket = bucket_of(len(out_text)) if out_text else "—"
        pred_bucket = bucket_of(pred_len)
        gold_bucket = bucket_of(len(gold))
        d_cur = abs(len(out_text) - len(gold))
        d_pred = abs(pred_len - len(gold))
        if d_pred < d_cur:
            len_change = "变好"
        elif d_pred > d_cur:
            len_change = "变坏"
        else:
            len_change = "不变"
        decl_change = "不变" if det["style"] == STYLE_HUIBAO else ("变好" if decl_n else "不变")

        rows.append({
            "id": rid,
            "origin": row.get("origin"),
            "kind": kind,
            "gold_style": gold_style,
            "pred_style": det["style"],
            "pred_rule": det["rule"],
            "pred_conf": det["confidence"],
            "pred_reason": det["reason"],
            "cur_lead": cur_family,
            "cur_first": cur_line[:34],
            "pred_open": pred_open,
            "pred_family": pred_family,
            "gold_family": gold_family,
            "change": change,
            "cur_len": len(out_text),
            "pred_len": pred_len,
            "gold_len": len(gold),
            "cur_bucket": cur_bucket,
            "pred_bucket": pred_bucket,
            "gold_bucket": gold_bucket,
            "len_change": len_change,
            "decl_n": decl_n,
            "decl_action": decl_action,
            "decl_change": decl_change,
        })

    # ---------------- 统计
    n = len(rows)
    ch = Counter(r["change"] for r in rows)
    lch = Counter(r["len_change"] for r in rows)
    dch = Counter(r["decl_change"] for r in rows)
    resolved = n - len(unknown)
    coverage = resolved / n * 100 if n else 0

    print("=" * 78)
    print(f"predict: {n} 条 output.md，判定器版本 v1（kind + 材料特征，不用 origin/gold）")
    print(f"覆盖率: {resolved}/{n} = {coverage:.1f}%   unknown: {len(unknown)}")
    for u in unknown:
        print(f"  unknown {u['id']}: {u['reason']}")
    print("规则命中分布: " + "  ".join(
        f"{k}={v}" for k, v in sorted(Counter(r["pred_rule"] for r in rows).items())))
    print("判定置信分布: " + "  ".join(
        f"{k}={v}" for k, v in sorted(Counter(r["pred_conf"] for r in rows).items())))
    print(f"判定体例 与 金标体例 一致: {agree}/{n} = {agree / n * 100:.1f}%"
          f"（不一致 {n - agree} 条）")
    mismatch = [r for r in rows if r["pred_style"] != r["gold_style"]]
    for r in mismatch:
        print(f"  不一致 {r['id']}: 判定={r['pred_style']} 金标={r['gold_style']}")
    print()
    print(f"首句维度: 会变好 {ch.get('会变好',0)} / 变坏 {ch.get('变坏',0)} / 不变 {ch.get('不变',0)}")
    print(f"篇幅维度(机械增减): 变好 {lch.get('变好',0)} / 变坏 {lch.get('变坏',0)} / 不变 {lch.get('不变',0)}")
    print(f"声明维度: 变好 {dch.get('变好',0)} / 变坏 {dch.get('变坏',0)} / 不变 {dch.get('不变',0)}"
          f"   移除括注 {sum(r['decl_action']=='移除' for r in rows)} 条，保留 "
          f"{sum(r['decl_action']=='保留' for r in rows)} 条")

    # 敏感度：若同时施加「体例篇幅带」（实测金标 min–max），篇幅维度会怎么变
    band = {}
    for s in STYLES:
        lens = [r["gold_len"] for r in rows if r["gold_style"] == s]
        if lens:
            band[s] = (min(lens), max(lens))
    band_ch = Counter()
    band_by_origin = {}
    for r in rows:
        lo, hi = band.get(r["pred_style"], (0, 10 ** 6))
        pl = min(max(r["pred_len"], lo), hi)
        d0 = abs(r["cur_len"] - r["gold_len"])
        d1 = abs(pl - r["gold_len"])
        k = "变好" if d1 < d0 else ("变坏" if d1 > d0 else "不变")
        band_ch[k] += 1
        band_by_origin.setdefault(r["origin"], Counter())[k] += 1
    print(f"篇幅维度(施加体例篇幅带后): 变好 {band_ch.get('变好',0)} / "
          f"变坏 {band_ch.get('变坏',0)} / 不变 {band_ch.get('不变',0)}")
    print("  带后变坏按 origin: " + "  ".join(
        f"{o}={band_by_origin[o].get('变坏',0)}" for o in ["daiyue", "decheng", "lixia", "chiping"]
        if o in band_by_origin))
    print("  体例篇幅带（实测金标 min–max）: " + "  ".join(
        f"{s}={band[s][0]}–{band[s][1]}" for s in STYLES if s in band))
    print()

    # 按体例汇总
    print("按体例汇总")
    print("| 体例 | 条数 | 会变好 | 变坏 | 不变 |")
    print("|---|---|---|---|---|")
    for s in STYLES:
        sub = [r for r in rows if r["pred_style"] == s]
        if not sub:
            continue
        c = Counter(r["change"] for r in sub)
        print(f"| {s} | {len(sub)} | {c.get('会变好',0)} | {c.get('变坏',0)} | {c.get('不变',0)} |")
    print()

    # 按 origin × 变更类别（三个维度）
    print("按 origin × 维度")
    print("| origin | 条数 | 首句会变好 | 首句变坏 | 首句不变 | 篇幅变好 | 篇幅变坏 | 篇幅不变 | 声明变好 | 声明不变 |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for o in ["daiyue", "decheng", "lixia", "chiping"]:
        sub = [r for r in rows if r["origin"] == o]
        if not sub:
            continue
        c0 = Counter(r["change"] for r in sub)
        c1 = Counter(r["len_change"] for r in sub)
        c2 = Counter(r["decl_change"] for r in sub)
        print(f"| {o} | {len(sub)} | {c0.get('会变好',0)} | {c0.get('变坏',0)} | {c0.get('不变',0)} | "
              f"{c1.get('变好',0)} | {c1.get('变坏',0)} | {c1.get('不变',0)} | "
              f"{c2.get('变好',0)} | {c2.get('不变',0)} |")
    print()

    # 现状首句族 vs 金标族（说明「不改」而非「改对」）
    aligned = [r for r in rows if r["cur_lead"] == r["gold_family"]]
    print(f"现状首句族与金标一致: {len(aligned)}/71")
    for o in ["daiyue", "decheng", "lixia", "chiping"]:
        sub = [r for r in rows if r["origin"] == o]
        a = [r for r in sub if r["cur_lead"] == r["gold_family"]]
        print(f"  {o}: {len(a)}/{len(sub)}")
    dy_mis = [r for r in rows if r["origin"] == "daiyue" and r["cur_lead"] != r["gold_family"]]
    if dy_mis:
        print("  岱岳存量错配（本次不动）: " + ", ".join(
            f"{r['id']}({r['cur_lead']} vs {r['gold_family']})" for r in dy_mis))
    print()

    # 岱岳 20/20 不变断言
    daiyue = [r for r in rows if r["origin"] == "daiyue"]
    dy_bad = [r for r in daiyue if r["change"] != "不变"]
    dy_literal_ok = 0
    for r in daiyue:
        det = next(x for x in rows if x["id"] == r["id"])
        # 字面级回归：确定体预测首句必须是现有首句的真前缀
        if r["pred_style"] == STYLE_HUIBAO and r["cur_first"].startswith(r["pred_open"]):
            dy_literal_ok += 1
    print(f"岱岳回归保护: 条数 {len(daiyue)}，判定不变 {len(daiyue) - len(dy_bad)}/{len(daiyue)}，"
          f"首句字面前缀一致 {dy_literal_ok}/{len(daiyue)}")
    if dy_bad:
        for r in dy_bad:
            print(f"  断言失败 {r['id']}: change={r['change']} pred={r['pred_style']} "
                  f"cur={r['cur_lead']} open={r['pred_open']}")
    assert_ok = (len(daiyue) == 20 and not dy_bad and dy_literal_ok == len(daiyue))
    print("岱岳 20/20 不变断言: " + ("PASS" if assert_ok else "FAIL"))
    print()

    # 逐条矩阵（markdown，供 STYLE-IMPACT-MATRIX.md 原样引用）
    print("| id | 当前首句特征 | 目标体例 | 预测类别 | 理由 |")
    print("|---|---|---|---|---|")
    for r in rows:
        cur_short = r["cur_first"].replace("|", "｜")
        short = RULE_SHORT.get(r["pred_rule"], r["pred_reason"])
        if r["change"] == "不变":
            reason = (f"{r['pred_rule']}·{short}；确定体拼装沿用 v4 同字面（kind={r['kind']}），"
                      f"首句族 {r['cur_lead']} 不动")
        else:
            reason = (f"{r['pred_rule']}·{short}；首句族 {r['cur_lead']}→{r['pred_family']}"
                      f"（金标族={r['gold_family']}）")
        print(f"| {r['id']} | {cur_short} | {r['pred_style']} | {r['change']} | {reason} |")
    print()
    print("篇幅/声明维度逐条（机械增减，正文不重排）")
    print("| id | 现字数 | 预测字数 | 金标字数 | 现桶 | 预测桶 | 金标桶 | 篇幅 | 声明 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['id']} | {r['cur_len']} | {r['pred_len']} | {r['gold_len']} | "
              f"{r['cur_bucket']} | {r['pred_bucket']} | {r['gold_bucket']} | "
              f"{r['len_change']} | {r['decl_action']}·{r['decl_change']} |")

    return 0 if assert_ok else 1


# ------------------------------------------------------------------ 自检（check）
def cmd_check(args):
    errors = []
    set_rows = load_set(args.set)
    idx = index_by_id(set_rows)
    labels = read_jsonl(args.labels)

    if len(labels) != 71:
        errors.append(f"标签条数 {len(labels)} != 71")
    if len(set_rows) != 71:
        errors.append(f"评测集条数 {len(set_rows)} != 71")

    lab_ids = [r["id"] for r in labels]
    if len(set(lab_ids)) != len(lab_ids):
        dup = [k for k, v in Counter(lab_ids).items() if v > 1]
        errors.append(f"重复 id: {dup}")
    missing = sorted(set(idx) - set(lab_ids))
    extra = sorted(set(lab_ids) - set(idx))
    if missing:
        errors.append(f"缺标签: {missing}")
    if extra:
        errors.append(f"多余标签: {extra}")

    for lab in labels:
        rid = lab["id"]
        row = idx.get(rid)
        if row is None:
            continue
        gold = row["expected"]["gold_answer"].strip()
        if lab.get("style") not in STYLES:
            errors.append(f"{rid}: style 非法 {lab.get('style')!r}")
        if lab.get("confidence") not in CONFIDENCES:
            errors.append(f"{rid}: confidence 非法 {lab.get('confidence')!r}")
        ev = lab.get("evidence") or {}
        for field in ("first_sentence", "structure", "length", "declaration", "accountability"):
            if field not in ev:
                errors.append(f"{rid}: evidence 缺 {field}")
        # 逐字段非空 + span 可复核
        for field in ("first_sentence", "structure"):
            blk = ev.get(field) or {}
            q = blk.get("quote")
            span = blk.get("span")
            if not q:
                errors.append(f"{rid}: evidence.{field}.quote 为空")
                continue
            if not (isinstance(span, list) and len(span) == 2):
                errors.append(f"{rid}: evidence.{field}.span 非法 {span!r}")
                continue
            s, e = span
            if not (0 <= s < e <= len(gold)):
                errors.append(f"{rid}: evidence.{field}.span 越界 {span}")
            elif gold[s:e] != q:
                errors.append(f"{rid}: evidence.{field}.quote 与金标 span 不符 "
                              f"gold[{s}:{e}]={gold[s:e]!r} quote={q!r}")
        for field in ("declaration", "accountability"):
            blk = ev.get(field) or {}
            q = blk.get("quote")
            if not q:
                errors.append(f"{rid}: evidence.{field}.quote 为空（无则填「无」）")
                continue
            if q == "无":
                if blk.get("span") is not None:
                    errors.append(f"{rid}: evidence.{field} 为「无」但 span 非 null")
                continue
            span = blk.get("span")
            if not (isinstance(span, list) and len(span) == 2):
                errors.append(f"{rid}: evidence.{field}.span 非法 {span!r}")
                continue
            s, e = span
            if not (0 <= s < e <= len(gold)) or gold[s:e] != q:
                errors.append(f"{rid}: evidence.{field}.quote 与 span 不符")
        # 篇幅
        ln = ev.get("length") or {}
        if ln.get("chars") != len(gold):
            errors.append(f"{rid}: length.chars={ln.get('chars')} 与金标字数 {len(gold)} 不符")
        if ln.get("bucket") != bucket_of(len(gold)):
            errors.append(f"{rid}: length.bucket={ln.get('bucket')} 与实测桶 {bucket_of(len(gold))} 不符")

    # 跨区县一致性：每个 origin 的体例必须单一，或偏差条必须带 note
    by_origin = OrderedDict()
    for lab in labels:
        row = idx.get(lab["id"])
        if row:
            by_origin.setdefault(row["origin"], []).append(lab)
    EXPECT = {"daiyue": {STYLE_HUIBAO, STYLE_LINGXUE}, "decheng": {STYLE_NARRATIVE},
              "lixia": {STYLE_INTERP}, "chiping": {STYLE_AGENDA}}
    for origin, labs in by_origin.items():
        allowed = EXPECT.get(origin, set(STYLES))
        for lab in labs:
            if lab["style"] not in allowed:
                errors.append(f"{lab['id']}: {origin} 出现意外体例 {lab['style']}")
    # 岱岳非确定体（3 条）必须有 note
    dy_non = []
    for lab in by_origin.get("daiyue", []):
        row = idx[lab["id"]]
        if not row["expected"]["gold_answer"].strip().startswith("会议确定"):
            dy_non.append(lab["id"])
            if not lab.get("note"):
                errors.append(f"{lab['id']}: 岱岳非确定体但缺 note 解释")
    if len(dy_non) != 3:
        errors.append(f"岱岳非确定体条数 {len(dy_non)} != 3: {dy_non}")
    # kind 错配必须有解释（审计 kind=领学 但体例=确定体）
    audit = {}
    ap = Path(args.audit)
    if ap.exists():
        for r in json.loads(ap.read_text("utf-8")):
            if r.get("id") and (r.get("kind") or "").strip():
                k = r["kind"].strip()
                audit[r["id"]] = "领学" if k in ("领学", "传达", "学习", "传达学习") else "汇报"
    mismatch = [lab["id"] for lab in labels
                if audit.get(lab["id"]) == "领学" and lab["style"] == STYLE_HUIBAO]
    for rid in mismatch:
        lab = next(x for x in labels if x["id"] == rid)
        if not lab.get("note"):
            errors.append(f"{rid}: kind=领学 且体例=确定体（错配）但缺 note")

    print("=" * 78)
    print(f"check: 标签 {len(labels)} 条，评测集 {len(set_rows)} 条")
    print(f"字段完整性 / evidence span 可复核 / 篇幅桶 / 跨区县一致性 / 边界条解释")
    print(f"岱岳非确定体 {len(dy_non)} 条: {dy_non}")
    print(f"kind↔体例错配 {len(mismatch)} 条: {mismatch}")
    if errors:
        print(f"ERRORS {len(errors)}:")
        for e in errors:
            print("  -", e)
        return 1
    print("OK")
    return 0


# ------------------------------------------------------------------ 入口
def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="S3 体例自适应探针（离线）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("labels", help="对金标逐条打体例标签")
    p1.add_argument("--set", default="s3-eval-set-v2.jsonl")
    p1.add_argument("--out", default="style-labels.jsonl")
    p1.add_argument("--audit", default="eval-audit.json")
    p1.set_defaults(func=cmd_labels)

    p2 = sub.add_parser("predict", help="判定器覆盖率 + 反事实预测 + 岱岳回归断言")
    p2.add_argument("--runs", default="runs/agent-s3-v4")
    p2.add_argument("--labels", default="style-labels.jsonl")
    p2.add_argument("--set", default="s3-eval-set-v2.jsonl")
    p2.add_argument("--audit", default="eval-audit.json")
    p2.set_defaults(func=cmd_predict)

    p3 = sub.add_parser("check", help="标签自检")
    p3.add_argument("--set", default="s3-eval-set-v2.jsonl")
    p3.add_argument("--labels", default="style-labels.jsonl")
    p3.add_argument("--audit", default="eval-audit.json")
    p3.set_defaults(func=cmd_check)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
