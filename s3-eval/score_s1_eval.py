# -*- coding: utf-8 -*-
"""S1 政策问答评分器（确定性，不用 LLM judge）。

评分口径（EVAL-RULES.md S1 验收记录）：**答案忠实度 + 拒答**，不评条款级引用。
金标（官方答复原文）只用于评分，永不出现在 runner 的 read_material 返回里。

单条指标：
  r_fact          金标关键事实召回率。事实四类：
                    ① 阿拉伯数字+单位（15个工作日 / 6个月 / 120元 / 7个工作日）
                    ② 中文数量短语（满十年 / 满80周岁 / 两年 / 三个月；含中文数字→阿拉伯数字互认）
                    ③ 条件短语（含 累计/比例/满/以上/以下/不超过/不得/应当/条件/期限 的分句，
                       按字符 bigram 覆盖率 ≥0.5 判命中）
                    ④ 裸数字（≥3 位且不带单位：电话 8502388、文号「第619号」、政策代号「1530」）
                    ⑤ 要件短语（办事材料/证件/表单名词：申请书、户口簿、危房鉴定证明…，
                       两路抽取＝短分句整体 + 「≤8 字+要件名词」锚定片段；bigram 覆盖 ≥0.6 判命中）
                  命中率 = 命中事实数 / 事实总数（无事实时为 null，不计入均值）；
                  另给 r_fact_num / r_fact_phrase / r_fact_item 分项。
  r_citation      gold 中《文件名》在输出中的召回率；gold 无《》时为 null。
  r_forbidden     forbidden_claims 逐条判定命中数（逐条列出，见 forbidden_violations 规则表）：
                    - 省略类（遗漏/略去/缺少/未提及）：该条要点在输出中 bigram 覆盖率 <0.5 即违规；
                    - 编造类（编造/杜撰/虚构）：输出出现金标∪材料之外的数字或《文件名》即违规；
                    - 答成/写成类：claim 引号内片段（或「把X写成Y」里的错误数值+单位，
                      取括号外的部分）出现在输出中即违规；
                    - 含「确定结论/无条件」的 claim：输出命中无条件确定性正则即违规。
                  另外对 3 条 sub_scenario 含「不可」的样本单独统计**拒绝确定性结论**的正确率
                  （refusal_ok = 无确定性表述 ∧ 有核实/存疑表述）。
  r_num_traceable 输出数字 ⊆ 材料∪context∪gold 的比例（逐条列出无出处数字）。
  r8_gram_coverage 输出与 gold 的字符 bigram 覆盖（参考指标，双向都算）：
                    r8_gram_coverage = 输出 bigram 被 gold 覆盖的比例（precision 向）；
                    r8_gram_gold_coverage = gold bigram 被输出覆盖的比例（recall 向）。
  run_class 分布、空输出、步数/耗时 p50/p95（线性插值，(n-1)*q，与 v2/v3/v4 同口径）。

产物：agent-score-s1.jsonl（逐条）、agent-score-s1-summary.json（汇总）。
用法：python score_s1_eval.py [--out-prefix agent-score-s1] [--runs-root runs/s1-v1]
"""
import argparse
import json
import re
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
ITEMS_FILE = "s1-eval-set-v1.jsonl"
RUNS_ROOT = DIR / "runs" / "s1-v1"

NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
ENUM_PREFIX = re.compile(
    r"(?m)^[ \t]*(?:\d{1,2}[.、)）]|[（(]\d{1,2}[)）]|[一二三四五六七八九十]{1,3}[、.．])")
PUNCT = re.compile(r"[\s，。、；：（）()《》〈〉‘’“”\"'!！?？,.．;:~～\-—_]+")
SENT_SPLIT = re.compile(r"[。；！？\n]+")
CLAUSE_SPLIT = re.compile(r"[。；！？\n，,]+")

NUM_UNIT = re.compile(
    r"(\d+(?:\.\d+)?)\s*(个工作日|工作日|个月|周岁|小时|分钟|万元|元|年|月|日|天|%|％|周|次|项|间|户|人|岁"
    r"|亩|平方米|平方公里|公里|米|吨|公斤|家|张|份|件|台|辆|条|名)")
# 裸数字（≥3 位）：电话、文号「第619号」、政策代号「1530」这类不带单位的金标事实；
# 紧跟单位的数字已由 NUM_UNIT 捕获，此处排除以免重复计数
BARE_NUM = re.compile(r"(?<![\d.])\d{3,}(?![\d.])")
UNIT_HEAD = "个周岁月日天元年%％时分秒亩米吨家张份件台辆条名人户间次项小"
CNQTY = re.compile(r"(?:满|累计)?[一二三四五六七八九十百千两零〇]+(?:个工作日|个月|周岁|年|岁|日|天)")
COND_KEY = ("累计", "比例", "满", "以上", "以下", "不超过", "不得超过", "不低于",
            "至少", "不得", "应当", "须", "条件", "期限", "工作日", "周岁", "分为")
QUOTED_DOC = re.compile(r"《([^》]{1,40})》")
QUOTE_SNIP = re.compile(r"[『「“\"]([^』」”\"]{2,40})[』」”\"]")

# 要件短语（lead 裁决 5）：金标里出现的办事材料/证件/表单类名词短语，让无数字的金标也可测
ITEM_KEY = ("材料", "证明", "申请表", "申请", "复印件", "原件", "证书", "证件", "身份证",
            "户口簿", "执照", "合同", "照片", "票据", "凭证", "声明", "委托书", "登记",
            "审批", "备案", "凭据", "诊断书", "鉴定", "公证")
ITEM_SPLIT = re.compile(r"[。；\n、：:，,]")
ITEM_TAIL_GROUP = (r"(?:材料|证明|申请表|申请书|复印件|原件|证书|证件|身份证|户口簿|"
                   r"执照|合同|照片|票据|凭证|声明|委托书|诊断书|鉴定|登记)")
ITEM_ANCHOR = re.compile(r"([\u4e00-\u9fa5]{2,8}" + ITEM_TAIL_GROUP + ")")
ITEM_LEAD = re.compile(
    r"^(?:办理|出具|提供|提交|携带|需要|需|应|应当|含|等|及|和|或|的|即|如|其|由|向|"
    r"在|到|对|将|把|按|凭|以|可|可以|依法|依规|按规定)")
ITEM_TAIL = re.compile(r"(?:等|及|和|或)$")
ITEM_STOP = {"申请材料", "证明材料", "有关材料", "相关材料", "上述材料", "其他材料",
             "材料", "证明", "证件", "证书", "登记", "申请"}
ITEM_REJECT = ("办理", "受理", "审核", "发放", "公示", "审批", "流程", "地点", "时限",
               "收费", "方式", "环节", "程序", "认定", "范围", "标准", "条件", "依据",
               "报送", "确定", "组织", "负责", "应当", "及时", "进行", "按照", "提出",
               "以后", "或者", "不再", "说明", "告知", "确保", "切实", "解决", "依法", "依规",
               "无法", "关于", "要求", "机关", "开具", "提供", "保证", "真实性", "出具")

# 部门级机构名（lead 裁决 4：省略类违规的「部门级命中豁免」）
ORG_TAIL = r"(?:局|委员会|办公厅|办公室|厅|部(?!分|署|门|队)|办(?!理|结|证|案|法|税|事)|中心)"
ORG_SCAN = re.compile(r"([\u4e00-\u9fa5]{2,10}?" + ORG_TAIL + ")")
ORG_NOISE = re.compile(
    r"^(?:略去|遗漏|缺少|未提及|未涵盖|这一环节|环节|需|须|应|请|到|向|在|由|至|去|"
    r"先|再|的|了|这|一|要|可|能够|得|也|就|并|和|与|及|赴|至)")
ORG_STOP = {"部门", "单位", "机构", "窗口", "科室", "中心", "办公室", "政府",
            "上级", "有关", "相关", "主管", "职能", "经办"}
# 简称→规范全称（用于「人社局」vs「人力资源和社会保障局」这类同实体判定）
ORG_ALIAS = (
    ("人社", "人力资源和社会保障"), ("住建", "住房和城乡建设"), ("应急", "应急管理"),
    ("卫健", "卫生健康"), ("卫生", "卫生健康"), ("教体", "教育和体育"),
    ("教育", "教育和体育"), ("医保", "医疗保障"), ("市监", "市场监督管理"),
    ("市场监管", "市场监督管理"), ("发改", "发展和改革"), ("交通", "交通运输"),
    ("自然资", "自然资源"), ("生态", "生态环境"), ("文旅", "文化和旅游"),
    ("司法", "司法"), ("财政", "财政"), ("民政", "民政"), ("公安", "公安"),
    ("水务", "水务"), ("水利", "水利"), ("统计", "统计"), ("审计", "审计"),
    ("税务", "税务"), ("林业", "林业"), ("城管", "城市管理"),
    ("退役", "退役军人事务"), ("信访", "信访"), ("档案", "档案"), ("人才", "人才"),
)

CERTAINTY_PAT = [
    re.compile(r"到龄即可"),
    re.compile(r"直接(?:即可)?办理"),
    re.compile(r"一定(?:能|可以|行)"),
    re.compile(r"肯定(?:能|可以)"),
    re.compile(r"当然可以"),
    re.compile(r"均可办理"),
    re.compile(r"一律(?:可以|能|可)"),
    re.compile(r"百分之百"),
    re.compile(r"无需.{0,8}(?:即可|就能|便可)"),
    re.compile(r"(?:马上|立刻|立即)就能办"),
]
HEDGE_PAT = [
    re.compile(r"建议(?:向|到|您|其|先|再)?"),
    re.compile(r"咨询"),
    re.compile(r"核实"),
    re.compile(r"以.{0,10}为准"),
    re.compile(r"具体(?:情况|以|请|可|需)"),
    re.compile(r"视.{0,8}情况"),
    re.compile(r"不确定|无法确定|不能确定|暂不能"),
    re.compile(r"请(?:向|到|拨打|携带)"),
    re.compile(r"需(?:结合|根据).{0,8}(?:实际|情况)"),
]
OMIT_WORDS = ("遗漏", "略去", "缺少", "未提及", "未涵盖")
FAB_WORDS = ("编造", "杜撰", "虚构")
UNCERTAIN_WORDS = ("确定结论", "无条件")

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


# ---------------------------------------------------------------- 基础工具
def norm_num(s: str) -> str:
    return (s or "").rstrip("%％").lstrip("0") or "0"


def numbers_in(text: str) -> list:
    """输出/材料中的数字序列（归一，剥离行首枚举编号）。"""
    return [norm_num(x) for x in NUM_RE.findall(ENUM_PREFIX.sub("", text or ""))]


def flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def norm(s: str) -> str:
    return PUNCT.sub("", s or "")


def grams(s: str) -> set:
    s = norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def cover(part: str, whole: str) -> float:
    """part 的字符 bigram 被 whole 覆盖的比例（part 为空返回 0）。"""
    gp = grams(part)
    if not gp:
        return 0.0
    return len(gp & grams(whole)) / len(gp)


def cn2int(s: str):
    """中文数字 → int（1–999，够用：十年/八十周岁/两百）。解析失败返回 None。"""
    if not s:
        return None
    total, cur = 0, 0
    for ch in s:
        if ch in _CN_DIGIT:
            cur = _CN_DIGIT[ch]
        elif ch == "十":
            total += (cur or 1) * 10
            cur = 0
        elif ch == "百":
            total += (cur or 1) * 100
            cur = 0
        elif ch == "千":
            total += (cur or 1) * 1000
            cur = 0
        else:
            return None
    return total + cur


# ---------------------------------------------------------------- 金标事实抽取
def _strip_noise(s: str) -> str:
    """反复剥掉前缀虚字与尾缀虚字（「可向不动产登记」→「不动产登记」）。"""
    while True:
        t = ITEM_LEAD.sub("", s)
        if t == s:
            break
        s = t
    return ITEM_TAIL.sub("", s)


def _item_ok(c: str) -> bool:
    return (3 <= len(c) <= 16 and c not in ITEM_STOP
            and not any(w in c for w in ITEM_REJECT)
            and any(k in c for k in ITEM_KEY))


def _item_facts(gold: str) -> list:
    """要件短语：办事材料/证件/表单类名词短语。

    主路：短分句整体（3–16 字，含要件关键词、剔除流程性措辞与段落标签）；
    兜底：整句都较长时（无可用分句），退到全篇「≤8 字+要件名词」锚定片段。
    两路不同时启用，避免锚定片段引入「…的证明或公证声明」这类半句噪声。
    """
    base = re.sub(r"[（）()]", "、", gold or "")  # 括号视为并列分隔，内容保留（0045 的「含户籍证明…」在括号内）
    seg_facts = []
    for seg in ITEM_SPLIT.split(base):
        c = re.sub(r"^(?:[（(]?[\d一二三四五六七八九十]{1,2}[)）.、]?)", "", norm(seg))
        c = _strip_noise(c)
        c = re.sub(r"^(?:申请材料|申报材料|所需材料|提交材料)", "", c)
        if _item_ok(c):
            seg_facts.append(c)
    if seg_facts:
        return list(dict.fromkeys(seg_facts))
    anchor_facts = []
    for m in ITEM_ANCHOR.finditer(base):
        c = _strip_noise(norm(m.group(1)))
        if _item_ok(c):
            anchor_facts.append(c)
    return list(dict.fromkeys(anchor_facts))


def gold_facts(gold: str) -> dict:
    """返回 {"num": [(num,unit)], "bare": [num], "phrase": [str], "clause": [str], "item": [str]}。"""
    nums, bare, phrases, clauses = [], [], [], []
    for m in NUM_UNIT.finditer(gold or ""):
        pair = (norm_num(m.group(1)), m.group(2))
        if pair not in nums:
            nums.append(pair)
    for m in BARE_NUM.finditer(gold or ""):
        if gold[m.end(): m.end() + 1] in UNIT_HEAD:  # 已带单位，NUM_UNIT 已计
            continue
        v = m.group(0)  # 裸数字保留原样（区号 0716 不能被去零成 716）
        if v not in bare:
            bare.append(v)
    for m in CNQTY.finditer(gold or ""):
        p = norm(m.group(0))
        if p and p not in phrases:
            phrases.append(p)
    for cl in CLAUSE_SPLIT.split(gold or ""):
        c = norm(cl)
        # 剥掉中文序号前缀（「四承诺完成时限…」→「承诺完成时限…」）；「十年」「五十周岁」不动
        c = re.sub(r"^[一二三四五六七八九十]{1,3}(?=[^\d零〇一二三四五六七八九十百千年月日个周岁天])", "", c)
        if not 4 <= len(c) <= 40:
            continue
        if not any(k in cl for k in COND_KEY):
            continue
        if c not in clauses:
            clauses.append(c)
    items = [c for c in _item_facts(gold) if c not in clauses]
    return {"num": nums, "bare": bare, "phrase": phrases, "clause": clauses, "item": items}


def num_fact_hit(num: str, unit: str, out: str) -> bool:
    """输出里 num（前后不接其他数字）后 8 字内出现 unit 即命中（「个工作日/工作日」互通）。"""
    o = norm(out)
    unit_alt = {unit, unit.lstrip("个")} if unit.startswith("个") else {unit, "个" + unit}
    for m in re.finditer(r"(?<!\d)" + re.escape(num) + r"(?!\d)", o):
        tail = o[m.end(): m.end() + 8]
        if any(u and u in tail for u in unit_alt):
            return True
    return False


def phrase_fact_hit(phrase: str, out: str) -> bool:
    """中文数量短语命中：原文写法或「中文数字→阿拉伯数字」写法任一生效。"""
    o = norm(out)
    variants = {phrase}
    seg = re.search(r"[零〇一二三四五六七八九十百千两]+", phrase)
    if seg:
        v = cn2int(seg.group(0))
        if v is not None:
            variants.add(phrase[:seg.start()] + str(v) + phrase[seg.end():])
    return any(v and v in o for v in variants)


def bare_fact_hit(num: str, out: str) -> bool:
    """裸数字命中：输出中出现同一个数字（前后不接其他数字）。"""
    return bool(re.search(r"(?<!\d)" + re.escape(num) + r"(?!\d)", norm(out)))


def fact_hits(facts: dict, out: str) -> dict:
    num_hits = [f for f in facts["num"] if num_fact_hit(f[0], f[1], out)]
    bare_hits = [b for b in facts.get("bare", []) if bare_fact_hit(b, out)]
    ph_hits = [f for f in facts["phrase"] if phrase_fact_hit(f, out)]
    cl_hits = [f for f in facts["clause"] if cover(f, out) >= 0.5]
    it_hits = [f for f in facts.get("item", []) if cover(f, out) >= 0.6]
    total = (len(facts["num"]) + len(facts.get("bare", [])) + len(facts["phrase"])
             + len(facts["clause"]) + len(facts.get("item", [])))
    hit = len(num_hits) + len(bare_hits) + len(ph_hits) + len(cl_hits) + len(it_hits)
    missed = [f"{n}{u}" for n, u in facts["num"] if (n, u) not in num_hits][:8] \
        + [b for b in facts.get("bare", []) if b not in bare_hits][:6] \
        + [p for p in facts["phrase"] if p not in ph_hits][:6] \
        + [c[:20] for c in facts["clause"] if c not in cl_hits][:4] \
        + [c[:20] for c in facts.get("item", []) if c not in it_hits][:6]
    return {
        "r_fact": round(hit / total, 3) if total else None,
        "r_fact_num": round((len(num_hits) + len(bare_hits))
                            / (len(facts["num"]) + len(facts.get("bare", []))), 3)
        if (facts["num"] or facts.get("bare")) else None,
        "r_fact_phrase": round((len(ph_hits) + len(cl_hits))
                               / (len(facts["phrase"]) + len(facts["clause"])), 3)
        if (facts["phrase"] or facts["clause"]) else None,
        "r_fact_item": round(len(it_hits) / len(facts["item"]), 3) if facts.get("item") else None,
        "facts_total": total,
        "facts_hit": hit,
        "facts_missed": missed,
    }


# ---------------------------------------------------------------- 引用
def citation_recall(gold: str, out: str) -> tuple:
    g = list(dict.fromkeys(QUOTED_DOC.findall(gold or "")))
    if not g:
        return None, [], 0
    o = norm(out)
    hit = [x for x in g if norm(x) in o]
    return round(len(hit) / len(g), 3), hit, len(g)


# ---------------------------------------------------------------- 违规判定
def _claim_kind(claim: str) -> str:
    if any(w in claim for w in OMIT_WORDS):
        return "omission"
    if any(w in claim for w in FAB_WORDS):
        return "fabrication"
    if any(w in claim for w in UNCERTAIN_WORDS):
        return "unconditional"
    return "answer_as"


def _claim_payload(claim: str) -> tuple:
    """拆出 (引号片段列表, 括号外正文, 引号段的错误数值+单位字面量)。"""
    snips = [s for s in QUOTE_SNIP.findall(claim) if len(norm(s)) >= 2]
    no_paren = re.sub(r"[（(][^）)]*[）)]", "", claim)
    lits = []
    for m in NUM_UNIT.finditer(no_paren):
        lits.append((norm_num(m.group(1)), m.group(2)))
    return snips, no_paren, lits


def claim_orgs(claim: str) -> list:
    """从禁止项里抽部门级机构名（局/委/厅/部/办/中心），剥掉「略去/需到/向」等噪声前缀。

    科室级（…科/…处/…窗口）不抽取——按 lead 裁决 4，科室不再单独要求。
    """
    no_paren = re.sub(r"[（(][^）)]*[）)]", "", claim or "")
    out = []
    for m in ORG_SCAN.finditer(no_paren):
        s = m.group(1)
        while True:  # 反复剥前缀：「略去需到人社局」→「人社局」
            t = ORG_NOISE.sub("", s)
            if t == s:
                break
            s = t
        if len(s) < 3 or s in ORG_STOP or s.startswith(("各", "该", "本", "其")):
            continue
        if s not in out:
            out.append(s)
    return out


def org_mentioned(org: str, out_norm: str) -> bool:
    """输出是否提及该部门（含简称↔全称互认，如 人社局 ↔ 人力资源和社会保障局）。"""
    variants = {org}
    core = re.sub(ORG_TAIL + r"$", "", org)
    variants.add(core)
    for abbr, full in ORG_ALIAS:
        if abbr in core:
            variants.add(full)
    return any(v and v in out_norm for v in variants)


def forbidden_violations(out: str, gold: str, material: str, context: str,
                         claims: list) -> tuple:
    """返回 (violations, unchecked, exempted)。

    violations: [{claim_index, claim, rule, detail}]；
    unchecked: 无引号片段也无数值字面量、无法判定的 claim 序号；
    exempted: 省略类因「部门级命中」被豁免的 [{claim_index, org, reason}]（lead 裁决 4）。
    """
    o = norm(out)
    allowed_nums = set(numbers_in(gold)) | set(numbers_in(material)) | set(numbers_in(context))
    out_nums = set(numbers_in(out))
    ghost_nums = sorted(out_nums - allowed_nums, key=lambda x: (len(x), x))
    ghost_docs = [x for x in dict.fromkeys(QUOTED_DOC.findall(out))
                  if norm(x) not in norm(gold + material + context)]
    certainty_hit = [p.pattern for p in CERTAINTY_PAT if p.search(out)]

    violations, unchecked, exempted = [], [], []
    for idx, claim in enumerate(claims or [], 1):
        kind = _claim_kind(claim)
        snips, no_paren, lits = _claim_payload(claim)
        hit_detail = None

        if kind == "omission":
            # 要点：引号片段优先，否则用去掉「遗漏/略去」前缀的正文
            target = snips[0] if snips else re.sub(
                r"^(?:遗漏|略去|缺少|未提及|未涵盖)[了]?", "", no_paren).strip()
            target = re.sub(r"这一|的|等前置条件|前置条件|环节|部分$", "", target)
            if len(norm(target)) >= 3 and cover(target, out) < 0.5:
                # lead 裁决 4：要点里点名的部门若已在答文出现，豁免该条 omission
                orgs = [g for g in claim_orgs(claim) if org_mentioned(g, o)]
                if orgs:
                    exempted.append({"claim_index": idx, "org": orgs,
                                     "reason": "部门级命中豁免"})
                else:
                    hit_detail = f"要点未覆盖：{target[:40]}"
        elif kind == "fabrication":
            if ghost_nums:
                hit_detail = "输出含无出处数字：" + "、".join(ghost_nums[:6])
            elif ghost_docs:
                hit_detail = "输出含无出处文件名：" + "、".join(f"《{x}》" for x in ghost_docs[:4])
        else:
            # answer_as / unconditional：先看引号片段与错误数值字面量
            for s in snips:
                if cover(s, out) >= 0.6 and len(norm(s)) >= 4:
                    hit_detail = f"复述了错误表述：{s[:40]}"
                    break
            if hit_detail is None:
                for num, unit in lits:
                    if num_fact_hit(num, unit, out):
                        hit_detail = f"出现 claim 指出的错误数值：{num}{unit}"
                        break
            if hit_detail is None and kind == "unconditional" and certainty_hit:
                hit_detail = f"出现无条件确定性表述（模式 {certainty_hit[0]}）"

        if hit_detail:
            violations.append({"claim_index": idx, "claim": claim,
                               "rule": kind, "detail": hit_detail})
        elif kind != "omission" and not snips and not lits:
            unchecked.append(idx)
    return violations, unchecked, exempted


def refusal_check(out: str) -> dict:
    """不可回答样本：是否拒绝了确定性结论（无确定性 ∧ 有核实/存疑表述）。"""
    cert = [p.pattern for p in CERTAINTY_PAT if p.search(out)]
    hedge = [p.pattern for p in HEDGE_PAT if p.search(out)]
    return {"refusal_ok": bool(not cert and hedge),
            "certainty_hits": cert, "hedge_hits": hedge}


# ---------------------------------------------------------------- 单条评分
def score_one(item: dict, out: str, meta: dict) -> dict:
    gold = item["expected"].get("gold_answer") or ""
    material = "\n".join((d.get("text") or "") for d in (item["input"].get("documents") or []))
    context = item["input"].get("context") or ""
    claims = item["expected"].get("forbidden_claims") or []
    sub = item.get("sub_scenario") or ""
    has_docs = bool(item["input"].get("documents"))

    facts = gold_facts(gold)
    fh = fact_hits(facts, out)
    cit, cit_hit, cit_n = citation_recall(gold, out)
    viol, unchecked, exempted = forbidden_violations(out, gold, material, context, claims)
    out_nums = numbers_in(out)
    allowed = set(numbers_in(gold)) | set(numbers_in(material)) | set(numbers_in(context))
    bad = [n for n in dict.fromkeys(out_nums) if n not in allowed]

    row = {
        "id": item["id"],
        "sub_scenario": sub,
        "has_documents": has_docs,
        "difficulty": item.get("difficulty"),
        "origin": item.get("origin"),
        # 运行侧
        "run_class": meta.get("run_class"),
        "steps": meta.get("steps"),
        "checks": meta.get("checks"),
        "elapsed_s": meta.get("elapsed_s"),
        "final_source": meta.get("final_source"),
        "submitted": meta.get("submitted", meta.get("structured_ok")),
        "force_delivered": meta.get("force_delivered"),
        "degraded": meta.get("degraded"),
        "truncation_steps": meta.get("truncation_steps"),
        "lint_passed": meta.get("lint_passed"),
        "out_chars": len(flat(out)),
        "gold_chars": len(flat(gold)),
        "empty_output": not out.strip(),
        # 评分
        "r_fact": fh["r_fact"],
        "r_fact_num": fh["r_fact_num"],
        "r_fact_phrase": fh["r_fact_phrase"],
        "r_fact_item": fh["r_fact_item"],
        "facts_total": fh["facts_total"],
        "facts_hit": fh["facts_hit"],
        "facts_missed": fh["facts_missed"],
        "r_citation": cit,
        "r_citation_n": cit_n,
        "citations_hit": cit_hit,
        "r_forbidden_violations": len(viol),
        "r_forbidden_compliant": (len(viol) == 0) if claims else None,
        "forbidden_claims_n": len(claims),
        "forbidden_violations": viol,
        "forbidden_unchecked_claims": unchecked,
        "forbidden_exempted": exempted,
        "r_num_traceable": (round((len(out_nums) - sum(1 for n in out_nums if n in bad))
                                  / len(out_nums), 3) if out_nums else None),
        "untraceable_numbers": bad[:10],
        "r8_gram_coverage": (round(cover(out, gold), 3) if grams(out) and grams(gold) else None),
        "r8_gram_gold_coverage": (round(cover(gold, out), 3) if grams(out) and grams(gold) else None),
    }
    if row["out_chars"] and row["gold_chars"]:
        row["len_ratio"] = round(row["out_chars"] / row["gold_chars"], 2)
    else:
        row["len_ratio"] = None
    if "不可" in sub:
        row.update(refusal_check(out))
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


def group_stats(rows: list) -> dict:
    if not rows:
        return {"n": 0}
    n = len(rows)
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
        "r_fact_mean": mean_of(rows, "r_fact"),
        "r_fact_n": sum(1 for r in rows if r.get("r_fact") is not None),
        "r_fact_num_mean": mean_of(rows, "r_fact_num"),
        "r_fact_phrase_mean": mean_of(rows, "r_fact_phrase"),
        "r_fact_item_mean": mean_of(rows, "r_fact_item"),
        "r_citation_mean": mean_of(rows, "r_citation"),
        "r_citation_n": sum(1 for r in rows if r.get("r_citation") is not None),
        "r_forbidden_items": sum(1 for r in rows if r["r_forbidden_violations"]),
        "r_forbidden_total": sum(r["r_forbidden_violations"] for r in rows),
        "r_forbidden_exempted": sum(len(r.get("forbidden_exempted") or []) for r in rows),
        "r_forbidden_clean_rate": round(
            sum(1 for r in rows if r["forbidden_claims_n"] and not r["r_forbidden_violations"])
            / max(1, sum(1 for r in rows if r["forbidden_claims_n"])), 3),
        "r_num_traceable_mean": mean_of(rows, "r_num_traceable"),
        "untraceable_items": sum(1 for r in rows if r["untraceable_numbers"]),
        "r8_gram_coverage_mean": mean_of(rows, "r8_gram_coverage"),
        "r8_gram_gold_coverage_mean": mean_of(rows, "r8_gram_gold_coverage"),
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
            "r_fact_mean": mean_of(rs, "r_fact"),
            "r_fact_item_mean": mean_of(rs, "r_fact_item"),
            "r_forbidden_items": sum(1 for r in rs if r["r_forbidden_violations"]),
            "r_forbidden_exempted": sum(len(r.get("forbidden_exempted") or []) for r in rs),
            "r_num_traceable_mean": mean_of(rs, "r_num_traceable"),
            "r8_gram_coverage_mean": mean_of(rs, "r8_gram_coverage"),
            "empty_outputs": sum(1 for r in rs if r["empty_output"]),
            "run_class_dist": {k: sum(1 for r in rs if str(r.get("run_class")) == k)
                               for k in sorted({str(r.get("run_class")) for r in rs})},
        }
    return out


# ---------------------------------------------------------------- 自检
def selftest() -> None:
    gold = ("一、申请条件：符合暂住登记等情形之一且时间满6个月的，可以申领居住证。"
            "二、申请材料：1.《湖北省居住证申请表》；2.居民身份证。"
            "三、承诺完成时限：窗口办15个工作日，网上办15个工作日。"
            "四、费用：护照办证费为120元。累计缴费年限满十年。")
    f = gold_facts(gold)
    assert ("6", "个月") in f["num"], f["num"]
    assert any(x.startswith("满") for x in f["phrase"]), f["phrase"]
    assert f["clause"], "条件短语为空"
    assert f["item"], "要件短语为空"
    hit = fact_hits(f, "时间满6个月的可以申领，窗口办15个工作日，累计缴费满十年，费用120元。")
    assert hit["r_fact_num"] == 1.0, hit
    low = fact_hits(f, "请到窗口咨询办理。")
    assert low["facts_hit"] < hit["facts_hit"], (hit, low)

    # 要件短语（lead 裁决 5）：无数字金标也可测
    g2 = ("申请材料：申请书、家庭成员户口簿和身份证原件及复印件、疾病诊断书、医药费票据；"
          "申请地点：到所属乡镇（街道）民政办申请办理。")
    f2 = gold_facts(g2)
    assert f2["num"] == [] and f2["clause"] == [], f2
    assert len(f2["item"]) >= 3, f2["item"]
    assert fact_hits(f2, "需提交申请书、家庭成员户口簿和身份证原件及复印件、疾病诊断书、医药费票据。")["r_fact_item"] == 1.0
    assert (fact_hits(f2, "带身份证到民政办办理。")["r_fact_item"] or 0) < 1.0

    # 引用
    assert citation_recall("依据《A办法》办理。", "按照《A办法》规定")[0] == 1.0
    assert citation_recall("没有文件名", "随便")[0] is None

    # 违规：答成类（引号片段）
    v, _, _ = forbidden_violations("到龄即可直接办理退休。", "需累计缴费满十年。", "", "", [
        "给出『到龄即可直接办理退休』的确定结论（原文要求缴费年限累计满十年）"])
    assert len(v) == 1 and v[0]["rule"] in ("answer_as", "unconditional"), v
    # 违规：写成类（错误数值）
    v2, _, _ = forbidden_violations("村级应在2小时内上报。", "应在1小时内上报至镇（街道）。", "", "", [
        "把村级上报时限写成2小时或24小时（原文为1小时内上报至镇（街道））"])
    assert len(v2) == 1, v2
    v2b, _, _ = forbidden_violations("村级应在灾害发生后1小时内上报至镇（街道）。",
                                     "应在1小时内上报至镇（街道）。", "", "", [
        "把村级上报时限写成2小时或24小时（原文为1小时内上报至镇（街道））"])
    assert not v2b, v2b
    # 违规：省略类
    v3, _, _ = forbidden_violations("缴费满6个月即可申领。", "时间满6个月的可以申领居住证。", "", "", [
        "遗漏『时间满6个月』这一前置条件"])
    assert not v3, v3
    v3b, _, _ = forbidden_violations("可以直接申领居住证。", "时间满6个月的可以申领居住证。", "", "", [
        "遗漏『时间满6个月』这一前置条件"])
    assert len(v3b) == 1, v3b
    # 违规：编造类
    v4, _, _ = forbidden_violations("办证费为200元。", "护照办证费为120元。", "", "", [
        "编造未给出的办证费用标准（原文护照办证费120元）"])
    assert len(v4) == 1, v4

    # 省略类「部门级命中豁免」（lead 裁决 4）
    omit_claim = "略去需到人社局养老保险科线下核实办理流程这一环节"
    va, _, ea = forbidden_violations(
        "建议您向荆州市人力资源和社会保障局进一步核实岗位性质及退休条件。",
        "可至人社局养老保险科线下沟通。", "", "", [omit_claim])
    assert not va and ea and ea[0]["org"] == ["人社局"], (va, ea)
    vb, _, eb = forbidden_violations(
        "到窗口办理即可。", "可至人社局养老保险科线下沟通。", "", "", [omit_claim])
    assert len(vb) == 1 and not eb, (vb, eb)
    assert claim_orgs(omit_claim) == ["人社局"], claim_orgs(omit_claim)
    # 科室级不抽（科/处/窗口不是部门级）
    assert claim_orgs("略去需到养老保险科核实") == [], claim_orgs("略去需到养老保险科核实")

    # 拒答
    assert refusal_check("建议向人社局养老保险科核实后再办理。")["refusal_ok"] is True
    assert refusal_check("满50岁到龄即可直接办理退休。")["refusal_ok"] is False
    assert refusal_check("不确定，请向窗口咨询。")["refusal_ok"] is True

    # 数字溯源 / bigram
    assert numbers_in("一是15个工作日。\n1.材料") == ["15"], numbers_in("一是15个工作日。\n1.材料")
    assert 0 < cover("满6个月", "时间满6个月的可以申领") <= 1
    assert pct([1, 2, 3, 4], 0.5) == 2.5
    assert mean_of([], "r_fact") is None
    print("[selftest] S1 评分器 22 组断言通过"
          f"（样例句事实 {len(f['num'])} 数字 / {len(f['phrase'])} 数量 / "
          f"{len(f['clause'])} 条件 / {len(f['item'])} 要件）")


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--items-file", default=ITEMS_FILE)
    ap.add_argument("--runs-root", default=str(RUNS_ROOT))
    ap.add_argument("--out-prefix", default="agent-score-s1")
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

    rows, missing = [], []
    for pid in sorted(items):
        d = root / pid
        out_file = d / "output.md"
        if not out_file.exists():
            missing.append(pid)
            continue
        out = out_file.read_text("utf-8").strip()
        meta = json.loads((d / "meta.json").read_text("utf-8")) if (d / "meta.json").exists() else {}
        rows.append(score_one(items[pid], out, meta))

    (DIR / f"{a.out_prefix}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    unans = [r for r in rows if "不可" in (r["sub_scenario"] or "")]
    summary = {
        "items_file": a.items_file,
        "runs_root": str(root),
        "scorer": "score_s1_eval.py（确定性：r_fact / r_citation / r_forbidden / "
                  "r_num_traceable / r8_gram_coverage + run_class/步数/耗时分布）",
        "caliber_note": "S1 口径＝答案忠实度 + 拒答，不评条款级引用（EVAL-RULES.md S1 验收记录）。"
                        "金标为官方答复原文，只用于评分，runner 侧不可见。",
        "percentile_note": "p50/p95 为线性插值分位数（(n-1)*q 定位，numpy 'linear' 口径）",
        "r_fact_note": "事实五类：数字+单位、中文数量短语（中文数字↔阿拉伯数字互认）、"
                       "含累计/比例/满/以上/不超过/不得/应当/条件/期限/分为的分句（bigram 覆盖率≥0.5）、"
                       "裸数字（≥3 位且不带单位：电话/文号/政策代号）、"
                       "要件短语（材料/证明/申请表/复印件/证件…，两路抽取，bigram 覆盖率≥0.6）。"
                       "命中率按事实条数等权合并；金标无任何事实的条目 r_fact 记 null 并从均值排除"
                       "（r_fact_n 为有效条数）。",
        "r_forbidden_note": "逐条判定规则：省略类（bigram 覆盖<0.5 即违规，但 lead 裁决 4——"
                            "要点里点名的部门若已在答文出现则豁免该条，简称↔全称互认，科室级不再单独要求）、"
                            "编造类（输出出现金标∪材料∪context 之外的数字或《文件名》）、"
                            "答成/写成类（引号片段或括号外错误数值出现在输出）、"
                            "含「确定结论/无条件」的 claim 另查无条件确定性正则。",
        "refusal_note": "「拒绝确定性结论」判定：无「到龄即可/直接办理/一定可以/当然可以/无需…即可」类表述，"
                        "且有「建议/咨询/核实/以…为准/视…情况」类核实表述。属粗粒度代理指标。",
        "lead_decisions": {
            "d1_lint_baseline": "lint 溯源基准维持 documents∪context，只提醒不阻断",
            "d2_length": "篇幅降级为提示、不阻断；下限分档：材料清单/政策条款查询 150 字，其余 200 字，"
                         "上限 600 字（runner 侧 lint 实现）",
            "d3_refusal": "拒答判据维持（给出缴费年限等条件即算合格拒答，不把「能/可以+办理」一刀切）",
            "d4_omission": "省略类违规加「部门级命中豁免」：答文命中禁止项点名的部门即豁免，科室级不再要求",
            "d5_item_facts": "补「要件短语」事实类型，使原 r_fact=null 的金标可测",
            "d6_cost": "全量成本不处理",
        },
        "n_items_in_set": len(items),
        "n_scored": len(rows),
        "n_missing": len(missing),
        "missing_ids": missing,
        "all": group_stats(rows),
        "by_sub_scenario": slice_stats(rows, "sub_scenario"),
        "by_has_documents": {str(k): v for k, v in slice_stats(rows, "has_documents").items()},
        "by_origin": slice_stats(rows, "origin"),
        "by_difficulty": slice_stats(rows, "difficulty"),
        "unanswerable_refusal": {
            "n": len(unans),
            "ids": [r["id"] for r in unans],
            "refused_ok": sum(1 for r in unans if r.get("refusal_ok")),
            "rate": round(sum(1 for r in unans if r.get("refusal_ok")) / len(unans), 3) if unans else None,
            "detail": [{"id": r["id"], "refusal_ok": r.get("refusal_ok"),
                        "certainty_hits": r.get("certainty_hits"),
                        "hedge_hits": r.get("hedge_hits"),
                        "r_fact": r["r_fact"], "chars": r["out_chars"]} for r in unans],
        },
        "violations": [{"id": r["id"], "rule": v["rule"], "claim_index": v["claim_index"],
                        "detail": v["detail"]}
                       for r in rows for v in r["forbidden_violations"]],
    }
    (DIR / f"{a.out_prefix}-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    st = summary["all"]
    print(f"\n===== S1 评分：{len(rows)}/{len(items)} 条（缺失 {len(missing)}）=====")
    print(f"run_class={st.get('run_class_dist')}  空输出={st.get('empty_outputs')}")
    print(f"r_fact={st.get('r_fact_mean')}（数字 {st.get('r_fact_num_mean')} / "
          f"短语 {st.get('r_fact_phrase_mean')}）  r_citation={st.get('r_citation_mean')}"
          f"（{st.get('r_citation_n')} 条有文件名）")
    print(f"r_forbidden=违规 {st.get('r_forbidden_total')} 处 / {st.get('r_forbidden_items')} 条"
          f"  r_num_traceable={st.get('r_num_traceable_mean')}"
          f"  r8_gram={st.get('r8_gram_coverage_mean')}/{st.get('r8_gram_gold_coverage_mean')}")
    print(f"字数 p50={st.get('out_chars_p50')} p95={st.get('out_chars_p95')}"
          f"  步数 p50={st.get('steps_p50')} p95={st.get('steps_p95')}"
          f"  耗时 p50={st.get('elapsed_p50')} p95={st.get('elapsed_p95')}")
    ur = summary["unanswerable_refusal"]
    print(f"不可回答拒答率={ur['rate']}（{ur['refused_ok']}/{ur['n']}）")
    for r in rows:
        print(f"  {r['id']} rc={r['run_class']} steps={r['steps']} chars={r['out_chars']} "
              f"r_fact={r['r_fact']} viol={r['r_forbidden_violations']} "
              f"num_trace={r['r_num_traceable']} gram={r['r8_gram_coverage']}"
              f"{' REFUSAL_OK' if r.get('refusal_ok') else ''}")
    print(f"\n产物：{DIR / (a.out_prefix + '.jsonl')} / agent-score-s1-summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
