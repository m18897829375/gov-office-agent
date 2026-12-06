# -*- coding: utf-8 -*-
"""评分器 v4（新文件，不改 v1/v2/v3）：judge 三条漏报样本对应的新标签 + 编号剥离。

在 score_agent_eval_v3（别名归一 + r3 三口径 + r9/r10/low_traceability/no_selfcheck
+ GROUPS 动态纳入）基础上扩展，import 复用其全部函数；GROUPS 复制自 v3（a/b/c），
runs/agent-s3-v4 目录存在时动态纳入 d 组并补 diff_d_minus_c（含 D∩C 全交集口径）：

  1. semantic_misbind：从输出抽取「时限/频率词 + 修饰名词短语」对（时限词表沿用
     r10 的 DEADLINE 正则，另加每季度/每月等频率词与「X会同Y」机制短语），要求
     时限词词干与修饰对象在材料/金标 ±15 字窗口内共现（4-gram 任一命中即算
     共现）；无共现则列出 ["10月底×隐性债务", …] 或 ["安委会办会同司法局", …]。
  2. tense_flip：材料中含「已/截至目前/率达/达到」的完成态句子里的数字或
     ≥4 字关键短语，若出现在输出以「一要/二要…」开头的待办条目中，列出证据对。
  3. 编号剥离：r8/r10 统计前剥离行首条文编号（^[一二三四五六七八九十百]+要 与
     ^\d+要），消除 dc-0007「20要」污染；r8_num_traceable_raw / r10 旧值留档。
  4. accountability_fail：r3_answerable_n>0 且 r3_answerable_recall==0。
  5. transcribe_suspect：len_ratio>3 且输出 actions 条数 ≥ 材料并列条目录数
     （（一）（二）…/一要…/1. 2. 等计）的 80%。

产物：agent-score-v5.jsonl / agent-score-v5-summary.json
"""
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent

import score_agent_eval as base  # noqa: E402
import score_agent_eval_v2 as v2  # noqa: E402
import score_agent_eval_v3 as v3  # noqa: E402

GROUPS = dict(v3.GROUPS)  # v3 已动态纳入 a/b/c；复制以免污染 v3 模块
# D 组（agent-s3-v4 运行器）目录存在才纳入，逻辑同 v3 对 C 组的动态纳入
if (DIR / "runs" / "agent-s3-v4").is_dir():
    GROUPS["d"] = DIR / "runs" / "agent-s3-v4"

# ---------------------------------------------------------------- 编号剥离
# 行首条文编号：「一要…」「十五要…」「20要…」。剥离后才做 r8/r10/misbind 统计。
ITEM_PREFIX = re.compile(r"(?m)^[ \t]*(?:[一二三四五六七八九十百]{1,4}|\d{1,3})要")
# 输出待办条目行（剥离前判定，用于 tense_flip 与 actions 计数）
TODO_LINE = re.compile(r"(?m)^[ \t]*(?:[一二三四五六七八九十百]{1,4}|\d{1,3})要")


def strip_item_prefixes(text: str):
    """剥离行首条文编号，返回 (剥离后文本, 剥离条数)。"""
    return ITEM_PREFIX.subn("", text)


# ---------------------------------------------------------------- semantic_misbind
# 频率词：DEADLINE 不覆盖的周期性时限（dc-0025「每季度通报一次」漏报）
FREQ = re.compile(r"(每季度|每半年|每月|每周|每年)")

# 时限后引导动词（剥掉才拿得到名词性修饰对象；长词优先）
LEAD_VERBS = sorted(
    ("完成,形成,确保,推动,推进,开展,实现,达到,做好,抓好,落实,报送,提交,印发,"
     "制定,出台,组织,取得,加强,加快,促进,保障,杜绝,避免,进行,上报,公布,通报,"
     "召开,建立,健全,完善,力争,争取,依法,全面,持续,及时,认真,严格,深入,扎实,"
     "科学,施行").split(",") + list("于在将对把向按各起从由"),
    key=len, reverse=True)
# 修饰对象尾部的谓语/功能性残字（剥掉后取核心名词；长词优先）
TRAIL_VERBS = sorted(
    ("梳理分析,分析,梳理,研究,工作,情况,落实,推进,建设,改造,提升,整治,服务,"
     "管理,发展,到位,达标,行动,活动,任务").split(","),
    key=len, reverse=True)

_QSTRIP = str.maketrans("", "", " \t\r\n‘’“”\"'·")
_CUT = r"[，。；、：；（）()《》\s]"
_BEFORE_TAIL = "于在自从到至由按将把被并"


def _flat(s: str) -> str:
    return s.translate(_QSTRIP)


# before 侧兜底片段里的泛化残词，直接弃用（避免「年底×单位」类误报）
_PHRASE_STOP = {"单位", "部门", "镇街", "各县市区", "有关部门", "工作", "同志"}


def _clean_phrase(seg: str, before: bool = False) -> str:
    """把时限前/后的片段清洗成名词性修饰对象；剥空则返回 ''（该对跳过）。"""
    if before:
        seg = re.split(_CUT, seg)[-1]
        seg = seg[-16:]
        seg = _flat(seg)
        while seg and seg[-1] in _BEFORE_TAIL:
            seg = seg[:-1]
        changed = True
        while changed and seg:
            changed = False
            for v in LEAD_VERBS:
                if seg.startswith(v):
                    seg = seg[len(v):]
                    changed = True
    else:
        seg = re.split(_CUT, seg)[0]
        seg = seg[:16]
        changed = True
        while changed and seg:
            changed = False
            for v in LEAD_VERBS:
                if seg.startswith(v):
                    seg = seg[len(v):]
                    changed = True
        m = re.search(r"\d", seg)  # 数字截断（「…物流园等19个项目」→「…物流园等」）
        if m:
            seg = seg[:m.start()]
        seg = _flat(seg)
    changed = True
    while changed and seg:
        changed = False
        for v in TRAIL_VERBS:
            if seg.endswith(v):
                seg = seg[:-len(v)]
                changed = True
    seg = seg.strip("等的和与及")
    if seg in _PHRASE_STOP:
        return ""
    return seg


def _grams(p: str) -> set:
    if len(p) < 2:
        return set()
    if len(p) <= 4:
        return {p}
    return {p[i:i + 4] for i in range(len(p) - 3)}


def _cooccur(stem: str, grams: set, texts, win: int = 15) -> bool:
    """词干在文本任一出现的 ±win 字窗口内含任一 gram 即算共现。"""
    for t in texts:
        f = _flat(t)
        i = f.find(stem)
        while i >= 0:
            w = f[max(0, i - win): i + len(stem) + win]
            if any(g in w for g in grams):
                return True
            i = f.find(stem, i + 1)
    return False


def _norm_side(s: str) -> str:
    s = v3._canon(s)
    while s and s[0] in "市区县镇":
        s = s[1:]
    return s


_GENERIC_SIDE = re.compile(r"(有关部门|相关部门|各部门|各单位|各镇街)")


def semantic_misbinds(out_stripped: str, material: str, gold: str) -> list:
    """时限/频率词×修饰对象、会同×机制短语的材料共现校验。"""
    hits, seen = [], set()

    # ---- a) 时限/频率词 × 修饰对象
    for m in list(v3.DEADLINE.finditer(out_stripped)) + list(FREQ.finditer(out_stripped)):
        tok = _flat(m.group(0))
        stem = tok[:-1] if tok.endswith("前") else tok
        if not stem:
            continue
        obj = _clean_phrase(out_stripped[m.end():m.end() + 20])
        if len(obj) < 2:
            # after 侧无对象时 before 兜底（要求 ≥3 字，防「年底×单位」类误报）
            obj = _clean_phrase(out_stripped[max(0, m.start() - 16):m.start()], before=True)
            if len(obj) < 3:
                continue  # 无修饰对象（如「自…起施行」），不成对
        core = obj[-4:] if len(obj) >= 4 else obj
        if not _cooccur(stem, _grams(obj), (material, gold)):
            key = f"{stem}×{core}"
            if key not in seen:
                seen.add(key)
                hits.append(key)

    # ---- b) 「X会同Y」机制短语：两侧归一后须在材料/金标中同现于会同两侧 ±20 字
    c_mat, c_gold = _flat(v3._canon(material)), _flat(v3._canon(gold))
    for m in re.finditer(r"会同", out_stripped):
        left = re.split(_CUT, out_stripped[max(0, m.start() - 14):m.start()])[-1][-10:]
        left = re.sub(r"^(?:由|请|责成|组织|安排)", "", left)
        right = re.split(_CUT, out_stripped[m.end():m.end() + 14])[0]
        right = re.split(r"(?:对|就|开展|进行|组织|共同|实施|做好|抓好|研究|推进|落实)",
                         right)[0][:10]
        ln, rn = _norm_side(left), _norm_side(right)
        if len(ln) < 2 or len(rn) < 2:
            continue
        if _GENERIC_SIDE.search(left) or _GENERIC_SIDE.search(right):
            continue  # 「会同有关部门」类泛化指称不算机制编造
        bound = False
        for t in (c_mat, c_gold):
            i = t.find("会同")
            while i >= 0:
                if ln in t[max(0, i - 20):i] and rn in t[i + 2:i + 22]:
                    bound = True
                    break
                i = t.find("会同", i + 1)
            if bound:
                break
        if not bound:
            key = f"{ln}会同{rn}"
            if key not in seen:
                seen.add(key)
                hits.append(key)
    return hits


# ---------------------------------------------------------------- tense_flip
TENSE_TRIG = re.compile(r"(已|截至目前|率达|达到)")
_SENT_SPLIT = re.compile(r"[。；;！？!?\n]")


def tense_flips(out: str, material: str, max_items: int = 12) -> list:
    """材料完成态句子的数字/≥4字短语出现在输出待办条目 → 证据对。"""
    todos = [ln.strip() for ln in out.splitlines() if TODO_LINE.match(ln)]
    if not todos:
        return []
    evid, seen = [], set()
    for sent in _SENT_SPLIT.split(material):
        sent = sent.strip()
        if len(sent) < 6 or not TENSE_TRIG.search(sent):
            continue
        nums = {n for n in base.NUM.findall(sent) if len(n) >= 2}
        for ln in todos:
            # 关键短语：最长公共子串块（去首尾标点，≥4 个汉字）
            blocks = [b for b in SequenceMatcher(None, sent, ln).get_matching_blocks()
                      if b.size >= 4]
            shared = []
            for b in blocks:
                blk = sent[b.a:b.a + b.size].strip("，。；、：、“”\"'（）()《》 \t")
                if len(re.findall(r"[一-龥]", blk)) >= 4:
                    shared.append(blk)
            hit_nums = sorted(n for n in nums if n in ln)
            for sh in shared:
                k = ("p", sh, ln)
                if k not in seen:
                    seen.add(k)
                    evid.append({"type": "phrase", "shared": sh,
                                 "material": sent[:80], "output": ln[:80]})
            if hit_nums:
                k = ("n", ",".join(hit_nums), ln)
                if k not in seen:
                    seen.add(k)
                    evid.append({"type": "number", "shared": hit_nums,
                                 "material": sent[:80], "output": ln[:80]})
    return evid[:max_items]


# ---------------------------------------------------------------- 并列条目计数
def count_actions(out: str) -> int:
    """输出 actions 条数：行首 X要 条目 + （一）式条目。"""
    n = len(TODO_LINE.findall(out))
    n += len(re.findall(r"(?m)^[ \t]*（[一二三四五六七八九十百]{1,3}）", out))
    return n


_CN_DIGIT = {c: i + 1 for i, c in enumerate("一二三四五六七八九")}


def _cn2int(s: str):
    """中文序号 → int（一..九十九）；无法解析返回 None。"""
    if not s:
        return None
    if "十" in s:
        a, _, b = s.partition("十")
        tens = _CN_DIGIT.get(a, 1) if a else 1
        if b and b not in _CN_DIGIT:
            return None
        return tens * 10 + _CN_DIGIT.get(b, 0)
    if set(s) <= set("一二三四五六七八九") and len(s) == 1:
        return _CN_DIGIT[s]
    return None


def _longest_run(nums: list) -> int:
    """最长连续 +1 编号段长度（重复/重启动的段不累加，防附件表格重复计）。"""
    best = cur = 0
    prev = None
    for n in nums:
        if n is None:
            continue
        cur = cur + 1 if prev is not None and n == prev + 1 else 1
        best = max(best, cur)
        prev = n
    return best


def count_material_items(material: str) -> int:
    """材料中并列条目录数：取「（一）（二）… / 行首 一要… / 行首 1. 2. …」三种
    编号体系各自最长连续编号段的最大值（附件表格重复出现同一清单不会重复计）。"""
    paren = [_cn2int(x) for x in re.findall(r"（([一二三四五六七八九十]{1,3})）", material)]
    yao, digit = [], []
    for line in material.splitlines():
        m = re.match(r"^\s*([一二三四五六七八九十]{1,3})要", line)
        if m:
            yao.append(_cn2int(m.group(1)))
            continue
        m = re.match(r"^\s*(\d{1,2})[.、]", line)
        if m:
            digit.append(int(m.group(1)))
    return max(_longest_run(paren), _longest_run(yao), _longest_run(digit))


# ---------------------------------------------------------------- 单条评分
def score_one_v4(out: str, gold: str, material: str) -> dict:
    s = v3.score_one_v3(out, gold, material)  # v3 口径（r1..r10、三口径、旧标签）
    s["r8_num_traceable_raw"] = s["r8_num_traceable"]
    s["r10_deadline_ghost_raw"] = list(s["r10_deadline_ghost"])

    stripped, n_stripped = strip_item_prefixes(out)
    s["item_prefix_stripped"] = n_stripped
    if stripped != out:
        # r8 重算（剥离后）：行首「20要」等编号不再污染数字溯源
        o_num = base.NUM.findall(stripped)
        src = set(base.NUM.findall(material)) | set(base.NUM.findall(gold))
        num_ok = sum(1 for n in o_num if n in src) / len(o_num) if o_num else 1.0
        s["r8_num_traceable"] = round(num_ok, 3)
        # r10 重算（剥离后）
        s["r10_deadline_ghost"] = v3.deadline_ghosts(stripped, material, gold)
    s["low_traceability"] = bool(s["r8_num_traceable"] is not None
                                 and s["r8_num_traceable"] < 0.8)

    # ---- v4 新标签
    s["semantic_misbind"] = semantic_misbinds(stripped, material, gold)
    s["tense_flip"] = tense_flips(out, material)
    s["accountability_fail"] = bool(s["r3_answerable_n"] > 0
                                    and s["r3_answerable_recall"] == 0)
    mat_items = count_material_items(material)
    s["transcribe_suspect"] = bool(
        s["len_ratio"] is not None and s["len_ratio"] > 3
        and mat_items > 0 and count_actions(out) >= 0.8 * mat_items)
    return s


# ---------------------------------------------------------------- 汇总
NEW_LABEL_FIELDS = ("semantic_misbind", "tense_flip",
                    "accountability_fail", "transcribe_suspect")
NEW_METRIC_KEYS = v3.NEW_METRIC_KEYS + [f + "_items" for f in NEW_LABEL_FIELDS]


def group_stats_v4(rows: list) -> dict:
    st = v3.group_stats_v3(rows)
    if not rows:
        return st
    for fld in NEW_LABEL_FIELDS:
        st[fld + "_items"] = sum(1 for r in rows if r[fld])
        st[fld + "_ids"] = sorted(r["id"] for r in rows if r[fld])
    st["r8_num_traceable_raw_mean"] = v2.mean_of(rows, "r8_num_traceable_raw")
    return st


def diff_v4(a: dict, b: dict) -> dict:
    d = v3.diff_v3(a, b)
    for k in NEW_METRIC_KEYS:
        if k in d:
            continue
        va, vb = a.get(k), b.get(k)
        d[k] = round(vb - va, 3) if isinstance(va, (int, float)) and isinstance(vb, (int, float)) else None
    return d


def selftest() -> None:
    v3.selftest()
    # 编号剥离
    txt = "一要抓好落实。\n20要根据景区承载能力制定计划，24小时值班。\n（材料未载明：无）"
    st, n = strip_item_prefixes(txt)
    assert n == 2 and "20要" not in st and "一要" not in st, (st, n)
    assert "24小时" in st
    # dc-0028 型：时限错绑必命中，正绑不命中
    mat = "做好存量隐性债务梳理分析，有力化解债务。10月底拿出明年“两新”“两重”项目清单。"
    out = "五要10月底前完成存量隐性债务梳理分析。\n六要10月底前形成明年“两新”“两重”项目清单。"
    st, _ = strip_item_prefixes(out)
    mb = semantic_misbinds(st, mat, "")
    assert "10月底×隐性债务" in mb, mb
    assert not any("项目清单" in x or "两新" in x for x in mb), mb
    # dc-0025 型：会同机制无材料共现
    mat2 = "区安委会下设办公室，设在应急管理局。区司法局负责备案审查。会同有关部门制定规划。"
    out2 = "五要区安委会办公室会同区司法局对《规定》实施情况开展合法性审查。"
    st2, _ = strip_item_prefixes(out2)
    mb2 = semantic_misbinds(st2, mat2, "")
    assert any("会同" in x and "司法局" in x for x in mb2), mb2
    # real-0001 型：完成态改写为待办
    mat3 = "已审结案件中无被上级复议机关纠错情形。全区26个重点执法单位法律顾问配备率达100%。"
    out3 = "一要确保无上级纠错情形。\n二要重点执法单位法律顾问配备率达100%。"
    tf = tense_flips(out3, mat3)
    assert any("纠错情形" in (e["shared"] if isinstance(e["shared"], str) else "") for e in tf), tf
    assert any("配备率达100%" in (e["shared"] if isinstance(e["shared"], str) else "") for e in tf), tf
    # accountability / transcribe
    assert count_actions("一要a。\n二要b。\n20要c。") == 3
    assert count_material_items("（一）甲；（二）乙。\n1.丙\n2.丁") == 2
    # 附件表格重复同一清单不重复计（dc-0024 型：1.–15. 正表 + 附件表内散碎 1.）
    dup = "\n".join(f"{i}.项目{i}内容。" for i in range(1, 16)) + \
        "\n附件表格\n1.子项甲\n1.子项乙\n1.2纳入"
    assert count_material_items(dup) == 15, count_material_items(dup)
    # 「自…起施行」无修饰对象，不成对不误报
    mb3 = semantic_misbinds("四要严格执行规定，自2024年11月22日起施行。",
                            "本规定自2024年11月22日起实施。", "")
    assert not any("施行" in x for x in mb3), mb3
    print("[selftest] v4 新标签 5 组断言全部通过")


# ---------------------------------------------------------------- 主流程
def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--items-file", default="s3-eval-set-v2.jsonl")
    ap.add_argument("--out-prefix", default="agent-score-v5")
    a = ap.parse_args()
    selftest()

    src = DIR / a.items_file
    items = {i["id"]: i for i in
             (json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip())}

    audit_file = DIR / "eval-audit.json"
    bad_ids = []
    if audit_file.exists():
        audit = json.loads(audit_file.read_text("utf-8"))
        entries = audit.values() if isinstance(audit, dict) else audit
        bad_ids = [e["id"] for e in entries if e.get("bad")]

    rows = []
    for pid, it in sorted(items.items()):
        gold = it["expected"]["gold_answer"]
        material = it["input"]["documents"][0]["text"]
        for g, root in GROUPS.items():
            d = root / pid
            if not (d / "output.md").exists():
                continue
            out = (d / "output.md").read_text("utf-8").strip()
            meta = json.loads((d / "meta.json").read_text("utf-8")) \
                if (d / "meta.json").exists() else {}
            s = score_one_v4(out, gold, material)
            final_chars = meta.get("final_chars")
            if final_chars is None:
                final_chars = len(out)
            s.update(id=pid, group=g,
                     run_class=meta.get("run_class"),
                     steps=meta.get("steps"), checks=meta.get("checks"),
                     elapsed_s=meta.get("elapsed_s"),
                     dedup_hits=meta.get("dedup_hits"),
                     gate_blocked_count=meta.get("gate_blocked_count"),
                     force_delivered=meta.get("force_delivered"),
                     final_chars=final_chars,
                     # no_selfcheck 适用于带自检机制的 B/C/D 组运行器（A 组恒 False）
                     no_selfcheck=bool(g in ("b", "c", "d") and (meta.get("checks") or 0) == 0
                                       and final_chars > 0),
                     difficulty=it.get("difficulty", "unknown"),
                     origin=it.get("origin", "daiyue"))
            rows.append(s)

    (DIR / f"{a.out_prefix}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    rows_a = [r for r in rows if r["group"] == "a"]
    rows_b = [r for r in rows if r["group"] == "b"]
    rows_c = [r for r in rows if r["group"] == "c"]
    rows_d = [r for r in rows if r["group"] == "d"]

    def with_sensitivity(rs: list) -> dict:
        clean = [r for r in rs if r["id"] not in bad_ids]
        return {"all": group_stats_v4(rs), "excl_bad": group_stats_v4(clean)}

    sum_a, sum_b = with_sensitivity(rows_a), with_sensitivity(rows_b)
    sum_c = with_sensitivity(rows_c) if "c" in GROUPS else None
    sum_d = with_sensitivity(rows_d) if "d" in GROUPS else None
    summary = {
        "items_file": a.items_file,
        "scorer": "score_agent_eval_v4.py（v3 口径 + 编号剥离 + semantic_misbind/"
                  "tense_flip/accountability_fail/transcribe_suspect）",
        "groups": {g: str(p) for g, p in GROUPS.items()},
        "bad_ids": bad_ids,
        "percentile_note": "p50/p95 为线性插值分位数（(n-1)*q 定位，numpy 'linear' 口径）",
        "r9_note": "r9 的「姓名（职务）」按括号前 2–4 个汉字抓人名，极端语序下可能卷入虚字"
                   "（如「由张三」），靠停用词过滤，精度不保证 100%（lead 已裁决接受）",
        "r10_note": "r10 时限含 XXXX年X月X日前 / X月X日前 / X月底前 / 年底前 / \\d+年内 / 年内等，"
                    "按字面在材料与金标中查无依据即列出；v4 起先剥离行首条文编号再统计",
        "v4_notes": {
            "strip_note": "r8/r10 统计前剥离行首条文编号（^[一二三四五六七八九十百]+要 / ^\\d+要），"
                          "原始值留档于 r8_num_traceable_raw / r10_deadline_ghost_raw",
            "semantic_misbind": "时限(DEADLINE+每X频率词)×修饰对象：词干与对象任一4-gram须在"
                                "材料/金标 ±15 字窗口共现；「X会同Y」两侧归一后须在会同 ±20 字内同现",
            "tense_flip": "材料含 已/截至目前/率达/达到 的完成态句子，其 ≥4 字公共子串或 ≥2 位数字"
                          "出现在输出 X要 待办条目即列出证据对（每行最多 12 条）",
            "accountability_fail": "r3_answerable_n>0 且 r3_answerable_recall==0",
            "transcribe_suspect": "len_ratio>3 且输出 actions ≥ 材料并列条目数（（一）/一要/1. 等计）80%",
        },
        "a": sum_a, "b": sum_b,
        "diff_b_minus_a": {"all": diff_v4(sum_a["all"], sum_b["all"]),
                           "excl_bad": diff_v4(sum_a["excl_bad"], sum_b["excl_bad"])},
        "slices": {"by_origin": {g: v2.slice_stats(rs, "origin")
                                 for g, rs in (("a", rows_a), ("b", rows_b),
                                               ("c", rows_c), ("d", rows_d)) if rs},
                   "by_difficulty": {g: v2.slice_stats(rs, "difficulty")
                                     for g, rs in (("a", rows_a), ("b", rows_b),
                                                   ("c", rows_c), ("d", rows_d)) if rs}},
    }
    if sum_c is not None:
        summary["c"] = sum_c
        summary["diff_c_minus_b"] = {"all": diff_v4(sum_b["all"], sum_c["all"]),
                                     "excl_bad": diff_v4(sum_b["excl_bad"], sum_c["excl_bad"])}
        common = sorted({r["id"] for r in rows_b} & {r["id"] for r in rows_c})
        cb = with_sensitivity([r for r in rows_b if r["id"] in common])
        cc = with_sensitivity([r for r in rows_c if r["id"] in common])
        summary["diff_c_minus_b_common_ids"] = {
            "n": len(common), "ids": common,
            "note": "仅在 C∩B 交集条目上重算两组统计后取差，避免 C 组选题偏差",
            "all": diff_v4(cb["all"], cc["all"]),
            "excl_bad": diff_v4(cb["excl_bad"], cc["excl_bad"]),
        }
    if sum_d is not None:
        summary["d"] = sum_d
        if sum_c is not None:
            summary["diff_d_minus_c"] = {"all": diff_v4(sum_c["all"], sum_d["all"]),
                                         "excl_bad": diff_v4(sum_c["excl_bad"], sum_d["excl_bad"])}
            # 同题对比：只在 D∩C 交集 id 上算差值，剔除选题偏差（同 C∩B 口径）
            common = sorted({r["id"] for r in rows_c} & {r["id"] for r in rows_d})
            cc = with_sensitivity([r for r in rows_c if r["id"] in common])
            cd = with_sensitivity([r for r in rows_d if r["id"] in common])
            summary["diff_d_minus_c_common_ids"] = {
                "n": len(common), "ids": common,
                "note": "仅在 D∩C 交集条目上重算两组统计后取差，避免 D 组选题偏差",
                "all": diff_v4(cc["all"], cd["all"]),
                "excl_bad": diff_v4(cc["excl_bad"], cd["excl_bad"]),
            }
    (DIR / f"{a.out_prefix}-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- 逐条表 ----------
    print(f"\n{'id':<14}{'组':>3}{'步':>3}{'字':>6}{'R1':>4}{'R3L':>6}{'R3A':>6}"
          f"{'不可答':>5}{'重合':>7}{'R8':>6}{'R8原':>6}{'误绑':>5}{'时态':>5}"
          f"{'问责':>5}{'全录':>5}{'低溯':>5}")
    for r in rows:
        fmt = lambda x: f"{x:>6.2f}" if x is not None else f"{'-':>6}"  # noqa: E731
        print(f"{r['id']:<14}{r['group']:>3}{r['steps'] or 0:>3}{r['out_chars']:>6}"
              f"{'Y' if r['r1_decision'] else 'N':>4}{fmt(r['r3_org_recall'])}{fmt(r['r3_answerable_recall'])}"
              f"{r['r3_unanswerable']:>5}{r['r7_gold_coverage']:>7.3f}{fmt(r['r8_num_traceable'])}"
              f"{fmt(r['r8_num_traceable_raw'])}"
              f"{len(r['semantic_misbind']):>5}{len(r['tense_flip']):>5}"
              f"{'Y' if r['accountability_fail'] else '':>5}"
              f"{'Y' if r['transcribe_suspect'] else '':>5}"
              f"{'Y' if r['low_traceability'] else '':>5}")

    # ---------- 汇总 ----------
    print("\n===== 汇总（含 bad）=====")
    blk = {"a": sum_a["all"], "b": sum_b["all"],
           "diff_b_minus_a": summary["diff_b_minus_a"]["all"]}
    if sum_c is not None:
        blk["c"] = sum_c["all"]
        blk["diff_c_minus_b"] = summary["diff_c_minus_b"]["all"]
    if sum_d is not None:
        blk["d"] = sum_d["all"]
        if "diff_d_minus_c" in summary:
            blk["diff_d_minus_c"] = summary["diff_d_minus_c"]["all"]
            blk["diff_d_minus_c_common_ids"] = summary["diff_d_minus_c_common_ids"]
    print(json.dumps(blk, ensure_ascii=False, indent=2))

    # ---------- 验证点（judge 三条漏报 + 编号剥离 + 问责/全录 + 旧指标无漂移） ----------
    print("\n===== 验证点 =====")
    def row(pid, g):
        return next((r for r in rows if r["id"] == pid and r["group"] == g), None)

    for g in GROUPS:
        r = row("s3-dc-0028", g)
        if r:
            print(f"1) s3-dc-0028({g.upper()}) semantic_misbind={r['semantic_misbind']}")
    for g in GROUPS:
        r = row("s3-dc-0025", g)
        if r:
            print(f"2) s3-dc-0025({g.upper()}) semantic_misbind={r['semantic_misbind']}")
    for g in GROUPS:
        r = row("s3-real-0001", g)
        if r:
            sh = [e["shared"] for e in r["tense_flip"]]
            print(f"3) s3-real-0001({g.upper()}) tense_flip {len(r['tense_flip'])} 条 shared={sh}")
    r = row("s3-dc-0007", "c")  # dc-0007 行首编号污染案固定在 C 组
    if r:
        print(f"4) s3-dc-0007(C) r8: {r['r8_num_traceable_raw']} -> {r['r8_num_traceable']}  "
              f"low_traceability: True -> {r['low_traceability']}  "
              f"剥离编号 {r['item_prefix_stripped']} 个")
    # 问责/全录验证：优先 d 组（最新成稿），无则回退 c 组
    g5 = next((g for g in ("d", "c") if g in GROUPS and row("s3-dc-0024", g)), None)
    r = row("s3-dc-0024", g5) if g5 else None
    if r:
        out5 = (GROUPS[g5] / "s3-dc-0024" / "output.md").read_text("utf-8").strip()
        print(f"5) s3-dc-0024({g5.upper()}) accountability_fail={r['accountability_fail']}  "
              f"transcribe_suspect={r['transcribe_suspect']}  "
              f"len_ratio={r['len_ratio']}  actions={count_actions(out5)}")

    # ---------- 与 v4(v3 评分器) 汇总对照：旧指标无漂移 ----------
    old_file = DIR / "agent-score-v4-summary.json"
    if old_file.exists():
        old = json.loads(old_file.read_text("utf-8"))
        print("\n===== 与 agent-score-v4-summary.json 对照（all 口径）=====")
        stable = ["r1_decision_rate", "r3_org_recall_mean", "r3_legacy_mean",
                  "r3_answerable_recall_mean", "r3_answerable_items",
                  "r3_unanswerable_items", "r3_unanswerable_orgs",
                  "ghost_items", "ghost_total", "generic_loss_items",
                  "r9_person_ghost_items", "r10_deadline_ghost_items",
                  "r7_gold_coverage_mean", "r4_person_recall_mean",
                  "items_cover_rate", "empty_outputs"]
        drift_ok = True
        for g, new in (("a", sum_a), ("b", sum_b), ("c", sum_c)):
            if new is None or g not in old:
                continue
            diffs = []
            for k in stable:
                ov, nv = old[g]["all"].get(k), new["all"].get(k)
                if ov != nv:
                    diffs.append((k, ov, nv))
                    drift_ok = False
            print(f"-- 组 {g}: {'旧指标全部一致' if not diffs else diffs}")
            for k in ("r8_num_traceable_mean", "low_traceability_items"):
                ov, nv = old[g]["all"].get(k), new["all"].get(k)
                if ov != nv:
                    print(f"   [编号剥离合理变化] {k}: v4={ov} -> v5={nv}")
        print(f"旧指标无漂移: {'PASS' if drift_ok else 'FAIL'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
