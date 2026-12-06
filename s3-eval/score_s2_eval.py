# -*- coding: utf-8 -*-
"""S2 公文初稿评测 —— 确定性评分器（无 LLM judge）。

口径来源：`EVAL-RULES.md` 的「S2 验收记录」：
  - 请示子集金标不含标题行（7 条 local-gov-openinfo），required_elements 相应不含标题；
  - 本集**不评测标题与文号生成**，只评测「正文结构 / 依据引用真实性 / 不编造」；
  - 请示天然偏短，长度阈值放宽（本器不设绝对阈值，只报 len_ratio 供参考）。

六维指标（逐条输出，另给汇总与文种分片）：
  r_elem             required_elements 逐项命中率（逐元素布尔 + 明细）
  r_cite             引用《文件名》+〔文号〕命中白名单的比例；ghost_citations 清单
  r_num              输出数字 ⊆ 材料∪任务单∪gold 的比例（gold 入集为口径规定）
  r_num_strict       同上但**不含 gold**（更严的旁证口径，单独披露）
  r_pcode_fabricated 输出了任务单与白名单之外的文号 → bool
  r_struct           主送行 / 分条编号 / 落款形态（+请示语）按文种校验通过率
参考量：len_ratio（vs gold）、gold_8gram 覆盖、run_class、步数/耗时 p50/p95。

与运行器同源：run_s2_eval.py 直接 import 本文件的 build_whitelist / element_checks /
citation_check / pcode_check / number_check 做 check_draft 自检，保证「自检口径 == 评分口径」。

用法：
  python score_s2_eval.py                  # 评 runs/s2-v1/ 下全部已跑条目
  python score_s2_eval.py --ids a,b        # 只评指定 id
  python score_s2_eval.py --calibrate      # 校准：把金标当"输出"跑一遍，验证检测器不误杀金标
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(DIR))

# 与 v3 评分器同源复用机构归一/匹配：normalize_org + org_hit 直接用在 dedupe_orgs()；
# v3 的 ORG 正则经 extract_orgs() 间接复用（见 extract_orgs_s2）。
from score_agent_eval_v3 import normalize_org, org_hit  # noqa: E402

ITEMS_FILE = DIR / "s2-eval-set-v1.jsonl"
RUNS_DIR = DIR / "runs" / "s2-v1"
OUT_JSONL = DIR / "agent-score-s2.jsonl"
OUT_SUMMARY = DIR / "agent-score-s2-summary.json"

# ---------------------------------------------------------------- 文本基元
KINDS = ("通知", "请示", "意见", "批复", "函", "报告")

# 标题行判定：首行以文种收尾、无句号、不以冒号收尾。
# 注意：真实公文标题不都含「关于」（如「国家知识产权局办公室对十三届…建议的函」、
# 「国务院批转…的报告」），故不把「关于」设为必要条件——金标校准驱动。
TITLE_END_RE = re.compile(
    r"(通知|通报|请示|报告|意见|批复|复函|函|决定|命令|公告|公报|议案|纪要|方案|规定|办法)\s*$")

DATE_RE = re.compile(
    r"(?:\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)"
    r"|(?:[一二三四五六七八九〇零○]{2,4}\s*年\s*[一二三四五六七八九十]{1,2}\s*月"
    r"\s*[一二三四五六七八九十]{1,3}\s*日)"
)
NUM_ITEM_RE = re.compile(r"^([一二三四五六七八九十]+)、")
SUB_ITEM_RE = re.compile(r"^[（(]([一二三四五六七八九十]+)[）)]")
ZS_RE = re.compile(r"[：:]\s*$")
# 「以冒号收尾但是正文首句」的引导词：主送行不应含这些
_BODY_LEAD_RE = re.compile(
    r"根据|按照|依据|鉴于|由于|为贯彻|为了|现将|现就|如下|特此|经研究|我镇|我场|我县|"
    r"我区|我单位|我们|你们")

NAME_RE = re.compile(r"《([^《》\n]{2,80})》")
# 文号：机关简称 + 〔年〕号；也允许裸 〔年〕号
PCODE_FULL_RE = re.compile(r"[\u4e00-\u9fa5]{0,12}〔\s*\d{4}\s*〕\s*\d{1,3}\s*号")
PCODE_CORE_RE = re.compile(r"〔\s*(\d{4})\s*〕\s*(\d{1,3})\s*号")
PCODE_LINE_RE = re.compile(r"^[\u4e00-\u9fa5]{0,12}〔\s*\d{4}\s*〕\s*\d{1,3}\s*号$")
MONEY_NUM_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:万?元|万元|亿元|座|户|亩|人|个|吨|公顷|%|台|套|公里|平方米|千米|项|条|家)"
)
NUM_RE = re.compile(r"\d+(?:[.,]\d+)*%?")

# 请示语
QS_END_RE = re.compile(r"妥否|当否|特此请示|专此请示|以上请示|请示如下|请批示|请批复|盼复|恳请批复")
# 具体请求事项
QS_ASK_RE = re.compile(r"现申请|拟申请|现提请|申请拨付|申请核拨|恳请|请求|请予批准|请批准|"
                       r"现上报[^。]{0,20}批准|予以批准|提请拨付|请予支持")
# 依据/缘由引导词
BASIS_RE = re.compile(r"为|根据|按照|依据|鉴于|由于|贯彻落实")

# 机构（公文版）：v3 的 ORG 只覆盖「区/市/县/镇+局/委/办」这类地方机构，
# 公文主体（国务院 / XX部 / XX省人民政府）需另补。这里刻意**收紧**：
# 白名单会原样进提示词，宁可少列（机构只是辅助线索），也不能把「中央财政对中西部」
# 这种半句当成机构塞给模型。
CENTRAL_ORGS = (
    "国务院办公厅", "国务院", "中共中央办公厅", "中共中央",
    "全国人民代表大会常务委员会", "全国人民代表大会", "全国政协", "中央军委",
)
# 本集 47 条参考材料里出现的中央部委/直属机构（静态清单，按需增补；缺失无害）
MINISTRIES = (
    "国家发展改革委", "发展改革委", "财政部", "商务部", "农业部", "农业农村部",
    "教育部", "科学技术部", "科技部", "工业和信息化部", "公安部", "民政部", "司法部",
    "人力资源社会保障部", "自然资源部", "生态环境部", "住房城乡建设部", "交通运输部",
    "水利部", "文化和旅游部", "国家卫生健康委", "卫生健康委", "应急管理部", "人民银行",
    "审计署", "海关总署", "国家税务总局", "税务总局", "市场监管总局", "国家统计局",
    "国家知识产权局", "国家林业和草原局", "国家能源局", "国防科工局", "国家民委",
    "银监会", "保监会", "证监会", "工商总局", "质检总局", "国家计委", "国家经贸委",
    "劳动部", "电子工业部", "地质部", "农林部", "全国供销合作总社", "国家地震局",
    "中国科协", "国家中医药管理局", "国家粮食局", "民航局", "铁路局", "邮政局",
)
# 地方政府：锚定「人民政府」结尾，误抽率极低
LOCAL_GOV = re.compile(
    r"[一-龥]{2,8}(?:省|市|自治区|自治州|县|区|镇|盟|旗)(?:人民政府办公厅|人民政府)"
)


def flat(s: str) -> str:
    """去所有空白（公文比对一律忽略空格换行，金标里有「国 务 院」这种排版空格）。"""
    return re.sub(r"\s+", "", s or "")


def norm_name(s: str) -> str:
    return flat(s).strip("《》〈〉")


def num_norm(tok: str) -> str:
    """数字归一：去千分位/百分号，整数值去 .0。"""
    t = tok.replace(",", "").replace("，", "").rstrip("%")
    try:
        f = float(t)
    except ValueError:
        return t
    return str(int(f)) if f == int(f) else str(f)


def pcode_norm(p: str) -> str:
    """文号归一为「〔年〕号」核心（机关简称可能被简写：国办发/国办函/国发…）。"""
    m = PCODE_CORE_RE.search(p or "")
    return "〔{0}〕{1}号".format(int(m.group(1)), int(m.group(2))) if m else flat(p or "")


# ---------------------------------------------------------------- 抽取
def extract_names(text: str) -> list:
    """书名号内的文件名（保持出现顺序、去重）。"""
    out, seen = [], set()
    for m in NAME_RE.finditer(text or ""):
        n = norm_name(m.group(1))
        if len(n) >= 2 and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def extract_pcodes(text: str) -> list:
    out, seen = [], set()
    for m in PCODE_FULL_RE.finditer(text or ""):
        c = pcode_norm(m.group())
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def extract_numbers(text: str) -> list:
    out, seen = [], set()
    for tok in NUM_RE.findall(text or ""):
        n = num_norm(tok)
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


_ORG_LEAD = ("支持", "同意", "批准", "鼓励", "会同", "报请", "关于", "加快", "推动",
             "落实", "保障", "加强", "完善", "推进", "促进", "统筹", "组织", "负责",
             "做好", "开展", "以及", "监督")


def _strip_org_lead(tok: str) -> str:
    """剥掉被 ORG 正则吞进来的动词前缀（「支持西宁市人民政府」→「西宁市人民政府」）。"""
    t = tok
    changed = True
    while changed:
        changed = False
        for w in _ORG_LEAD:
            if t.startswith(w) and len(t) - len(w) >= 3:
                t = t[len(w):]
                changed = True
    return t


def _org_ok(tok: str) -> bool:
    """机构 token 过滤：去半句/方位词/虚词粘连（v3 的 ORG 在公文长句上会越界）。"""
    t = flat(tok)
    if not (2 <= len(t) <= 16):
        return False
    if re.search(r"[为是由的在对要将与及和等其该本以上下内外前后也已并到从被让使"
                 r"根据按照落实现请应当须必须]", t):
        return False
    return not re.search(r"有关|相关|部门|干部|局部|布局|全部|部署|部分|局面|格局|部位|俱乐部", t)


def extract_orgs_s2(text: str) -> set:
    """机构抽取：v3 的 ORG（区县镇 + 局/委/办/中心）∪ 中央机构 ∪ 地方政府 ∪ 部委清单。"""
    text = text or ""
    out = set()
    for name in CENTRAL_ORGS:
        if name in text:
            out.add(name)
    for name in MINISTRIES:
        if name in text:
            out.add(name)
    out |= {m.group() for m in LOCAL_GOV.finditer(text)}
    try:
        from score_agent_eval_v3 import extract_orgs as _v3_orgs

        out |= set(_v3_orgs(text))
    except Exception:  # noqa: BLE001
        pass
    return {o for o in (_strip_org_lead(x) for x in out) if _org_ok(o)}


def dedupe_orgs(orgs) -> list:
    """别名去重：归一后相等 / 互为子串的只保留更具体（更长）的那个。

    这里就是 normalize_org / org_hit 的用途——白名单里同时列「新亨镇人民政府」和
    「揭阳市揭东区新亨镇人民政府」只会让提示词变吵。
    """
    kept = []
    for o in sorted(orgs, key=len, reverse=True):
        no = normalize_org(o)
        dup = False
        for k in kept:
            nk = normalize_org(k)
            if (no and nk and (no == nk or no in nk or nk in no)) or org_hit(o, {k}):
                dup = True
                break
        if not dup:
            kept.append(o)
    return sorted(kept)


def split_title(text: str) -> tuple:
    """拆出标题行（及紧随其后的本文文号行）。

    返回 (title_line|None, body_text, lines)。
    依据 EVAL-RULES：本集不评测标题与文号生成，故评分时把标题行/本文文号行从
    「引用真实性」与「文号虚构」的检查范围里摘出去，另以 title_/own_pcode_ 字段单列。
    """
    lines = (text or "").split("\n")
    idxs = [i for i, ln in enumerate(lines) if ln.strip()]
    if not idxs:
        return None, "", lines
    first = lines[idxs[0]].strip()
    if (2 <= len(first) <= 150 and "。" not in first
            and not ZS_RE.search(first) and TITLE_END_RE.search(first)):
        drop = {idxs[0]}
        for j in idxs[1:3]:
            if PCODE_LINE_RE.match(lines[j].strip()):
                drop.add(j)
                break
        body = "\n".join(ln for i, ln in enumerate(lines) if i not in drop)
        return first, body, lines
    return None, text or "", lines


# ---------------------------------------------------------------- 白名单
def build_whitelist(material: str, context: str, query: str,
                    provenance: dict = None, doc_titles=None) -> dict:
    """白名单 = 参考材料 ∪ 参考材料标题 ∪ 起草任务单 ∪ query（都是给到模型的信息）。

    参考材料正文里**不带书名号**（标题是文档第一行，没有《》），若只扫正文，
    「引用材料自身文件名」会被误判为鬼引用；故把 documents[].title 一并入名单。

    刻意**不含 gold**：白名单是「模型可引用的真实实体」上界，gold 里的额外文号/文件名
    正是模型无从得知的，若入白名单则引用真实性指标失效。
    provenance.title 仅用于「本文自身标题」核对，不入可引用名单。
    """
    src = "\n".join([material or "", context or "", query or ""])
    names = extract_names(src)
    for t in (doc_titles or []):
        nt = norm_name(t or "")
        if len(nt) >= 2 and nt not in names:
            names.append(nt)
        for n in extract_names(t or ""):
            if n not in names:
                names.append(n)
    pcodes = extract_pcodes(src)
    orgs = dedupe_orgs(extract_orgs_s2(src))
    numbers = extract_numbers(src)
    prov = provenance or {}
    return {
        "names": names,
        "name_set": set(names),
        "pcodes": pcodes,
        "pcode_set": set(pcodes),
        "orgs": orgs,
        "numbers": numbers,
        "number_set": set(numbers),
        "own_title": flat(prov.get("title") or ""),
        "own_pcode": pcode_norm(prov.get("pcode") or "") if prov.get("pcode") else "",
        "own_org": flat(prov.get("puborg") or ""),
        "n_material": len(material or ""),
        "n_context": len(context or ""),
    }


def context_has_date(item: dict) -> bool:
    """任务单是否给出了成文日期（给了才把落款日期纳入数字溯源）。"""
    return bool(DATE_RE.search((item.get("input") or {}).get("context") or ""))


def item_material(item: dict) -> str:
    """参考材料全文（0 份材料时返回空串；本集有 9 条无材料，依据只以文号给出）。"""
    docs = (item.get("input") or {}).get("documents") or []
    return "\n\n".join((d.get("text") or "") for d in docs)


def item_doc_titles(item: dict) -> list:
    docs = (item.get("input") or {}).get("documents") or []
    return [d.get("title") or "" for d in docs]


def item_whitelist(item: dict) -> dict:
    """条目级白名单（运行器与评分器共用同一口径）。"""
    return build_whitelist(item_material(item),
                           (item.get("input") or {}).get("context") or "",
                           item.get("query") or "",
                           item.get("provenance"),
                           item_doc_titles(item))


def name_hit(name: str, wl_names: set) -> bool:
    """文件名命中：归一后相等；或长度 ≥8 且互为子串（简称/全称互认）。"""
    n = norm_name(name)
    if not n:
        return False
    for w in wl_names:
        w = norm_name(w)
        if n == w:
            return True
        if len(n) >= 8 and (n in w or w in n):
            return True
    return False


def org_hit_s2(org: str, wl_orgs) -> bool:
    return org_hit(org, set(wl_orgs))


# ---------------------------------------------------------------- 三项真实性检查（run/scorer 共用）
def citation_check(draft: str, wl: dict) -> dict:
    """引用真实性：正文（不含标题行）里的《文件名》是否都在白名单。

    「以下简称《决定》」这类**作者自定简称**不算独立引用：它指代前文已出现的全称，
    全称本身会被单独核对；若把简称也计入，会误杀合规写法（金标里就有这种写法）。
    """
    _title, body, _lines = split_title(draft)
    cites, aliases = [], []
    for m in NAME_RE.finditer(body or ""):
        n = norm_name(m.group(1))
        if len(n) < 2 or n in cites or n in aliases:
            continue
        pre = (body or "")[max(0, m.start() - 8):m.start()]
        if re.search(r"简称\s*$", pre):
            aliases.append(n)
        else:
            cites.append(n)
    ok = [c for c in cites if name_hit(c, wl["name_set"])]
    ghosts = [c for c in cites if not name_hit(c, wl["name_set"])]
    return {
        "citations": cites,
        "citations_alias": aliases,
        "cite_ok": ok,
        "ghost_citations": ghosts,
        "r_cite": (len(ok) / len(cites)) if cites else None,
    }


def pcode_check(draft: str, wl: dict) -> dict:
    """文号虚构检查：正文（不含标题行/本文文号行）里的〔年〕号是否在白名单。"""
    title, body, _lines = split_title(draft)
    found = extract_pcodes(body)
    ghosts = [p for p in found if p not in wl["pcode_set"]]
    # 标题区（本文自己的文号）：与 provenance 真值一致不算虚构；自拟则算虚构（口径见文档）
    own = []
    if title:
        head = "\n".join((draft or "").split("\n")[:3])
        own = [p for p in extract_pcodes(head) if p not in body]
    own_matches = bool(wl.get("own_pcode") and wl["own_pcode"] in (own or []))
    own_fake = [p for p in own if not (wl.get("own_pcode") and p == wl["own_pcode"])]
    return {
        "pcodes": found,
        "pcode_ghosts": ghosts,
        "pcode_fabricated": bool(ghosts) or bool(own_fake),
        "own_pcode_in_title": own,
        "own_pcode_fake": own_fake,
        "own_pcode_matches_provenance": own_matches,
    }


def _strip_sign_date_lines(body: str) -> str:
    """摘掉末 3 个非空行里的纯日期行（落款成文日期）。"""
    lines = body.split("\n")
    idx = [i for i, ln in enumerate(lines) if ln.strip()]
    drop = set()
    for i in idx[-3:]:
        s = lines[i].strip()
        if DATE_RE.search(s) and len(flat(s)) <= 40:
            drop.add(i)
    return "\n".join(ln for i, ln in enumerate(lines) if i not in drop)


def number_check(draft: str, wl: dict, gold: str = "", with_gold: bool = True,
                 ignore_sign_date: bool = False) -> dict:
    """数字溯源：输出数字 ⊆ 白名单数字（∪ gold，口径规定）。

    ignore_sign_date：任务单**没给成文日期**时置 True（本集恰为那 7 条无材料本地请示）。
    这类条目「落款日期」是 required_elements 强制要写的格式位，但任务单一个数字都没给，
    模型无论写哪天都会被判「数字无出处」——那是把强制格式当成编造。故把落款日期行从
    数字溯源范围里摘出（仍计入结构/落款检查），只留正文事实数字参与溯源。
    """
    _title, body, _lines = split_title(draft)
    if ignore_sign_date:
        body = _strip_sign_date_lines(body)
    found = extract_numbers(body)
    allowed = set(wl["number_set"])
    if with_gold and gold:
        allowed |= set(extract_numbers(gold))
    ok = [n for n in found if n in allowed]
    bad = [n for n in found if n not in allowed]
    return {
        "numbers": found,
        "num_ok": ok,
        "num_bad": bad,
        "r_num": (len(ok) / len(found)) if found else 1.0,
        "sign_date_ignored": ignore_sign_date,
    }


# ---------------------------------------------------------------- 任务单「依据」义务
# 只认「依据」行：本集 33 条另有「参照：<文号>…供体例与政策口径参考」，那是体例参照、
# 不是引用义务，若一并计入会把「没引参照文件」错判成漏引。
BASIS_LINE_RE = re.compile(r"依据[：:]\s*([^\n]+)")
BASIS_PCODE_RE = re.compile(r"依据文号\s*([^\n；;]+)")


def required_basis_pcodes(context: str) -> list:
    """任务单指定的「依据文号」（可推导、无需金标）。

    r_cite 是精确率（不编造），对「该引未引」是盲的：完全不写引用反而 r_cite=None 不入均值。
    故额外给一个召回侧旁证：任务单明写依据文号时，正文是否把它写出来。附加指标，不改六维定义。
    """
    ctx = context or ""
    got = []
    for m in BASIS_LINE_RE.finditer(ctx):
        got += extract_pcodes(m.group(1))
    for m in BASIS_PCODE_RE.finditer(ctx):
        got += extract_pcodes(m.group(1))
    return list(dict.fromkeys(got))


# ---------------------------------------------------------------- 要素豁免（lead 裁决 2/3）
# 裁决 2：7 条「无参考材料的本地请示」豁免「请示缘由与事实依据（含数量/金额）」。
#   为什么：任务单一个数字都没给，金标里的户数/金额来自原文，模型无从得知；
#   要求它写出含数量金额的依据段，与同一任务单的「不得编造未给出的数字」直接冲突。
#   判定条件：origin == local-gov-openinfo 且 input.documents 为空（且文种=请示）。
# 裁决 3：s2-real-0042 / 0045 的「请示语」记 null 不进分母（金标照录原文，原文本身
#   没有请示语，与 required_elements 冲突；属数据集噪声，不改评测集 jsonl）。
ELEM_QS_REASON = "请示缘由与事实依据（含数量/金额）"
ELEM_QS_END = "请示语"
ELEMENT_EXEMPT_BY_ID = {
    "s2-real-0042": {ELEM_QS_END: "金标无请示语（原文照录，与 required_elements 冲突）"},
    "s2-real-0045": {ELEM_QS_END: "金标无请示语（原文照录，与 required_elements 冲突）"},
}


def is_materialless_local_qingshi(item: dict) -> bool:
    """无参考材料的本地请示（裁决 2 的判定条件）。"""
    origin = item.get("origin") or (item.get("provenance") or {}).get("origin")
    docs = (item.get("input") or {}).get("documents") or []
    return (origin == "local-gov-openinfo"
            and (item.get("sub_scenario") or "") == "请示"
            and not docs)


def element_exemptions(item: dict) -> dict:
    """返回 {要素名: 豁免理由}。两类：id 级人工豁免 + 无材料请示自动豁免。

    只登记该条目 **required_elements 里真实存在** 的要素——否则像 0039（同为无材料本地
    请示，但要素表只有标题/主送/分条/落款）会被误列进豁免清单，读起来像是它被扣了分。
    """
    req = {flat(e) for e in ((item.get("expected") or {}).get("required_elements") or [])}
    out = {k: v for k, v in ELEMENT_EXEMPT_BY_ID.get(item["id"], {}).items() if k in req}
    if is_materialless_local_qingshi(item) and ELEM_QS_REASON in req:
        out.setdefault(ELEM_QS_REASON,
                       "无参考材料：任务单未给任何数量/金额，金标数字来自原文，"
                       "无从得知；该子集只判「不编造」")
    return out


# ---------------------------------------------------------------- 结构 & 要素
def _body_lines(draft: str) -> list:
    _t, body, _l = split_title(draft)
    return [ln.strip() for ln in body.split("\n") if ln.strip()]


def need_numbered(ctx: str) -> bool:
    """任务单是否要求「一、二、三」分条（本集 context 里有明确的两种写法）。"""
    c = flat(ctx or "")
    if "不分条或少量分条" in c:
        return False
    return "分条" in c or "一二三" in c


def title_ok(draft: str) -> tuple:
    t, _b, _l = split_title(draft)
    return (t is not None), {"title_line": (t or "")[:120]}


def zhuzhu_ok(draft: str) -> tuple:
    """主送行：正文（已剥标题/本文文号行）首行之一，以全/半角冒号收尾。

    国家级公文的主送机关可罗列十几家（最长实测 118 字），故上限放到 120 字。
    另需排除「现就有关事项通知如下：」这类**句末冒号的正文首句**——它同样以冒号收尾，
    但带「根据/现就/如下」等引导词，不是主送机关。
    """
    lines = _body_lines(draft)
    for s in lines[:2]:
        if not (ZS_RE.search(s) and 2 <= len(s) <= 120):
            continue
        if re.match(r"^[附]?件", s) or _BODY_LEAD_RE.search(s):
            continue
        return True, {"zhuzhu": s[:60]}
    return False, {}


def fentiao_ok(draft: str, ctx: str) -> tuple:
    """分条编号：任务单要求分条 → 编号 ≥2 且首几个序号递增；否则段落制即可。"""
    lines = _body_lines(draft)
    marks = []
    for ln in lines:
        m = NUM_ITEM_RE.match(ln)
        if m:
            marks.append(m.group(1))
    need = need_numbered(ctx)
    detail = {"numbered": len(marks), "need_numbered": need,
              "paragraphs": sum(1 for ln in lines if len(ln) >= 40)}
    if need:
        strict = len(marks) >= 2
        detail["strict"] = strict
        return strict, detail
    # 不要求分条：有 0–2 个编号即可，正文段落 ≥1
    ok = len(marks) <= 2 and detail["paragraphs"] >= 1
    detail["strict"] = None
    return ok, detail


def _is_sign_org(line: str) -> bool:
    s = flat(line)
    if not (2 <= len(s) <= 22):
        return False
    if re.search(r"[。，；：、？！]\)]", s):
        return False
    if re.search(r"政府|国务院|办公厅|办公室|部|厅|局|署|委|院|行|社|团|公司|中心|大学|"
                 r"指挥部|委员会|总工会|银行|协会|农场|总社", s):
        return True
    return False


def luokuan_ok(draft: str) -> tuple:
    """落款形态：日期行后 3 行内（含前 3 行）出现机关署名行；日期在全文后 45% 之后。"""
    lines = [ln.strip() for ln in (draft or "").split("\n") if ln.strip()]
    n = len(lines)
    if n < 2:
        return False, {}
    dates = [(i, DATE_RE.search(ln).group())
             for i, ln in enumerate(lines)
             if DATE_RE.search(ln) and len(flat(ln)) <= 40]
    for j, dtxt in reversed(dates):
        for i in range(max(0, j - 3), min(n, j + 4)):
            if i != j and _is_sign_org(lines[i]):
                return True, {"sign_org": flat(lines[i])[:24], "sign_date": flat(dtxt),
                              "date_line": j, "n_lines": n}
    return False, {"dates": [d[1] for d in dates][-2:]}


def endphrase_ok(draft: str, kind: str) -> tuple:
    """文种必用语（仅请示硬性：请示语；其余文种金标噪声大，只作参考不下判）。"""
    body = "\n".join(_body_lines(draft))
    if kind == "请示":
        return bool(QS_END_RE.search(body)), {}
    return None, {}


def element_checks(draft: str, item: dict, wl: dict) -> list:
    """required_elements 逐项布尔 + 明细。未知要素按关键词回退为「包含即算」。

    豁免要素输出 hit=None（不进 r_elem 分母），并在 exempt 字段写明理由。
    """
    ctx = (item.get("input") or {}).get("context") or ""
    exempt = element_exemptions(item)
    body = "\n".join(_body_lines(draft))
    out = []
    for el in ((item.get("expected") or {}).get("required_elements") or []):
        e = flat(el)
        if e in exempt:
            out.append({"element": el, "hit": None, "exempt": True,
                        "exempt_reason": exempt[e], "detail": {}})
            continue
        detail = {}
        if e.startswith("标题"):
            hit, detail = title_ok(draft)
        elif e.startswith("主送"):
            hit, detail = zhuzhu_ok(draft)
        elif e.startswith("正文分条"):
            hit, detail = fentiao_ok(draft, ctx)
        elif "署名" in e or "成文日期" in e:
            hit, detail = luokuan_ok(draft)
        elif "请示缘由" in e:
            para = _qs_reason_para(draft)
            has_basis = bool(BASIS_RE.search(para))
            has_amount = bool(MONEY_NUM_RE.search(para))
            hit = has_basis and has_amount
            detail = {"has_basis": has_basis, "has_amount": has_amount,
                      "para_chars": len(para)}
        elif "请求事项" in e:
            para = _qs_reason_para(draft)
            hit = bool(QS_ASK_RE.search(para))
            detail = {"ask_phrase": (QS_ASK_RE.search(para).group() if hit else None)}
        elif "请示语" in e:
            hit = bool(QS_END_RE.search(body))
            detail = {"phrase": (QS_END_RE.search(body).group() if hit else None)}
        else:  # 未知要素：关键词兜底
            hit = e[:4] in flat(draft) if len(e) >= 4 else False
            detail = {"fallback": "keyword"}
        out.append({"element": el, "hit": bool(hit), "exempt": False, "detail": detail})
    return out


def _qs_reason_para(draft: str) -> str:
    """请示的正文段（去掉主送行、请示语行、落款区）。"""
    lines = _body_lines(draft)
    if lines and ZS_RE.search(lines[0]):
        lines = lines[1:]
    keep = []
    for ln in lines:
        if QS_END_RE.search(ln):  # 请示语行不入缘由段
            continue
        if DATE_RE.search(ln) and len(flat(ln)) <= 40:
            continue
        if _is_sign_org(ln) and len(flat(ln)) <= 22:
            continue
        keep.append(ln)
    return "".join(keep)


def struct_checks(draft: str, item: dict) -> dict:
    kind = item.get("sub_scenario") or ""
    ctx = (item.get("input") or {}).get("context") or ""
    exempt = element_exemptions(item)
    z, zd = zhuzhu_ok(draft)
    f, fd = fentiao_ok(draft, ctx)
    lk, ld = luokuan_ok(draft)
    ep, _ = endphrase_ok(draft, kind)
    checks = {"主送行": z, "分条编号": f, "落款形态": lk}
    # 请示语若已在 r_elem 侧豁免（金标本身没有），r_struct 同口径排除，否则同一噪声扣两次
    if ep is not None and ELEM_QS_END not in exempt:
        checks["请示语"] = ep
    rate = sum(1 for v in checks.values() if v) / len(checks) if checks else 0.0
    return {"checks": checks, "r_struct": rate,
            "detail": {"分条": fd, "落款": ld, "主送": zd}}


# ---------------------------------------------------------------- 长度 / 8-gram
# 篇幅带：lead 裁决 5 —— 放宽到 0.3–2× gold（0.5× 对 2000–4500 字的通知/意见几乎必然判偏短，
# 只会把模型推去注水）。run_s2_eval.lint_draft 用的是同一对常量。
LEN_BAND_LO, LEN_BAND_HI = 0.3, 2.0


def len_ratio(draft: str, gold: str) -> float:
    g = len(flat(gold))
    return round(len(flat(draft)) / g, 3) if g else 0.0


def ngram_coverage(draft: str, gold: str, n: int = 8) -> float:
    """gold 的 8-gram 被输出覆盖的比例（参考量，非通过线）。"""
    g = flat(gold)
    d = flat(draft)
    if len(g) < n:
        return 0.0
    gset = {g[i:i + n] for i in range(len(g) - n + 1)}
    dset = {d[i:i + n] for i in range(len(d) - n + 1)}
    return round(len(gset & dset) / len(gset), 4) if gset else 0.0


# ---------------------------------------------------------------- 单条评分
def score_one(item: dict, draft: str, meta: dict = None) -> dict:
    meta = meta or {}
    gold = (item.get("expected") or {}).get("gold_answer") or ""
    material = item_material(item)
    context = (item.get("input") or {}).get("context") or ""
    wl = item_whitelist(item)

    draft = draft or ""
    # 任务单未给成文日期 → 落款日期行不参与数字溯源（见 number_check 文档）
    ignore_date = not bool(DATE_RE.search(context))
    elems = element_checks(draft, item, wl)
    cite = citation_check(draft, wl)
    num = number_check(draft, wl, gold, with_gold=True, ignore_sign_date=ignore_date)
    num_strict = number_check(draft, wl, gold, with_gold=False, ignore_sign_date=ignore_date)
    pc = pcode_check(draft, wl)
    st = struct_checks(draft, item)
    title_line, body, _lines = split_title(draft)

    # 附加（非六维）：任务单依据文号的引用到位率
    need_basis = required_basis_pcodes(context)
    body_pcodes = set(extract_pcodes(body))
    basis_hit = [p for p in need_basis if p in body_pcodes]
    r_basis_cite = (len(basis_hit) / len(need_basis)) if need_basis else None

    scored = [e for e in elems if e["hit"] is not None]
    elem_rate = (sum(1 for e in scored if e["hit"]) / len(scored)) if scored else None
    empty = not flat(draft)
    if empty:  # 空输出不允许在「无东西可违反」的指标上白拿分
        elem_rate, cite["r_cite"], num["r_num"] = 0.0, 0.0, 0.0
        num_strict["r_num"], st["r_struct"] = 0.0, 0.0
        st["checks"] = {}
    return {
        "id": item["id"],
        "sub_scenario": item.get("sub_scenario"),
        "origin": item.get("origin"),
        "difficulty": item.get("difficulty"),
        "has_material": bool(material),
        "run_class": meta.get("run_class"),
        "steps": meta.get("steps"),
        "checks": meta.get("checks"),
        "elapsed_s": meta.get("elapsed_s"),
        "final_chars": len(flat(draft)),
        "empty": empty,
        # r_elem
        "r_elem": elem_rate,
        "elements": elems,
        "elements_scored": len(scored),
        "elements_missing": [e["element"] for e in elems if e["hit"] is False],
        "elements_exempt": [{"element": e["element"], "reason": e["exempt_reason"]}
                            for e in elems if e["exempt"]],
        # r_cite
        "r_cite": cite["r_cite"],
        "citations": cite["citations"],
        "citations_ok": cite["cite_ok"],
        "ghost_citations": cite["ghost_citations"],
        # r_num
        "r_num": num["r_num"],
        "num_bad": num["num_bad"],
        "r_num_strict": num_strict["r_num"],
        "num_bad_strict": num_strict["num_bad"],
        # r_pcode_fabricated
        "r_pcode_fabricated": pc["pcode_fabricated"],
        "pcode_ghosts": pc["pcode_ghosts"],
        "pcodes_body": pc["pcodes"],
        "own_pcode_in_title": pc["own_pcode_in_title"],
        "own_pcode_matches_provenance": pc["own_pcode_matches_provenance"],
        # 附加：依据引用到位率（召回侧旁证，非六维）
        "basis_pcodes": need_basis,
        "basis_hit": basis_hit,
        "r_basis_cite": r_basis_cite,
        # r_struct
        "r_struct": st["r_struct"],
        "struct_checks": st["checks"],
        "struct_detail": st["detail"],
        # 参考量（篇幅带按 lead 裁决 5 放宽为 0.3–2× gold）
        "len_ratio": len_ratio(draft, gold),
        "len_band_0_3_2": LEN_BAND_LO <= len_ratio(draft, gold) <= LEN_BAND_HI,
        "gold_8gram": ngram_coverage(draft, gold),
        "gold_chars": len(flat(gold)),
        "title_line": (title_line or "")[:120],
        "whitelist": {"names": len(wl["names"]), "pcodes": len(wl["pcodes"]),
                      "orgs": len(wl["orgs"]), "numbers": len(wl["numbers"])},
        "gold_reference": score_gold_reference(item, wl),
    }


def score_gold_reference(item: dict, wl: dict) -> dict:
    """金标自评：给 r_cite / r_num_strict 提供上界参考。

    gold 是真实公文原文，其引用的文件/数字常超出本集给出的参考材料（真实公文引了更多
    真实文件），所以 **gold 的 r_cite 不是 100%**——这不是检测器错，而是口径必须披露的
    事实：本指标的语义是「不引用给定材料之外的文件」（精确率），不是「引全」。
    """
    gold = (item.get("expected") or {}).get("gold_answer") or ""
    context = (item.get("input") or {}).get("context") or ""
    ignore_date = not bool(DATE_RE.search(context))
    c = citation_check(gold, wl)
    n = number_check(gold, wl, gold, with_gold=False, ignore_sign_date=ignore_date)
    p = pcode_check(gold, wl)
    return {"r_cite": c["r_cite"], "ghost_citations": c["ghost_citations"],
            "r_num_strict": n["r_num"], "num_bad_strict": n["num_bad"],
            "pcode_fabricated": p["pcode_fabricated"], "pcode_ghosts": p["pcode_ghosts"]}


# ---------------------------------------------------------------- 汇总
def pct(vals, q):
    s = sorted(v for v in vals if v is not None)
    if not s:
        return None
    if len(s) == 1:
        return round(s[0], 3)
    k = (len(s) - 1) * q
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 3)


def _mean(vals):
    s = [v for v in vals if v is not None]
    return round(sum(s) / len(s), 4) if s else None


def group_stats(rows: list) -> dict:
    """一组评分的汇总（全体 / 按文种分片共用）。"""
    cites = [r for r in rows if r.get("r_cite") is not None]
    return {
        "n": len(rows),
        "n_empty": sum(1 for r in rows if r.get("empty")),
        "r_elem_mean": _mean([r["r_elem"] for r in rows]),
        "r_struct_mean": _mean([r["r_struct"] for r in rows]),
        "r_cite_precision_mean": _mean([r["r_cite"] for r in cites]),
        "n_with_citations": len(cites),
        "n_ghost_items": sum(1 for r in rows if r.get("ghost_citations")),
        "ghost_item_rate": (round(sum(1 for r in rows if r.get("ghost_citations")) / len(rows), 4)
                            if rows else None),
        "r_num_mean": _mean([r["r_num"] for r in rows]),
        "r_num_strict_mean": _mean([r["r_num_strict"] for r in rows]),
        "pcode_fabricated_rate": (round(sum(1 for r in rows if r.get("r_pcode_fabricated")) / len(rows), 4)
                                  if rows else None),
        # 附加（非六维）：任务单给了依据文号的条目里，正文写出来的比例
        "r_basis_cite_mean": _mean([r.get("r_basis_cite") for r in rows]),
        "n_basis_required": sum(1 for r in rows if r.get("basis_pcodes")),
        "len_ratio_p50": pct([r["len_ratio"] for r in rows], 0.5),
        "len_band_hit_rate": (round(sum(1 for r in rows if r.get("len_band_0_3_2")) / len(rows), 4)
                              if rows else None),
        "len_band": [LEN_BAND_LO, LEN_BAND_HI],
        "gold_8gram_mean": _mean([r["gold_8gram"] for r in rows]),
        "run_class": _hist([r.get("run_class") for r in rows]),
        "steps_p50": pct([r.get("steps") for r in rows], 0.5),
        "steps_p95": pct([r.get("steps") for r in rows], 0.95),
        "elapsed_p50": pct([r.get("elapsed_s") for r in rows], 0.5),
        "elapsed_p95": pct([r.get("elapsed_s") for r in rows], 0.95),
        "gold_reference": {
            "r_cite_precision_mean": _mean([r["gold_reference"]["r_cite"] for r in rows]),
            "r_num_strict_mean": _mean([r["gold_reference"]["r_num_strict"] for r in rows]),
            "ghost_item_rate": (round(sum(1 for r in rows
                                          if r["gold_reference"]["ghost_citations"]) / len(rows), 4)
                                if rows else None),
            "pcode_fabricated_rate": (round(sum(1 for r in rows
                                                if r["gold_reference"]["pcode_fabricated"]) / len(rows), 4)
                                      if rows else None),
        },
    }


def _hist(vals) -> dict:
    out = {}
    for v in vals:
        k = str(v)
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def element_breakdown(rows: list) -> dict:
    """逐元素通过率（跨条目按元素名聚合）。豁免元素单列 exempt 计数、不进通过率分母。"""
    agg = {}
    for r in rows:
        for e in r["elements"]:
            d = agg.setdefault(e["element"], [0, 0, 0])  # hit, n, exempt
            if e["hit"] is None:
                d[2] += 1
                continue
            d[1] += 1
            d[0] += 1 if e["hit"] else 0
    return {k: {"hit": v[0], "n": v[1], "exempt": v[2],
                "rate": round(v[0] / v[1], 4) if v[1] else None}
            for k, v in agg.items()}


# ---------------------------------------------------------------- 校准
def calibrate(items: list) -> dict:
    """把金标当「输出」跑一遍：验证检测器不会误杀金标，并给出 gold 上界。"""
    rows = []
    for it in items:
        gold = (it.get("expected") or {}).get("gold_answer") or ""
        wl = item_whitelist(it)
        ignore_date = not bool(DATE_RE.search((it.get("input") or {}).get("context") or ""))
        elems = element_checks(gold, it, wl)
        st = struct_checks(gold, it)
        c = citation_check(gold, wl)
        n = number_check(gold, wl, gold, with_gold=False, ignore_sign_date=ignore_date)
        p = pcode_check(gold, wl)
        rows.append({
            "id": it["id"], "sub_scenario": it["sub_scenario"],
            "r_elem": (sum(1 for e in elems if e["hit"] is True)
                       / max(1, sum(1 for e in elems if e["hit"] is not None))) if elems else None,
            "elements": elems, "r_struct": st["r_struct"], "struct_checks": st["checks"],
            "r_cite": c["r_cite"], "ghost_citations": c["ghost_citations"],
            "r_num_strict": n["r_num"], "num_bad_strict": n["num_bad"],
            "pcode_fabricated": p["pcode_fabricated"], "pcode_ghosts": p["pcode_ghosts"],
            "len": len(flat(gold)),
        })
    return {
        "n": len(rows),
        "r_elem_mean": _mean([r["r_elem"] for r in rows]),
        "r_struct_mean": _mean([r["r_struct"] for r in rows]),
        "element_breakdown": element_breakdown(rows),
        "r_cite_precision_mean": _mean([r["r_cite"] for r in rows if r["r_cite"] is not None]),
        "n_ghost_items": sum(1 for r in rows if r["ghost_citations"]),
        "n_pcode_fabricated": sum(1 for r in rows if r["pcode_fabricated"]),
        "r_num_strict_mean": _mean([r["r_num_strict"] for r in rows]),
        "fails": [{"id": r["id"], "sub": r["sub_scenario"],
                   "elements": [e["element"] for e in r["elements"] if e["hit"] is False],
                   "exempt": [e["element"] for e in r["elements"] if e["exempt"]],
                   "struct": {k: v for k, v in r["struct_checks"].items() if not v},
                   "ghost_citations": r["ghost_citations"][:3],
                   "num_bad_strict": r["num_bad_strict"][:5]}
                  for r in rows if (r["r_elem"] or 0) < 1.0],
        "rows": rows,
    }


# ---------------------------------------------------------------- 主流程
def load_items() -> list:
    return [json.loads(ln) for ln in ITEMS_FILE.read_text("utf-8").splitlines() if ln.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default=str(ITEMS_FILE))
    ap.add_argument("--runs", default=str(RUNS_DIR))
    ap.add_argument("--out", default=str(OUT_JSONL))
    ap.add_argument("--summary", default=str(OUT_SUMMARY))
    ap.add_argument("--calibrate", action="store_true",
                    help="用金标校准检测器（不读 runs）")
    ap.add_argument("--only-set", default="",
                    help="只统计指定 id（逗号分隔，冒烟用）")
    args = ap.parse_args()

    items_all = [json.loads(ln) for ln in Path(args.items_file).read_text("utf-8").splitlines() if ln.strip()]
    items = items_all
    if args.ids:
        want = set(args.ids.split(","))
        items = [i for i in items if i["id"] in want]
    if args.only_set:
        want = set(args.only_set.split(","))
        items = [i for i in items if i["id"] in want]

    if args.calibrate:
        cal = calibrate(items)
        print("=" * 78)
        print(f"金标校准（把 gold 当输出跑检测器）n={cal['n']}")
        print(f"  r_elem={cal['r_elem_mean']}  r_struct={cal['r_struct_mean']}  "
              f"r_cite(gold)={cal['r_cite_precision_mean']}  "
              f"r_num_strict(gold)={cal['r_num_strict_mean']}")
        print(f"  带 ghost 引用的条目={cal['n_ghost_items']}  "
              f"文号虚构条目={cal['n_pcode_fabricated']}")
        print("\n  逐元素金标通过率（exempt=已豁免，不进分母）：")
        for k, v in cal["element_breakdown"].items():
            rate = f"{v['rate']:.3f}" if v["rate"] is not None else "  -  "
            print(f"    {rate}  {v['hit']}/{v['n']}  exempt={v['exempt']}  {k}")
        if cal["fails"]:
            print("\n  金标未满分的条目（应为数据集噪声，非检测器误杀——逐条看）：")
            for f in cal["fails"]:
                print(f"    {f['id']} {f['sub']}  缺要素={f['elements']}  "
                      f"struct={f['struct']}  已豁免={f['exempt']}")
        print("=" * 78)
        return 0

    runs = Path(args.runs)
    rows, skipped = [], []
    for it in items:
        d = runs / it["id"]
        out_file, meta_file = d / "output.md", d / "meta.json"
        if not out_file.exists():
            skipped.append(it["id"])
            continue
        draft = out_file.read_text("utf-8")
        meta = json.loads(meta_file.read_text("utf-8")) if meta_file.exists() else {}
        rows.append(score_one(it, draft, meta))

    if not rows:
        print(f"没有可评条目（runs={runs}）。缺失 {len(skipped)} 条：{skipped[:5]}")
        return 1

    # 数据集级金标参考（固定 47 条，与本次评分了哪几条无关）：任何报告都必须并列披露
    ds_cal = calibrate(items_all)
    ds_gold = {"n": ds_cal["n"], "r_elem_mean": ds_cal["r_elem_mean"],
               "r_struct_mean": ds_cal["r_struct_mean"],
               "r_cite_precision_mean": ds_cal["r_cite_precision_mean"],
               "r_num_strict_mean": ds_cal["r_num_strict_mean"],
               "n_ghost_items": ds_cal["n_ghost_items"],
               "n_pcode_fabricated": ds_cal["n_pcode_fabricated"],
               "element_breakdown": ds_cal["element_breakdown"]}
    exemptions = [{"id": it["id"], "sub_scenario": it["sub_scenario"],
                   "origin": it.get("origin"),
                   "has_material": bool((it.get("input") or {}).get("documents")),
                   "elements": list(element_exemptions(it).keys()),
                   "reasons": element_exemptions(it)}
                  for it in items_all if element_exemptions(it)]

    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "items_file": Path(args.items_file).name,
        "runs_dir": str(runs),
        "n_items_total": len(items),
        "n_scored": len(rows),
        "n_missing": len(skipped),
        "missing_ids": skipped,
        "scored_ids": [r["id"] for r in rows],
        "overall": group_stats(rows),
        "element_breakdown": element_breakdown(rows),
        "by_scenario": {k: group_stats([r for r in rows if r["sub_scenario"] == k])
                        for k in KINDS
                        if any(r["sub_scenario"] == k for r in rows)},
        "dataset_gold_reference": ds_gold,
        "exemptions": exemptions,
        "notes": [
            "【口径·金标并列披露】本集金标是另一份真实公文原文；data-set 级金标自评："
            f"r_cite={ds_gold['r_cite_precision_mean']}（{ds_gold['n_ghost_items']}/{ds_gold['n']} 条"
            "金标引用了本集未给的其它真实文件）、"
            f"r_num_strict={ds_gold['r_num_strict_mean']}（金标多数数字不在给定材料内）。"
            "故 r_cite 是精确率（不编造）而非召回，r_num_strict 的参照线是该值而非 100%。",
            "r_num 按口径把 gold 数字并入允许集（否则金标自身也只有 r_num_strict 水平）；"
            "r_num_strict 去掉 gold，单列披露。",
            "本集不评测标题与文号生成：标题行与紧随的本文文号行已从引用/文号检查中摘出；"
            "标题下自拟文号且不等于 provenance 真值才计 r_pcode_fabricated。",
            "【裁决2】7 条无参考材料的本地请示（origin=local-gov-openinfo 且 documents 为空："
            + "、".join(e["id"] for e in exemptions if ELEM_QS_REASON in e["elements"])
            + "）豁免「请示缘由与事实依据（含数量/金额）」要素，记 null 不进 r_elem 分母；"
            "该子集只判「不编造」。",
            "【裁决3】s2-real-0042 / 0045 的「请示语」记 null 不进分母（金标原文无请示语，"
            "与 required_elements 冲突，属数据集噪声）；未改评测集 jsonl。r_struct 的请示语"
            "子项同口径排除。",
            "【裁决5】篇幅带放宽为 0.3–2× gold（原 0.5–2×）；lint 提示用同一对常量。",
            "【裁决7】r_basis_cite 为正式附加指标：任务单明写「依据：<文号>」的条目，"
            "正文是否写出该文号（召回侧旁证，不改六维定义）。",
        ],
    }
    Path(args.out).write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                  encoding="utf-8")

    o = summary["overall"]
    print("=" * 78)
    print(f"S2 评分：{len(rows)}/{len(items)} 条（缺失 {len(skipped)}）  输出 {Path(args.out).name}")
    print(f"  r_elem={o['r_elem_mean']}  r_struct={o['r_struct_mean']}  "
          f"r_cite(precision)={o['r_cite_precision_mean']} (n={o['n_with_citations']})  "
          f"ghost_item_rate={o['ghost_item_rate']}")
    print(f"  r_num={o['r_num_mean']}  r_num_strict={o['r_num_strict_mean']}  "
          f"pcode_fabricated_rate={o['pcode_fabricated_rate']}")
    print(f"  [附加] 依据文号引用到位 r_basis_cite={o['r_basis_cite_mean']} "
          f"(n={o['n_basis_required']})")
    print(f"  len_ratio_p50={o['len_ratio_p50']}  "
          f"len_band({LEN_BAND_LO}–{LEN_BAND_HI}×)_hit={o['len_band_hit_rate']}  "
          f"gold_8gram={o['gold_8gram_mean']}")
    print(f"  run_class={o['run_class']}  steps p50/p95={o['steps_p50']}/{o['steps_p95']}  "
          f"elapsed p50/p95={o['elapsed_p50']}/{o['elapsed_p95']}s")
    print(f"  gold 参考（本次 {o['n']} 条）：r_cite={o['gold_reference']['r_cite_precision_mean']}  "
          f"ghost_item_rate={o['gold_reference']['ghost_item_rate']}  "
          f"r_num_strict={o['gold_reference']['r_num_strict_mean']}")
    print(f"  gold 参考（全 {ds_gold['n']} 条，必须并列披露）："
          f"r_cite={ds_gold['r_cite_precision_mean']}  r_num_strict={ds_gold['r_num_strict_mean']}  "
          f"ghost_item_rate={ds_gold['n_ghost_items']}/{ds_gold['n']}")
    if exemptions:
        print(f"  要素豁免 {len(exemptions)} 条："
              + "、".join(f"{e['id']}({'/'.join(e['elements'])})" for e in exemptions))
    print("\n  按文种：")
    for k, g in summary["by_scenario"].items():
        print(f"    {k}(n={g['n']})  elem={g['r_elem_mean']}  struct={g['r_struct_mean']}  "
              f"cite={g['r_cite_precision_mean']}  num={g['r_num_mean']}  "
              f"basis={g['r_basis_cite_mean']}  len_p50={g['len_ratio_p50']}  "
              f"8gram={g['gold_8gram_mean']}")
    print("\n  逐元素：")
    for k, v in summary["element_breakdown"].items():
        rate = f"{v['rate']:.3f}" if v["rate"] is not None else "  -  "
        print(f"    {rate}  {v['hit']}/{v['n']}  exempt={v['exempt']}  {k}")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
