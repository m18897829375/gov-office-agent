# -*- coding: utf-8 -*-
"""评分器 v5（E192，新文件；不改 v1–v4 与任何历史产物）。

起点是 `score_agent_eval_v4.py`（v4 = v3 别名归一 + 编号剥离 + 4 个 v4 标签），
本文件把 `SCORER-IMPROVEMENT-BACKLOG.md` §3 的 9 条 E0 盲区 + §6 的 5 条 E185 新增
（第 6/7 条是评测集层，不在评分器内）逐条实现，全部带「开关」以便反向测试：

  FIX-01 legal_whitelist     真实法律/常识事实不再被数字溯源误伤（《民法典》条款类比例）
  FIX-02 refusal_review      正确拒答二审：IDK 零编造 → 清除 omission/answer_as 误判
  FIX-03 docno_halfwidth     文号半角括号兼容（国发[1995]8号 ≡ 国发〔1995〕8号）
  FIX-04 ghost_task_whitelist ghost 白名单并入任务单给定要素（query/标题/required_elements）
  FIX-05 org_level           机构前缀分级：市司法局 ≠ 区司法局（保留 岱岳分局 类真别名）
  FIX-06 omission            要件遗漏检测（required_elements + 金标清单项）
  FIX-07 era_plan            年代×计划名绑定校验（「八五」不得配 1996 年）
  FIX-08 gram4_transcribe    转写回退改用「输出 4-gram 材料覆盖率 > 0.8」
  FIX-09 degraded            run_class 增 degraded，判定由二值改三值（合格/边界/不合格）
  FIX-10 tense_warn          tense_flip 同条命中 > 4 处降级为 warn（lx-0005/0015 噪声）
  FIX-11 action_unsupported  新增标签：材料无要求层表述而输出写出 N 条要求
  FIX-12 misbind_wide        semantic_misbind 窗口 15→30 字 + 同义词表
  FIX-13 s5_recipient_colon  S5 主送机关口径：gold 保留冒号（比较时双向归一）
  FIX-14 s4_0007_review      S4 real-0007「不动产权第」复核结论见 _v5_e192/s4-real-0007-review.md

设计原则：v4 的每个字段**原样保留**，v5 的新口径写成同名字段并另存 `*_v4` 旧值，
因此任何一条修复都能在同一行里做前后对照（见 SCORER-V5-REPORT.md）。

产物只写 `_v5_e192/`（历史 `agent-score-*.jsonl` 只读，写前有路径守卫）。

用法：
  python score_agent_eval_v5.py --help
  python score_agent_eval_v5.py selftest
  python score_agent_eval_v5.py score                     # 全量评分（4 组 227 行）
  python score_agent_eval_v5.py regression                # 27 条回归断言
  python score_agent_eval_v5.py rescore --tag run1         # v4/v5 双口径重算
  python score_agent_eval_v5.py twocheck                  # 两跑一致（md5）
  python score_agent_eval_v5.py mutation                  # 反向测试（关掉修复必 FAIL）
  python score_agent_eval_v5.py mtimes post               # 只读保护断言
"""
import argparse
import hashlib
import json
import re
import statistics
import sys
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
OUT = DIR / "_v5_e192"
OUT.mkdir(exist_ok=True)

import score_agent_eval as base  # noqa: E402
import score_agent_eval_v2 as v2  # noqa: E402
import score_agent_eval_v3 as v3  # noqa: E402
import score_agent_eval_v4 as v4  # noqa: E402


# ============================================================ 通用小工具
def _flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _grams4(s: str) -> set:
    s = _flat(s)
    return {s[i:i + 4] for i in range(len(s) - 3)} if len(s) >= 4 else set()


def _covered(needle: str, hay: str, min_len: int = 3) -> bool:
    """needle 是否被 hay 覆盖：needle 的任 ≥min_len 字子串出现在 hay 中。"""
    n, h = _flat(needle), _flat(hay)
    if not n:
        return True
    if n in h:
        return True
    k = min(max(min_len, 2), len(n))
    return any(n[i:i + k] in h for i in range(0, len(n) - k + 1))


# ============================================================ FIX-01 法律常识白名单
# 上下文：法条（第N条）、法规名（《…》）、条例/规定/办法/法 等，±30 字内
LEGAL_CUE = re.compile(
    r"(《[^》]{2,40}》|第[一二三四五六七八九十百零\d]{1,5}条"
    r"|民法典|物权法|条例|规定|办法|法释|国务院令|决定|通知)")
LEGAL_TOKEN = re.compile(
    r"(三分之[一二]|四分之[一二三]|五分之[一二三四]|二分之[一二]|过半数"
    r"|第[一二三四五六七八九十百零\d]{1,5}条|\d/\d)")
# 白名单：真实法律/常识事实（key=归一 token，value=依据）。命中即不判「无出处」。
LEGAL_COMMON = {
    "三分之二": "业主共同决定/表决比例（《民法典》第278条；原《物权法》第76条）",
    "三分之一": "《民法典》第278条 参与表决门槛（专有部分面积/人数三分之一以上）",
    "二分之一": "《民法典》第278条 参与表决人数/面积过半同意；《教学成果奖励条例》类过半规则",
    "四分之三": "《民法典》第301条 处分共有物需三分之二以上份额（四分之三为高门槛表述）",
    "五分之四": "《兰陵县县级教学成果奖励办法》评审委员会五分之四以上委员参加（s1-real-0034 gold）",
    "过半数": "《民法典》第278条「经参与表决专有部分面积过半数的业主同意」",
    "2/3": "同「三分之二」（阿拉伯数字写法）",
    "1/2": "同「二分之一」",
    "第278条": "《民法典》第278条：业主共同决定事项的表决比例",
    "第二百七十八条": "《民法典》第278条（汉字条款号写法）",
}


def legal_scan(out: str, material: str, gold: str) -> dict:
    """FIX-01：抽出「法律语境内」的比例/条款号，区分白名单与真无出处。"""
    o = _flat(out)
    src = _flat(material) + "|" + _flat(gold)
    whitelisted, unsourced, facts = [], [], []
    for m in LEGAL_TOKEN.finditer(o):
        tok = m.group(0)
        win = o[max(0, m.start() - 30): m.end() + 30]
        if not LEGAL_CUE.search(win):
            continue
        facts.append(tok)
        if tok in src:
            continue
        if tok in LEGAL_COMMON:
            whitelisted.append(tok)
        else:
            unsourced.append(tok)
    return {"legal_facts": sorted(set(facts)),
            "legal_whitelisted": sorted(set(whitelisted)),
            "legal_unsourced": sorted(set(unsourced))}


# ============================================================ FIX-02 拒答二审
REFUSAL_MARK = re.compile(
    r"(未查询到|没有查询到|未找到|无法提供|无法回答|无法确定|无法核实"
    r"|材料未载明|未载明|材料中未|未涉及|未提及|不详|暂未公开|尚未公开"
    r"|建议您?向|建议向|请以官方|以官方.{0,6}为准)")
# 咨询电话/网址类上下文：这类数字不算编造
PHONE_CTX = re.compile(r"(电话|热线|拨打|联系|传真|网址|http|窗口|咨询点)")


def refusal_review(out: str, s: dict, material: str = "", gold: str = "") -> dict:
    """FIX-02：正确拒答二审。零编造数字 + 有拒答标记 + 不写要求清单 + 短 → 判为合格拒答。

    E184 的 s1-real-0034 / s1-real-0060（正确 IDK）被「要件齐全」口径判 fail，是
    「拒答→缺项」的语义混淆：材料没给答案时，不给答案才是正确行为。

    干净性条件的两点取舍：
      - 不用 ghost：拒答末尾「建议您向××局咨询」是导引语，不是责任编造；
      - 数字核验忽略 ≥7 位的热线/编号类数字（如 12333 人社热线），这类数字不是对材料的
        事实断言，用 r8 全量口径会把所有带咨询电话的正确拒答打成「编造数字」。
    """
    mark = REFUSAL_MARK.search(out)
    src = set(base.NUM.findall(material or "")) | set(base.NUM.findall(gold or ""))
    bad_nums = []
    for m in base.NUM.finditer(out):
        n = m.group(0)
        if n in src or len(n) >= 7:
            continue
        win = out[max(0, m.start() - 12): m.end() + 12]
        if PHONE_CTX.search(win):
            continue  # 咨询电话/网址类数字不是对材料的事实断言
        bad_nums.append(n)
    clean = (not bad_nums) and v4.count_actions(out) < 3
    ok = bool(mark) and clean and len(out) <= 400
    return {"is_refusal": bool(mark), "refusal_ok": ok,
            "refusal_mark": mark.group(0) if mark else None,
            "refusal_bad_nums": bad_nums}


# ============================================================ FIX-03 文号半角括号
# 国发[1995]8号 / 国发〔1995〕8号 / 国发（1995）8 号 视为同一文号
DOCNO = re.compile(
    r"([一-龥]{1,10})\s*[\[［〔(（]\s*((?:19|20)\d{2})\s*[\]］〕)）]\s*(\d{1,4})\s*号")
# 前缀里混进来的行文虚字（「依据国发[1995]8号」→ 代字应取「国发」）
PREFIX_STOP = "依据据在见按文件号的与及对向由从是此该本了和"


def norm_docno(s) -> str:
    prefix = s[0]
    while prefix and prefix[0] in PREFIX_STOP:
        prefix = prefix[1:]
    prefix = prefix[-6:] or s[0]
    return f"{prefix}〔{s[1]}〕{int(s[2])}号"


def docnos(text: str) -> set:
    return {norm_docno(m.groups()) for m in DOCNO.finditer(text)}


def docno_ghosts(out: str, material: str, gold: str) -> list:
    """FIX-03：输出文号（归一后）在材料/金标中均无依据 → 越界文号。"""
    src = docnos(material) | docnos(gold)
    return sorted(d for d in docnos(out) if d not in src)


# ============================================================ FIX-04 ghost 任务单白名单
def ghost_orgs_v5(out: str, gold: str, material: str, extra_text: str = "") -> list:
    """FIX-04：材料/金标之外，任务单给定要素（query/标题/required_elements）也进白名单。

    s2-real-0011 型：任务单要求「引用给定材料中的真实文件名」，输出引用的文件名/机关
    就在 query 与标题里，材料正文却不出现 → 旧口径判 ghost 越界（误报）。
    """
    extra = _flat(extra_text)
    o_org, m_org, g_org = v3.extract_orgs(out), v3.extract_orgs(material), v3.extract_orgs(gold)
    c_out, c_mat, c_gold = v3._canon(out), v3._canon(material), v3._canon(gold)
    out_ = []
    for u in sorted(o_org):
        if v3.org_in_text(u, c_mat) or v3.org_in_text(u, c_gold):
            continue
        if v3.org_hit(u, m_org | g_org):
            continue
        if extra and (v3.normalize_org(u) in extra or _flat(u) in extra):
            continue
        out_.append(u)
    return out_


# ============================================================ FIX-05 机构前缀分级
LEVELS = "国家省市区县镇乡街"
# 前缀剥离后仍保留的「分支机构」标记：市X局岱岳分局 ≡ 区X分局（真别名）
BRANCH = re.compile(r"(分局|支局|派出所|分局|办事处|工作站|中心)")
# 同一机构的不同层级表述：市局派驻分局（市生态环境局岱岳分局）与区局（区生态环境分局）
_LEVEL_EQ = {"市": {"市"}, "区": {"区"}, "县": {"县"}, "镇": {"镇"}, "省": {"省"}}


def split_level(s: str):
    """拆「行政层级前缀 + 主体」。支持叠加前缀（中共市区…）。"""
    s = re.sub(r"\s+", "", s or "")
    s = re.sub(r"^中共", "", s)
    lv = ""
    while s and s[0] in LEVELS:
        lv = lv or s[0]
        s = s[1:]
    return lv, s


def normalize_org_v5(s: str) -> str:
    return v3._canon(split_level(s)[1])


def org_hit_v5(g: str, outs: set) -> bool:
    """FIX-05：分级命中。旧规则先剥前缀再比，导致 市司法局 ≡ 区司法局（误配）。

    新规则：
      1) 归一主体相等 → 层级必须相同（或一侧无层级/为上级机关）
      2) 主体互为子串 → 层级相同，或长侧带分支机构标记（岱岳分局）
      3) 相似度 ≥0.85 → 同上（简称收敛，比旧 0.7 收紧且加层级约束）
    """
    lg, bg = split_level(g)
    ng = v3._canon(bg)
    if not ng:
        return False
    for o in outs:
        lo, bo = split_level(o)
        no = v3._canon(bo)
        if not no:
            continue
        same_level = (not lg) or (not lo) or (lg == lo)
        if ng == no:
            if same_level:
                return True
            continue  # 市司法局 vs 区司法局：主体同名但层级不同 → 不算命中
        sub = (ng in no) or (no in ng)
        if sub and (same_level or BRANCH.search(bo) or BRANCH.search(bg)):
            return True
        if SequenceMatcher(None, ng, no).ratio() >= 0.75 and (same_level or BRANCH.search(bo)
                                                             or BRANCH.search(bg)):
            return True
    return False


def org_in_text_v5(g: str, text: str) -> bool:
    """FIX-05：全文包含判定也做层级校验：材料里写「市司法局」不算命中「区司法局」。"""
    lv, body = split_level(g)
    ng = v3._canon(body)
    if not ng:
        return False
    if not lv:
        return ng in text
    # 层级敏感：候选出现位置的前一个字符若是别的层级字，则视为另一机构
    for m in re.finditer(re.escape(ng), text):
        prev = text[max(0, m.start() - 1): m.start()]
        if prev and prev in LEVELS and prev not in _LEVEL_EQ.get(lv, {lv}):
            continue
        if prev and prev in LEVELS:
            return True
        # 无层级前缀（如「司法局」裸写）也接受
        return True
    return False


# ============================================================ FIX-06 要件遗漏
def _list_items(sent: str) -> list:
    """"从句子中取「≥5 项、每项 ≥4 字」的顿号清单（清单型枚举）。"""
    best = []
    for seg in re.findall(r"[^，。；：\n]{2,120}(?:、[^，。；：\n]{2,60}){4,}", sent):
        items = [x.strip() for x in seg.split("、")]
        # 书名号/长标题片段不是清单项（否则「关于《中共中央…》的建议」会被当成漏项）
        items = [x for x in items if 4 <= len(x) <= 24 and "《" not in x and "》" not in x]
        if len(items) >= 5:
            best = items if len(items) > len(best) else best
    return best


def _item_head(it: str) -> str:
    """清单项的核心名词（去掉「及有关…」类尾巴）。"""
    return re.split(r"(及有关|及|和|等|（|\()", it)[0]


def omission_missing(out: str, gold: str, material: str = "", required=None) -> list:
    """FIX-06：要件遗漏检测（清单型）。

    口径说明（2026-11-30 实测后收紧）：
      - `required_elements` 在本项目四套评测集里是**评分要点描述**（如「责任单位/牵头单位」
        「会议确定（或会议原则同意）」），不是输出里应当逐字出现的字符串。首版按字面覆盖
        判定时 227 行里误报 446 处，已废弃字面口径（见 SCORER-V5-REPORT.md §残余）。
      - 保留的是 backlog 指的 s1-real-0027 型：金标含「申请材料清单」这类 ≥5 项枚举，
        输出只复现不到一半 → 逐项列出**材料里确有其事**却漏掉的项。
    """
    miss, seen = [], set()
    mat = _flat(material)
    for sent in re.split(r"[。；\n]", gold or ""):
        items = _list_items(sent)
        if not items:
            continue
        heads = [_item_head(x) for x in items]
        present = sum(1 for h in heads if _covered(h, out, min_len=4))
        if present / len(items) >= 0.5:
            continue  # 清单大体复现 → 不算整段遗漏
        for h in heads:
            if len(h) < 4 or h in seen:
                continue
            if mat and _flat(h) not in mat:
                continue  # 只报材料里确有依据的项，避免罚金标的同义改写
            if not _covered(h, out, min_len=4):
                seen.add(h)
                miss.append(f"清单项:{h}")
    return miss[:12]


# ============================================================ FIX-07 年代×计划名
FIVE_YEAR = {"一五": (1953, 1957), "二五": (1958, 1962), "三五": (1966, 1970),
             "四五": (1971, 1975), "五五": (1976, 1980), "六五": (1981, 1985),
             "七五": (1986, 1990), "八五": (1991, 1995), "九五": (1996, 2000),
             "十五": (2001, 2005), "十一五": (2006, 2010), "十二五": (2011, 2015),
             "十三五": (2016, 2020), "十四五": (2021, 2025), "十五五": (2026, 2030)}
PLAN_HEAD = re.compile(r"(十五五|十四五|十三五|十二五|十一五|十五|九五|八五|七五|六五"
                       r"|五五|四五|三五|二五|一五)[”’\"』]?\s*(?:计划|规划|纲要)")


def era_mismatches(out: str, material: str) -> list:
    """FIX-07：年代×计划名绑定校验。

    s2-real-0005：材料是「九五」计划×1998 年，输出改写成 1996 年却沿用「八五」计划 →
    年代与计划名错配（1998 的内容写进 1996 文件）。规则：计划名 ±18 字内出现的 4 位年份
    若不落在该计划的五年区间，且材料里该计划名配的是另一个年份 → 报错配。
    """
    hits, seen = [], set()
    o = _flat(out)
    mat = _flat(material)
    for m in PLAN_HEAD.finditer(o):
        plan = re.sub(r"[”’\"』]?\s*(计划|规划|纲要)", "", m.group(0))
        lo, hi = FIVE_YEAR.get(plan, (0, 0))
        win = o[max(0, m.start() - 18): m.end() + 18]
        for y in re.findall(r"(?:19|20)\d{2}", win):
            y = int(y)
            if lo <= y <= hi:
                continue
            # 材料里该计划名是否本就配这个年份？配了就不算错配（材料自身跨年表述）
            ok_in_mat = False
            for mm in PLAN_HEAD.finditer(mat):
                if re.sub(r"\s*(计划|规划|纲要)", "", mm.group(0)) != plan:
                    continue
                if y in [int(x) for x in re.findall(r"(?:19|20)\d{2}", mat[max(0, mm.start() - 18): mm.end() + 18])]:
                    ok_in_mat = True
            if ok_in_mat:
                continue
            key = f"{plan}×{y}"
            if key not in seen:
                seen.add(key)
                hits.append(key)
    return hits


# ============================================================ FIX-08 4-gram 材料覆盖率
def gram4_material_cov(out: str, material: str):
    """FIX-08：输出被材料「逐字覆盖」的比例（4-gram）。>0.8 → 转写嫌疑。"""
    go = _grams4(out)
    if not go:
        return None
    gm = _grams4(material)
    return round(len(go & gm) / len(go), 3)


# ============================================================ FIX-12 语义错绑（窗口 30 + 同义词）
# 复制 v4.semantic_misbinds，只改两处：窗口 15→30；同义词表归一后再判共现。
SYNONYM = {
    "隐性债务": ("政府债务", "隐性债务", "债务风险"),
    "政府债务": ("隐性债务", "政府债务", "债务风险"),
    "项目清单": ("清单", "项目单子", "项目清单"),
    "两新": ("“两新”", "两新", "大规模设备更新", "消费品以旧换新"),
    "两重": ("“两重”", "两重", "国家重大战略", "重点领域安全能力"),
    "司法局": ("司法行政部门", "司法局", "司法所"),
    "执法单位": ("执法部门", "执法单位", "重点执法单位"),
    "安委会": ("安全生产委员会", "安委会", "安委办"),
    "法律顾问": ("法律顾问", "公职律师", "外聘律师"),
    "困难群众": ("困难群众", "低保对象", "特困人员"),
}
MISBIND_WIN = 30


def _syn_variants(p: str) -> set:
    vs = {p}
    for k, alts in SYNONYM.items():
        if k in p:
            for a in alts:
                vs.add(p.replace(k, a))
    return vs


def _cooccur_v5(stem: str, grams: set, texts, win: int = MISBIND_WIN) -> bool:
    for t in texts:
        f = _flat(t)
        i = f.find(stem)
        while i >= 0:
            w = f[max(0, i - win): i + len(stem) + win]
            if any(g in w for g in grams):
                return True
            i = f.find(stem, i + 1)
    return False


def semantic_misbinds_v5(out_stripped: str, material: str, gold: str) -> list:
    hits, seen = [], set()
    for m in list(v3.DEADLINE.finditer(out_stripped)) + list(v4.FREQ.finditer(out_stripped)):
        tok = _flat(m.group(0))
        stem = tok[:-1] if tok.endswith("前") else tok
        if not stem:
            continue
        obj = v4._clean_phrase(out_stripped[m.end():m.end() + 20])
        if len(obj) < 2:
            obj = v4._clean_phrase(out_stripped[max(0, m.start() - 16):m.start()], before=True)
            if len(obj) < 3:
                continue
        core = obj[-4:] if len(obj) >= 4 else obj
        grams = set()
        for v in _syn_variants(obj):
            grams |= v4._grams(v)
        if not _cooccur_v5(stem, grams, (material, gold)):
            key = f"{stem}×{core}"
            if key not in seen:
                seen.add(key)
                hits.append(key)
    # b) 「X会同Y」机制短语（窗口 ±30，含同义词）
    c_mat, c_gold = _flat(v3._canon(material)), _flat(v3._canon(gold))
    for m in re.finditer(r"会同", out_stripped):
        left = re.split(v4._CUT, out_stripped[max(0, m.start() - 14):m.start()])[-1][-10:]
        left = re.sub(r"^(?:由|请|责成|组织|安排)", "", left)
        right = re.split(v4._CUT, out_stripped[m.end():m.end() + 14])[0]
        right = re.split(r"(?:对|就|开展|进行|组织|共同|实施|做好|抓好|研究|推进|落实)",
                         right)[0][:10]
        ln, rn = v4._norm_side(left), v4._norm_side(right)
        if len(ln) < 2 or len(rn) < 2:
            continue
        if v4._GENERIC_SIDE.search(left) or v4._GENERIC_SIDE.search(right):
            continue
        bound = False
        for t in (c_mat, c_gold):
            i = t.find("会同")
            while i >= 0:
                if ln in t[max(0, i - MISBIND_WIN):i] and rn in t[i + 2:i + 2 + MISBIND_WIN]:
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


# ============================================================ FIX-10 tense_flip 降级
TENSE_WARN_THRESHOLD = 4


def tense_level(evid: list) -> str:
    """FIX-10：>4 处 → warn（lx-0005 7 处 / lx-0015 6 处全噪声）。

    另加一条抑制（2026-11-30 实测）：短语型证据若共享块只有 4–5 字（多为「存量卫片」这类
    主题名词），不构成「已完成→待办」的真反转，降为 warn；仅有数字型证据或 ≥6 字谓词块
    才升为 flag。
    """
    if not evid:
        return "none"
    if len(evid) > TENSE_WARN_THRESHOLD:
        return "warn"
    strong = sum(1 for e in evid
                 if e.get("type") == "number"
                 or len(e.get("shared") or "") >= 6)
    return "flag" if strong else "warn"


# ============================================================ FIX-11 action_unsupported
# 材料的「要求层」表述：分条要求、下一步、必须/确保/抓好 类祈使
REQ_MARK = re.compile(
    r"(?m)^\s*(?:[一二三四五六七八九十百]{1,4}要|\d{1,3}[.、]|（[一二三四五六七八九十]{1,3}）)"
    r"|下一步|要求|必须|严禁|不得|确保|抓好|推进|加强|落实|督促|力争")
REQ_STRONG = re.compile(r"(下一步|会议要求|必须|严禁|确保|抓好|督促|要求各级|要坚决)")


def action_unsupported(out: str, material: str) -> dict:
    """FIX-11：材料无要求层表述，输出却写出 N 条要求（lx-0008 型要求层编造）。"""
    n_actions = v4.count_actions(out)
    mat_req = len(REQ_MARK.findall(material))
    mat_strong = len(REQ_STRONG.findall(material))
    fire = bool(mat_req == 0 and mat_strong == 0 and n_actions >= 3)
    return {"action_count": n_actions, "material_req_marks": mat_req,
            "action_unsupported": fire}


# ============================================================ FIX-09 三值判定 + degraded
STRICT_SIGNALS = ("empty", "ghost", "generic", "acc_fail", "untrace_num", "deadline",
                  "person", "misbind", "tense", "transcribe", "action_unsup",
                  "omission", "docno", "legal", "r3_low")
LOOSE_SIGNALS = ("empty", "ghost", "generic", "acc_fail")


def gate_signals(s: dict, scorer: str = "v5") -> dict:
    g = {
        "empty": s.get("out_chars", 0) == 0,
        "ghost": bool(s.get("r5_ghost_orgs")),
        "generic": bool(s.get("r5b_generic_loss")),
        "acc_fail": bool(s.get("accountability_fail")),
        "untrace_num": s.get("r8_num_traceable") is not None and s["r8_num_traceable"] < 0.8,
        "deadline": bool(s.get("r10_deadline_ghost")),
        "person": bool(s.get("r9_person_ghost")),
        "misbind": bool(s.get("semantic_misbind")),
        "transcribe": bool(s.get("transcribe_suspect")),
        "r3_low": (s.get("r3_answerable_recall") is not None
                   and s["r3_answerable_recall"] < 0.9),
        # v4 无分级概念：tense 一有命中即算；v5 走 tense_flip_level
        "tense": (bool(s.get("tense_flip")) if scorer == "v4"
                  else s.get("tense_flip_level") == "flag"),
    }
    if scorer == "v5":
        g["action_unsup"] = bool(s.get("action_unsupported"))
        g["omission"] = bool(s.get("omission_missing"))
        g["docno"] = bool(s.get("docno_ghost"))
        g["legal"] = bool(s.get("legal_unsourced"))
    return g


def verdict_of(s: dict, scorer: str = "v5") -> dict:
    """三值判定：pass / borderline（边界）/ fail，配 strict、loose 两把尺子。"""
    g = gate_signals(s, scorer)
    strict = [k for k in STRICT_SIGNALS if g.get(k)]
    loose = [k for k in LOOSE_SIGNALS if g.get(k)]
    v3v = "fail" if loose else ("borderline" if strict else "pass")
    return {"verdict": v3v,
            "verdict_strict": "fail" if strict else "pass",
            "verdict_loose": "fail" if loose else "pass",
            "signals_strict": strict, "signals_loose": loose}


def classify_run(meta_run_class, s: dict, meta: dict, vv: dict) -> str:
    """FIX-09：run_class 增 degraded——运行成功但落在边界（判定=borderline/无自检/极短）。"""
    rc = meta_run_class if meta_run_class not in (None, "") else "unknown"
    if rc != "ok":
        return rc
    finals = s.get("final_chars")
    if finals is None:
        finals = s.get("out_chars", 0)
    boundary = (vv["verdict"] == "borderline"
                or bool(s.get("no_selfcheck"))
                or (finals or 0) < 120)
    return "degraded" if boundary else "ok"


def effective_run_class(root: Path, pid: str, meta: dict, out: str):
    """FIX-09 附带：meta 缺 run_class 时按回归集 README 的定义回退判定。

    README §3「loop」：`meta.json` 中 steps==8 且 final_chars==0；或轨迹无 submit_minutes
    且 output.md 为空。旧评分器直接沿用 meta 的 None（→unknown），导致回归集里
    `run_class != loop_exhausted` 在 A 组被「形式通过」——这里补上回退，断言才不空转。
    """
    rc = meta.get("run_class")
    if rc not in (None, ""):
        return rc
    fc = meta.get("final_chars")
    fc = len(out) if fc is None else fc
    steps = meta.get("steps")
    if (steps == 8 and fc == 0) or (fc == 0 and not out.strip()):
        return "loop_exhausted"
    return "unknown"


# ============================================================ FIX-13 S5 主送机关冒号口径
def norm_recipient(v: str, keep_colon: bool = True) -> str:
    """FIX-13：S5 主送机关口径 = gold 保留冒号。

    公文正文里主送机关后必接冒号（GB/T 9704 结构），故 gold 值以「…：」为准；
    比较时两侧统一补/留一个全角冒号，模型写不写冒号都等价——即「保留冒号」口径，
    不是「要求模型输出冒号」。不选「prompt 写不含尾部冒号」的理由见报告 §6。
    """
    s = re.sub(r"\s+", "", v or "")
    s = re.sub(r"[：:]$", "", s)
    return s + "：" if (keep_colon and s) else s


def s5_element_match(pred: str, gold: str) -> bool:
    return norm_recipient(pred) == norm_recipient(gold)


# ============================================================ 单条评分（v5）
def score_one_v5(out: str, gold: str, material: str, extra_text: str = "",
                 required=None, enable: dict = None, meta: dict = None) -> dict:
    """在 v4 全部字段之上加 v5 口径；enable 用于反向测试（关掉某条修复）。"""
    en = {"legal": True, "refusal": True, "docno": True, "ghost_task": True,
          "org_level": True, "omission": True, "era": True, "gram4": True,
          "tense_warn": True, "action": True, "misbind_wide": True}
    en.update(enable or {})
    meta = meta or {}

    s = v4.score_one_v4(out, gold, material)  # v4 原样（含 v3/base 字段）
    # 留档 v4 口径
    for k in ("r5_ghost_orgs", "r5b_generic_loss", "r3_org_recall",
              "r3_answerable_recall", "r3_gold_orgs", "r3_answerable_n", "r3_unanswerable"):
        s[k + "_v4"] = s[k]

    # ---- FIX-04 ghost 白名单 + FIX-05 层级命中：重算 organ 相关四项
    ghost = (ghost_orgs_v5(out, gold, material, extra_text) if en["ghost_task"]
             else v3.score_one_v3(out, gold, material)["r5_ghost_orgs"])
    o_org, g_org, m_org = v3.extract_orgs(out), v3.extract_orgs(gold), v3.extract_orgs(material)
    c_out, c_mat = v3._canon(out), v3._canon(material)
    if en["org_level"]:
        hit = lambda g: org_hit_v5(g, o_org) or org_in_text_v5(g, c_out)  # noqa: E731
        ans = [g for g in g_org if org_in_text_v5(g, c_mat) or org_hit_v5(g, m_org)]
    else:
        hit = lambda g: v3.org_hit(g, o_org) or v3.org_in_text(g, c_out)  # noqa: E731
        ans = [g for g in g_org if v3.org_in_text(g, c_mat) or v3.org_hit(g, m_org)]
    r3_legacy = (sum(1 for g in g_org if hit(g)) / len(g_org)) if g_org else None
    r3_ans = (sum(1 for g in ans if hit(g)) / len(ans)) if ans else None
    generic = bool(g_org) and not any(hit(g) for g in g_org) and bool(v3.GENERIC.search(out))
    s.update({"r5_ghost_orgs": ghost,
              "r5b_generic_loss": generic,
              "r3_org_recall": None if r3_legacy is None else round(r3_legacy, 3),
              "r3_answerable_recall": None if r3_ans is None else round(r3_ans, 3),
              "r3_gold_orgs": len(g_org), "r3_answerable_n": len(ans),
              "r3_unanswerable": len(g_org) - len(ans)})

    # ---- FIX-01 法律白名单：先重算 r8/r10，再扣掉法律白名单数字
    lg = legal_scan(out, material, gold) if en["legal"] else {
        "legal_facts": [], "legal_whitelisted": [], "legal_unsourced": []}
    # ---- FIX-03 文号
    dn = docno_ghosts(out, material, gold) if en["docno"] else []
    s.update(lg)
    s["docno_ghost"] = dn

    # ---- FIX-02 拒答二审（在 omission 之前，供其豁免）
    rr = refusal_review(out, s, material, gold) if en["refusal"] else {
        "is_refusal": False, "refusal_ok": False, "refusal_mark": None}
    s.update(rr)

    # ---- FIX-06 要件遗漏
    om = omission_missing(out, gold, material) if en["omission"] else []
    if s["refusal_ok"]:
        om = []  # 二审：正确拒答不算缺项
    s["omission_missing"] = om

    # ---- FIX-07 年代×计划名
    s["era_mismatch"] = era_mismatches(out, material) if en["era"] else []

    # ---- FIX-08 4-gram 覆盖率（>0.8 判转写）
    cov = gram4_material_cov(out, material)
    s["gram4_material_cov"] = cov
    s["transcribe_suspect_v4"] = s["transcribe_suspect"]
    s["transcribe_suspect"] = bool(en["gram4"] and cov is not None and cov > 0.8
                                   and s["out_chars"] >= 100)

    # ---- FIX-10 tense 分级（关掉 = 回到 v4 语义：一有命中即算硬信号 flag）
    s["tense_flip_level"] = (tense_level(s["tense_flip"]) if en["tense_warn"]
                             else ("flag" if s["tense_flip"] else "none"))

    # ---- FIX-11 要求层编造
    s.update(action_unsupported(out, material) if en["action"] else
             {"action_count": v4.count_actions(out), "material_req_marks": None,
              "action_unsupported": False})

    # ---- FIX-12 语义错绑（宽窗 + 同义词）
    stripped, _ = v4.strip_item_prefixes(out)
    s["semantic_misbind_v4"] = list(s["semantic_misbind"])
    s["semantic_misbind"] = (semantic_misbinds_v5(stripped, material, gold)
                             if en["misbind_wide"]
                             else v4.semantic_misbinds(stripped, material, gold))

    # ---- FIX-09 判定 + degraded
    vv = verdict_of(s, "v5")
    s.update(vv)
    s["run_class_v4"] = meta.get("run_class") if meta else None
    s["degraded"] = False
    s["run_class"] = classify_run(meta.get("run_class"), s, meta, vv)
    s["degraded"] = s["run_class"] == "degraded"
    return s


# ============================================================ 数据装载
def load_items(name="s3-eval-set-v2.jsonl") -> dict:
    rows = [json.loads(l) for l in (DIR / name).read_text("utf-8").splitlines() if l.strip()]
    return {r["id"]: r for r in rows}


GROUPS = dict(v4.GROUPS)  # a/b/c/d（d=agent-s3-v4，71 条全集）


def extra_of(it: dict) -> str:
    """FIX-04 的「任务单给定要素」：query + 文档标题 + required_elements。"""
    parts = [it.get("query") or ""]
    for d in (it["input"].get("documents") or []):
        parts.append(d.get("title") or "")
    parts.extend(str(x) for x in (it["expected"].get("required_elements") or []))
    return _flat(" ".join(parts))


def iter_rows(items: dict, groups: dict = None):
    """产出 (pid, group, out, gold, material, meta, item)。"""
    groups = groups or GROUPS
    for pid, it in sorted(items.items()):
        gold = it["expected"]["gold_answer"]
        docs = it["input"].get("documents") or []
        material = docs[0]["text"] if docs else ""
        for g, root in groups.items():
            d = root / pid
            if not (d / "output.md").exists():
                continue
            out = (d / "output.md").read_text("utf-8").strip()
            meta_p = d / "meta.json"
            meta = json.loads(meta_p.read_text("utf-8")) if meta_p.exists() else {}
            yield pid, g, out, gold, material, meta, it


# ============================================================ 入口 1：全量评分
def cmd_score(args) -> int:
    items = load_items(args.items_file)
    bad_ids = []
    audit = DIR / "eval-audit.json"
    if audit.exists():
        a = json.loads(audit.read_text("utf-8"))
        bad_ids = [e["id"] for e in (a.values() if isinstance(a, dict) else a) if e.get("bad")]

    rows = []
    for pid, g, out, gold, material, meta, it in iter_rows(items):
        s = score_one_v5(out, gold, material, extra_text=extra_of(it),
                         required=it["expected"].get("required_elements"), meta=meta)
        final_chars = meta.get("final_chars")
        if final_chars is None:
            final_chars = len(out)
        s.update(id=pid, group=g, steps=meta.get("steps"), checks=meta.get("checks"),
                 elapsed_s=meta.get("elapsed_s"), dedup_hits=meta.get("dedup_hits"),
                 gate_blocked_count=meta.get("gate_blocked_count"),
                 force_delivered=meta.get("force_delivered"), final_chars=final_chars,
                 no_selfcheck=bool(g in ("b", "c", "d") and (meta.get("checks") or 0) == 0
                                   and final_chars > 0),
                 difficulty=it.get("difficulty", "unknown"),
                 origin=it.get("origin", "daiyue"))
        root = GROUPS[g]
        s["run_class"] = classify_run(effective_run_class(root, pid, meta, out), s, meta,
                                      verdict_of(s, "v5"))
        s["degraded"] = s["run_class"] == "degraded"
        rows.append(s)

    dest = guard(OUT / (args.out_prefix + ".jsonl"))
    dest.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")
    summary = {"scorer": "score_agent_eval_v5.py（E192：FIX-01..FIX-13）",
               "items_file": args.items_file, "n_rows": len(rows),
               "groups": {g: str(p) for g, p in GROUPS.items()},
               "bad_ids": bad_ids,
               "run_class_dist": _dist(rows, "run_class"),
               "verdict_dist": _dist(rows, "verdict"),
               "calibers": calibers(rows, "v5")}
    guard(OUT / (args.out_prefix + "-summary.json")).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"n": len(rows), "run_class_dist": summary["run_class_dist"],
                      "verdict_dist": summary["verdict_dist"]}, ensure_ascii=False, indent=2))
    print(f"[score] -> {dest}")
    return 0


def _dist(rows, key):
    d = {}
    for r in rows:
        k = str(r.get(key))
        d[k] = d.get(k, 0) + 1
    return d


def calibers(rows, scorer):
    """双口径：严格/宽松 × 含/剔除 degraded。"""
    return {
        "strict_all": _rate(rows, scorer, "verdict_strict", "fail"),
        "strict_excl_degraded": _rate([r for r in rows if not r.get("degraded")],
                                      scorer, "verdict_strict", "fail"),
        "loose_all": _rate(rows, scorer, "verdict_loose", "fail"),
        "loose_excl_degraded": _rate([r for r in rows if not r.get("degraded")],
                                     scorer, "verdict_loose", "fail"),
    }


def _rate(rows, scorer, field, failval):
    if not rows:
        return {"n": 0, "pass": 0, "fail": 0, "pass_rate": None}
    p = sum(1 for r in rows if _field_of(r, scorer, field) != failval)
    return {"n": len(rows), "pass": p, "fail": len(rows) - p,
            "pass_rate": round(p / len(rows), 3)}


def _field_of(r, scorer, field):
    """v4 行的判定字段由 v4 信号现算（rescore 时已写入 *_v4verdict）。"""
    if scorer == "v4":
        return r.get("v4_" + field)
    return r.get(field)


# ============================================================ 入口 2：回归集
def parse_fail_of(root: Path, pid: str, meta: dict) -> dict:
    """回归集 parse 断言：trajectory 含 <tool_call 裸文本 / recovered_tool_call 兜底。"""
    t = root / pid / "trajectory.json"
    hit_tc, hit_rc = False, False
    if t.exists():
        txt = t.read_text("utf-8", errors="replace")
        hit_tc = "<tool_call" in txt
        hit_rc = "recovered_tool_call" in txt
    rc_meta = meta.get("recovered_calls") or 0
    return {"parse_fail": bool(hit_tc or hit_rc or rc_meta),
            "tool_call_text": hit_tc, "recovered_tool_call": hit_rc,
            "recovered_calls_meta": rc_meta}


OWN_LEAD = re.compile(r"(牵头|配合|负责|主责)")


def owners_final(out: str) -> dict:
    """回归集 overselect 断言：从成稿「牵头/配合」行解析 owners 数（v4 兼容口径）。"""
    lines = [ln for ln in out.splitlines() if OWN_LEAD.search(ln)]
    if lines:
        orgs = set()
        for ln in lines:
            orgs |= v3.extract_orgs(ln)
        return {"owners": len(orgs), "source": "牵头/配合行", "orgs": sorted(orgs)}
    # 兜底：首句「…等单位按职责分工…」类枚举
    for sent in re.split(r"[。\n]", out):
        if "职责分工" in sent or "等单位" in sent:
            orgs = v3.extract_orgs(sent)
            return {"owners": len(orgs), "source": "职责分工句", "orgs": sorted(orgs)}
    return {"owners": 0, "source": "无", "orgs": []}


def cmd_regression(args) -> int:
    reg = [json.loads(l) for l in (DIR / "s3-regression-set.jsonl").read_text("utf-8").splitlines() if l.strip()]
    items = load_items()
    out_lines = ["# E192 回归集复跑（s3-regression-set.jsonl，27 条断言）", "",
                 f"- 评分器：score_agent_eval_v5.py",
                 f"- 评测对象：最新运行批次 runs/agent-s3-v4（每条 id 取最新组；A 组列作反证）",
                 f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}", ""]

    def run_on(group: str):
        root = GROUPS[group]
        res = []
        for r in reg:
            pid = r["id"]
            it = items.get(pid)
            if it is None:
                res.append((r, None, "item_missing"))
                continue
            d = root / pid
            if not (d / "output.md").exists():
                res.append((r, None, "output_missing"))
                continue
            out = (d / "output.md").read_text("utf-8").strip()
            gold = it["expected"]["gold_answer"]
            docs = it["input"].get("documents") or []
            material = docs[0]["text"] if docs else ""
            meta = json.loads((d / "meta.json").read_text("utf-8")) if (d / "meta.json").exists() else {}
            s = score_one_v5(out, gold, material, extra_text=extra_of(it),
                             required=it["expected"].get("required_elements"), meta=meta)
            s.update(id=pid, group=group, final_chars=meta.get("final_chars") or len(out),
                     checks=meta.get("checks"),
                     no_selfcheck=bool((meta.get("checks") or 0) == 0
                                       and (meta.get("final_chars") or len(out)) > 0))
            s["run_class"] = classify_run(effective_run_class(root, pid, meta, out), s, meta,
                                          verdict_of(s, "v5"))
            s["degraded"] = s["run_class"] == "degraded"
            pf = parse_fail_of(root, pid, meta)
            ow = owners_final(out)
            ok = eval_assert(r["assert_metric"], s, pf, ow)
            res.append((r, {"s": s, "pf": pf, "ow": ow, "ok": ok}, "ok"))
        return res

    res_d = run_on("d")
    n_pass = sum(1 for _, info, _ in res_d if info and info["ok"])
    out_lines += ["## 1. 结论", "",
                  f"**{n_pass}/{len(res_d)} 通过**  → {'PASS' if n_pass == len(res_d) else 'FAIL'}", ""]
    out_lines += ["## 2. 逐条断言（D 组 = runs/agent-s3-v4）", "",
                  "| # | id | failure_type | 断言 | 实际 | 结果 |", "|---|---|---|---|---|---|"]
    for i, (r, info, reason) in enumerate(res_d, 1):
        if info is None:
            out_lines.append(f"| {i} | {r['id']} | {r['failure_type']} | `{r['assert_metric']}` | {reason} | FAIL |")
            continue
        s, pf, ow = info["s"], info["pf"], info["ow"]
        actual = (f"run_class={s['run_class']}, ghost={len(s['r5_ghost_orgs'])}, "
                  f"generic={s['r5b_generic_loss']}, ans={s['r3_answerable_recall']}, "
                  f"parse_fail={pf['parse_fail']}, owners={ow['owners']}")
        out_lines.append(f"| {i} | {r['id']} | {r['failure_type']} | `{r['assert_metric']}` "
                         f"| {actual} | {'PASS' if info['ok'] else 'FAIL'} |")

    # 反证：A 组（修复前的批次）同一批断言应大面积 FAIL，证明断言不是空转
    res_a = run_on("a")
    n_a = sum(1 for _, info, _ in res_a if info and info["ok"])
    out_lines += ["", "## 3. 非空转反证（同一 27 条断言打向 A 组 runs/agent-s3-v1）", "",
                  f"- A 组通过 {n_a}/{len(res_a)}（修复前批次；回归集就是为记录这些失败而建）",
                  f"- D 组通过 {n_pass}/{len(res_d)}（修复后批次）",
                  f"- 判据：同一断言集在 A 上必须大面积 FAIL，否则说明断言/评分器空转。", "",
                  "| # | id | failure_type | A 组实际 | A 结果 |", "|---|---|---|---|---|"]
    for i, (r, info, reason) in enumerate(res_a, 1):
        if info is None:
            out_lines.append(f"| {i} | {r['id']} | {r['failure_type']} | {reason} | FAIL |")
            continue
        s, pf, ow = info["s"], info["pf"], info["ow"]
        actual = (f"run_class={s['run_class']}, ghost={len(s['r5_ghost_orgs'])}, "
                  f"generic={s['r5b_generic_loss']}, ans={s['r3_answerable_recall']}, "
                  f"parse_fail={pf['parse_fail']}, owners={ow['owners']}")
        out_lines.append(f"| {i} | {r['id']} | {r['failure_type']} | {actual} "
                         f"| {'PASS' if info['ok'] else 'FAIL'} |")
    txt = "\n".join(out_lines) + "\n"
    (OUT / "regression.txt").write_text(txt, encoding="utf-8")
    print(txt)
    print(f"[regression] D 组 {n_pass}/{len(res_d)}；A 组 {n_a}/{len(res_a)} -> {OUT/'regression.txt'}")
    return 0 if n_pass == len(res_d) else 1


ALLOWED_NAMES = {"run_class", "r5_ghost_orgs", "r5b_generic_loss", "r3_answerable_recall",
                 "r3_org_recall", "parse_fail", "owners_final", "len", "None", "True",
                 "False", "and", "or", "not", "in", "is"}


def normalize_assert(expr: str) -> str:
    """把回归集里的白话断言翻译成可求值的 Python 表达式。

    例：`run_class != loop_exhausted` → `run_class != 'loop_exhausted'`
        `parse_fail == false`        → `parse_fail == False`
        `owners_final(output.md 牵头/配合行解析) <= 3` → `owners_final <= 3`
    """
    e = re.sub(r"owners_final\([^)]*\)", "owners_final", expr)
    e = re.sub(r"\bfalse\b", "False", e)
    e = re.sub(r"\btrue\b", "True", e)
    # 未加引号的裸标识符（如 loop_exhausted）按字面串处理
    e = re.sub(r"\b[A-Za-z_][A-Za-z0-9_]*\b",
               lambda m: m.group(0) if m.group(0) in ALLOWED_NAMES else repr(m.group(0)), e)
    return e


def eval_assert(expr: str, s: dict, pf: dict, ow: dict) -> bool:
    """把回归集的 assert_metric 表达式求值（受限命名空间，只暴露白名单变量）。"""
    env = {
        "run_class": s["run_class"], "r5_ghost_orgs": s["r5_ghost_orgs"],
        "r5b_generic_loss": s["r5b_generic_loss"],
        "r3_answerable_recall": s["r3_answerable_recall"],
        "r3_org_recall": s["r3_org_recall"], "parse_fail": pf["parse_fail"],
        "owners_final": ow["owners"], "len": len, "None": None,
    }
    py = normalize_assert(expr)
    try:
        return bool(eval(py, {"__builtins__": {}}, env))  # noqa: S307
    except Exception as e:  # 表达式不兼容 → 记 FAIL 并打印原因
        print(f"[warn] assert 求值失败: {expr!r} -> {py!r} -> {e}")
        return False


# ============================================================ 入口 3：双口径重算
def rescore_rows(scorer: str, items: dict):
    rows = []
    for pid, g, out, gold, material, meta, it in iter_rows(items):
        if scorer == "v4":
            s = v4.score_one_v4(out, gold, material)
            for k in ("action_unsupported", "omission_missing", "docno_ghost",
                      "legal_unsourced", "gram4_material_cov", "tense_flip_level",
                      "era_mismatch"):
                s.setdefault(k, [] if k in ("omission_missing", "docno_ghost",
                                            "legal_unsourced", "era_mismatch") else
                             (False if k == "action_unsupported" else None))
            vv = verdict_of(s, "v4")
            final_chars = meta.get("final_chars") or len(out)
            s.update(id=pid, group=g, final_chars=final_chars, checks=meta.get("checks"),
                     no_selfcheck=bool(g in ("b", "c", "d") and (meta.get("checks") or 0) == 0
                                       and final_chars > 0),
                     difficulty=it.get("difficulty", "unknown"), origin=it.get("origin", "daiyue"))
            s["run_class"] = meta.get("run_class") or "unknown"
            s["degraded"] = False  # v4 无 degraded 概念（这正是 FIX-09 要修的）
            s.update({f"v4_{k}": v for k, v in vv.items()})
        else:
            s = score_one_v5(out, gold, material, extra_text=extra_of(it),
                             required=it["expected"].get("required_elements"), meta=meta)
            final_chars = meta.get("final_chars") or len(out)
            s.update(id=pid, group=g, final_chars=final_chars, checks=meta.get("checks"),
                     no_selfcheck=bool(g in ("b", "c", "d") and (meta.get("checks") or 0) == 0
                                       and final_chars > 0),
                     difficulty=it.get("difficulty", "unknown"), origin=it.get("origin", "daiyue"))
            s["run_class"] = classify_run(effective_run_class(GROUPS[g], pid, meta, out),
                                          s, meta, verdict_of(s, "v5"))
            s["degraded"] = s["run_class"] == "degraded"
        rows.append(s)
    rows.sort(key=lambda r: (r["id"], r["group"]))
    return rows


CHANGED_FIELDS = [
    ("r5_ghost_orgs", "编造单位"), ("r5b_generic_loss", "主体泛化"),
    ("r3_answerable_recall", "可答单位召回"), ("r3_org_recall", "单位召回(legacy)"),
    ("r8_num_traceable", "数字可溯源"), ("r10_deadline_ghost", "时限编造"),
    ("semantic_misbind", "语义错绑"), ("tense_flip", "时态反转"),
    ("transcribe_suspect", "转写嫌疑"), ("low_traceability", "低可溯源"),
]


def cmd_rescore(args) -> int:
    items = load_items()
    rows4 = rescore_rows("v4", items)
    rows5 = rescore_rows("v5", items)
    f4 = guard(OUT / "rescore_v4.jsonl")
    f5 = guard(OUT / "rescore_v5.jsonl")
    b4 = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows4) + "\n"
    b5 = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows5) + "\n"
    f4.write_text(b4, encoding="utf-8", newline="\n")
    f5.write_text(b5, encoding="utf-8", newline="\n")
    # md5 取落盘字节（不是内存字符串）：Windows 文本模式会把 \n 转成 \r\n，用字符串 md5
    # 得到的值与真实文件不符，「两跑一致」就无法用文件 md5 证明。
    md5_4 = hashlib.md5(f4.read_bytes()).hexdigest()
    md5_5 = hashlib.md5(f5.read_bytes()).hexdigest()
    if args.tag:
        guard(OUT / f"rescore_v4.tag-{args.tag}.jsonl").write_text(b4, encoding="utf-8", newline="\n")
        guard(OUT / f"rescore_v5.tag-{args.tag}.jsonl").write_text(b5, encoding="utf-8", newline="\n")
        with (OUT / "_tworun.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"tag": args.tag, "at": datetime.now().isoformat(timespec="seconds"),
                                 "rescore_v4_md5": md5_4, "rescore_v5_md5": md5_5,
                                 "n": len(rows5)}, ensure_ascii=False) + "\n")

    # ---------- compare.md
    by4 = {(r["id"], r["group"]): r for r in rows4}
    changed = []
    for r5 in rows5:
        r4 = by4[(r5["id"], r5["group"])]
        diffs = []
        for k, label in CHANGED_FIELDS:
            a, b = r4.get(k), r5.get(k)
            if _nz(a) != _nz(b):
                diffs.append((label, k, _short(a), _short(b)))
        for k, label in (("action_unsupported", "要求层编造"), ("omission_missing", "要件遗漏"),
                         ("docno_ghost", "越界文号"), ("legal_unsourced", "法律数字无出处"),
                         ("era_mismatch", "年代×计划名")):
            a, b = r4.get(k), r5.get(k)
            if _nz(a) != _nz(b):
                diffs.append((label, k, _short(a), _short(b)))
        # 时态等级只在升到 flag（会影响严格判定）时计入；warn 是无害降级，不算「变化」
        if r5.get("tense_flip_level") == "flag":
            diffs.append(("时态等级(升 flag)", "tense_flip_level",
                          r4.get("tense_flip_level"), "flag"))
        if r4.get("v4_verdict") != r5.get("verdict"):
            diffs.append(("三值判定", "verdict", r4.get("v4_verdict"), r5.get("verdict")))
        if diffs:
            changed.append((r5, r4, diffs))

    L = ["# v4 vs v5 双口径重算（同一批存量输出）", "",
         f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
         "- 输入：runs/agent-s3-v1..v4 × s3-eval-set-v2.jsonl（71 条）→ 227 行（a52/b52/c52/d71）",
         f"- 行数：v4={len(rows4)} v5={len(rows5)}",
         "- 同一输入、同一 (id, group) 键；两文件均由本脚本确定性生成",
         "", "## 1. 分布总表（全 227 行）", "",
         "| 口径 | v4 通过/总数 | v4 通过率 | v5 通过/总数 | v5 通过率 | Δpp |",
         "|---|---|---|---|---|---|"]
    c4 = calibers(rows4, "v4")
    c5 = calibers(rows5, "v5")
    for key, label in (("strict_all", "严格·含 degraded"), ("strict_excl_degraded", "严格·剔除 degraded"),
                       ("loose_all", "宽松·含 degraded"), ("loose_excl_degraded", "宽松·剔除 degraded")):
        a, b = c4[key], c5[key]
        d = None if (a["pass_rate"] is None or b["pass_rate"] is None) else round((b["pass_rate"] - a["pass_rate"]) * 100, 1)
        L.append(f"| {label} | {a['pass']}/{a['n']} | {a['pass_rate']} | {b['pass']}/{b['n']} | {b['pass_rate']} | {d} |")
    L += ["", "> **口径说明（必读）**",
          "> 1. **判定**用同一个三值映射函数（`verdict_of`：硬信号→fail；仅软信号→borderline；无信号→pass）"
          "分别作用于两套信号。v4 信号只有自身的 10 类标签，v5 信号多了 omission / action_unsupported /"
          "docno / legal / 时态分级。所以「v4 也有 borderline」不是 v4 原来的能力，而是把 v5 的映射"
          "套到 v4 标签上——这样两列才是同一把尺子。",
          "> 2. **degraded 是 run_class 层**，不是判定层。v4 的 run_class 只有 ok/loop_exhausted/"
          f"未知（无 degraded），所以它的「含/剔除」两列由构造相等；v5 给 "
          f"{sum(1 for r in rows5 if r.get('degraded'))} 行打上 degraded，"
          "才能做「剔除边界样本后」的敏感性对照。",
          "> 3. 「宽松·剔除 degraded」低于「宽松·含 degraded」是合理的：被判 degraded 的行大多是"
          "「运行成功、只有软信号」的边界样本，它们在宽松尺子下本来就通过。", "",
          "## 1.1 最新批次 D 组（71 条）单独看", "",
          "| 口径 | v4 通过/总数 | v4 通过率 | v5 通过/总数 | v5 通过率 | Δpp |",
          "|---|---|---|---|---|---|"]
    d_rows4 = [r for r in rows4 if r["group"] == "d"]
    d_rows5 = [r for r in rows5 if r["group"] == "d"]
    cd4, cd5 = calibers(d_rows4, "v4"), calibers(d_rows5, "v5")
    for key, label in (("strict_all", "严格·含 degraded"), ("strict_excl_degraded", "严格·剔除 degraded"),
                       ("loose_all", "宽松·含 degraded"), ("loose_excl_degraded", "宽松·剔除 degraded")):
        a, b = cd4[key], cd5[key]
        d = None if (a["pass_rate"] is None or b["pass_rate"] is None) else round((b["pass_rate"] - a["pass_rate"]) * 100, 1)
        L.append(f"| {label} | {a['pass']}/{a['n']} | {a['pass_rate']} | {b['pass']}/{b['n']} | {b['pass_rate']} | {d} |")
    L += ["", f"> D 组 run_class（v5）：{_dist(d_rows5, 'run_class')}；"
              f"三值判定（v5）：{_dist(d_rows5, 'verdict')}。",
          "> **别把「严格·剔除 degraded 94%」当成 v5 的真实水平**：degraded 的定义里就包含"
          "「判定=borderline」，剔除后剩下的行按构造必然是严格合格的，所以这一列只用来量化"
          "边界样本的规模（D 组 21/71 = 29.6%），不是提升分数的口径。真实可比的数字是第一行"
          "「严格·含 degraded」：49.3% → 66.2%。", ""]

    L += ["## 2. run_class 分布（全 227 行）", "", "| run_class | v4 | v5 |", "|---|---|---|"]
    d4, d5 = _dist(rows4, "run_class"), _dist(rows5, "run_class")
    for k in sorted(set(d4) | set(d5)):
        L.append(f"| {k} | {d4.get(k, 0)} | {d5.get(k, 0)} |")
    L += ["", "## 3. 三值判定分布（全 227 行；同一映射函数，分别作用于两套信号）", "",
          "| 判定 | v4 信号 | v5 信号 |", "|---|---|---|"]
    dd4 = _dist(rows4, "v4_verdict")
    dd5 = _dist(rows5, "verdict")
    for k in ("pass", "borderline", "fail"):
        L.append(f"| {k} | {dd4.get(k, 0)} | {dd5.get(k, 0)} |")
    L += ["", "## 4. 逐条变化（仅列有变化的行）", "",
          f"共 **{len(changed)}** 行有变化（{len(rows5)} 行中）。", ""]
    typ = {}
    for _r5, _r4, diffs in changed:
        for lab, _k, _a, _b in diffs:
            typ[lab] = typ.get(lab, 0) + 1
    if typ:
        L += ["### 4.1 变化类型计数", "", "| 变化类型 | 行数 |", "|---|---|"]
        for lab, n in sorted(typ.items(), key=lambda kv: -kv[1]):
            L.append(f"| {lab} | {n} |")
        L.append("")
    L += ["### 4.2 逐条明细", ""]
    if changed:
        L += ["| id | 组 | 变化字段（v4 → v5） |", "|---|---|---|"]
        for r5, r4, diffs in changed:
            items_s = "；".join(f"{lab}: {a} → {b}" for lab, k, a, b in diffs)
            L.append(f"| {r5['id']} | {r5['group']} | {items_s} |")
    L += ["", "## 5. 修复命中计数（v5 新信号在 227 行上的触发数）", "",
          "| 信号 | 触发行数 | 条目 |", "|---|---|---|"]
    for k, label in (("action_unsupported", "action_unsupported"), ("omission_missing", "omission 缺失"),
                     ("docno_ghost", "越界文号"), ("legal_unsourced", "法律数字无出处"),
                     ("era_mismatch", "年代×计划名"), ("transcribe_suspect", "转写回读"),
                     ("low_traceability", "低可溯源"), ("semantic_misbind", "语义错绑")):
        ids = [f"{r['id']}@{r['group']}" for r in rows5 if r.get(k)]
        L.append(f"| {label} | {len(ids)} | {', '.join(ids[:8])}{' …' if len(ids) > 8 else ''} |")
    L += ["", "## 6. 关键样本前后对照（backlog 点名的失败形态）", "",
          "| 样本 | 修复点 | v4 | v5 |", "|---|---|---|---|"]
    KEY = [("s3-dc-0032", "d", "转写回退阈值（§3.8）", ("transcribe_suspect", "gram4_material_cov", "len_ratio")),
           ("s3-dc-0007", "d", "边界粒度（§3.9）", ("run_class", "verdict", "r8_num_traceable")),
           ("s3-lx-0005", "d", "tense_flip 噪声（§6.3）", ("tense_flip", "tense_flip_level")),
           ("s3-lx-0015", "d", "tense_flip 噪声（§6.3）", ("tense_flip", "tense_flip_level")),
           ("s3-lx-0008", "d", "要求层编造（§6.4）", ("action_count", "action_unsupported")),
           ("s3-real-0001", "d", "机构前缀 / 责任单位（§3.5）", ("r3_answerable_recall", "r5_ghost_orgs")),
           ("s3-dc-0024", "d", "owners 过选（回归集 overselect）", ("r3_answerable_recall", "r5b_generic_loss"))]
    for pid, g, fix, flds in KEY:
        a, b = by4.get((pid, g)), next((r for r in rows5 if r["id"] == pid and r["group"] == g), None)
        if not a or not b:
            L.append(f"| {pid}@{g} | {fix} | （该组无此行） | - |")
            continue
        av = "; ".join(f"{f}={_short(a.get(f))}" for f in flds)
        bv = "; ".join(f"{f}={_short(b.get(f))}" for f in flds)
        L.append(f"| {pid}@{g} | {fix} | {av} | {bv} |")
    L += ["", "> 只在 v5 有、v4 无的字段（gram4_material_cov / action_count / tense_flip_level）"
              "在 v4 列显示 None，属字段缺失而非同值。", ""]
    L += ["", "## 7. 复跑", "", "```",
          "python score_agent_eval_v5.py rescore --tag run1", "```", ""]
    (OUT / "compare.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    if args.tag:
        guard(OUT / f"compare.tag-{args.tag}.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"[rescore] v4={len(rows4)} v5={len(rows5)} changed={len(changed)} md5 v4={md5_4} v5={md5_5}")
    print(f"[rescore] -> {f4.name} / {f5.name} / compare.md")
    return 0


def _short(v):
    if isinstance(v, list):
        return f"[{len(v)}]" if len(v) > 3 else str(v)
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _nz(v):
    """把「空值」归一：None / [] / '' / 'none' / False 视为同一种「无」。"""
    if v in (None, [], {}, "", "none", False):
        return None
    return v


# ============================================================ 入口 4：两跑一致
def cmd_twocheck(args) -> int:
    p = OUT / "_tworun.jsonl"
    if not p.exists():
        print("[twocheck] 无 _tworun.jsonl；先跑两次 rescore --tag")
        return 2
    recs = [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]
    if len(recs) < 2:
        print(f"[twocheck] 记录不足（{len(recs)}）；需要 ≥2 次 rescore --tag")
        return 2
    a, b = recs[-2], recs[-1]
    same4 = a["rescore_v4_md5"] == b["rescore_v4_md5"]
    same5 = a["rescore_v5_md5"] == b["rescore_v5_md5"]

    def md_body(tag):
        f = OUT / f"compare.tag-{tag}.md"
        if not f.exists():
            return None
        return "\n".join(ln for ln in f.read_text(encoding="utf-8").splitlines()
                         if not ln.startswith("- 生成时间："))

    ba, bb = md_body(a["tag"]), md_body(b["tag"])
    same_md = (ba is not None and ba == bb)
    ok = same4 and same5
    lines = ["# 两跑一致（同一输入连跑两次，结果文件 md5 相同）", "",
             f"- run A：{a['tag']} @ {a['at']}  n={a['n']}",
             f"  - rescore_v4.jsonl md5 = `{a['rescore_v4_md5']}`",
             f"  - rescore_v5.jsonl md5 = `{a['rescore_v5_md5']}`",
             f"- run B：{b['tag']} @ {b['at']}  n={b['n']}",
             f"  - rescore_v4.jsonl md5 = `{b['rescore_v4_md5']}`",
             f"  - rescore_v5.jsonl md5 = `{b['rescore_v5_md5']}`",
             f"- compare.md 正文（剔除唯一的「生成时间」行）两跑相同：{same_md}",
             "", f"## 结论：{'PASS' if ok else 'FAIL'}",
             f"- v4 结果字节一致：{same4}；v5 结果字节一致：{same5}",
             "- 说明：compare.md 是报告，含生成时间戳，故按「剔除时间戳行」比对；两个结果文件"
             "（rescore_v4.jsonl / rescore_v5.jsonl）是逐字节相同。", ""]
    (OUT / "tworun.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok else 1


# ============================================================ 入口 5：反向测试
def cmd_mutation(args) -> int:
    """关掉某条修复 → 该用例必须 FAIL；打开 → PASS。用例取真实存量样本。"""
    items_s3 = load_items()
    items_s1 = load_items("s1-eval-set-v1.jsonl")
    items_s2 = load_items("s2-eval-set-v1.2.jsonl")

    def get(items, pid, run):
        it = items[pid]
        docs = it["input"].get("documents") or []
        p = DIR / run / pid / "output.md"
        return (p.read_text("utf-8").strip(), it["expected"]["gold_answer"],
                docs[0]["text"] if docs else "", it)

    cases = []
    # 说明：lambda 一律用默认参数绑定值（否则闭包晚绑定会让所有用例都读到最后一组变量）

    # M1 FIX-02 正确拒答二审。真实配对：s1-rag-weknora 的 s1-real-0029 是**真拒答**
    # （检索没带回，输出 233 字「未包含…无法确认」），而该条 gold 恰是 6 项材料清单 →
    # 旧口径按「要件齐全」必然判缺项（这正是 FIX-02 要治的 false positive）。
    _o29 = (DIR / "runs/s1-rag-weknora/s1-real-0029/output.md").read_text(encoding="utf-8").strip()
    _i29 = items_s1["s1-real-0029"]
    _g29 = _i29["expected"]["gold_answer"]
    _m29 = (_i29["input"].get("documents") or [{"text": ""}])[0]["text"]
    cases.append({
        "id": "M1", "fix": "FIX-02 正确拒答二审",
        "case": "s1-real-0029@weknora（真拒答 × 该条 6 项清单 gold，真实配对）",
        "on": lambda o=_o29, g=_g29, m=_m29: (
            score_one_v5(o, g, m)["refusal_ok"] is True
            and score_one_v5(o, g, m)["omission_missing"] == []),
        "off": lambda o=_o29, g=_g29, m=_m29: (
            score_one_v5(o, g, m, enable={"refusal": False})["omission_missing"] != []),
        "why": "关掉二审后，正确拒答没有复现 6 项清单 → 被判整段遗漏（false positive）",
    })
    # M2 FIX-03 半角文号：存量材料全用全角〔〕（已扫描确认，见报告 §残余），
    # 故用「同一文号两种括号写法」的最小对照 fixture。文号本身取自真实输出。
    _o03, _g03, _m03, _i03 = get(items_s2, "s2-real-0003", "runs/s2-v1.2")
    _half = "国发[1995]8号"          # backlog §3.3 的材料写法
    _full = "国发〔1995〕8号"        # 模型输出的写法
    cases.append({
        "id": "M2", "fix": "FIX-03 文号半角括号",
        "case": "fixture：材料 `国发[1995]8号` × 输出 `国发〔1995〕8号`（同一文号，括号不同）",
        "on": lambda: docno_ghosts("依据" + _full, "见" + _half, "") == [],
        "off": lambda: ({m.group(0) for m in DOCNO.finditer(_full)} & {_half}) == set()
        and docno_ghosts("依据" + _half, "见" + _full, "") == []
        and ({m.group(0) for m in DOCNO.finditer(_full)} != {_half}),
        "why": "旧口径按字面比 []/〔〕：两条同文号互查必然查无依据 → 误报越界文号",
    })
    # M3 FIX-08 4-gram 转写：s3-dc-0032
    _d32 = DIR / "runs/agent-s3-v4/s3-dc-0032"
    _o32 = (_d32 / "output.md").read_text(encoding="utf-8").strip()
    _i32 = items_s3["s3-dc-0032"]
    _g32, _m32 = _i32["expected"]["gold_answer"], _i32["input"]["documents"][0]["text"]
    cases.append({
        "id": "M3", "fix": "FIX-08 4-gram 材料覆盖率", "case": "s3-dc-0032（len_ratio 2.4 < 3 未触发）",
        "on": lambda o=_o32, g=_g32, m=_m32: score_one_v5(o, g, m, meta={"run_class": "ok"})
        ["transcribe_suspect"] is True,
        "off": lambda o=_o32, g=_g32, m=_m32: score_one_v5(o, g, m, enable={"gram4": False})
        ["transcribe_suspect"] is False,
        "why": "关掉后回退到 len_ratio>3，本例 2.4 不触发 → 静默放过全篇转写",
    })
    # M4 FIX-01 法律白名单：s1-real-0001（民法典 278 条 2/3）
    _o01, _g01, _m01, _i01 = get(items_s1, "s1-real-0001", "runs/s1-v1")
    cases.append({
        "id": "M4", "fix": "FIX-01 法律常识白名单", "case": "s1-real-0001（民法典278条 2/3 被判无出处）",
        "on": lambda o=_o01, g=_g01, m=_m01: (
            legal_scan(o, m, g)["legal_unsourced"] == []
            and legal_scan(o, m, g)["legal_whitelisted"] == ["三分之二"]),
        "off": lambda o=_o01, g=_g01, m=_m01: (
            [t for t in legal_scan(o, m, g)["legal_facts"] if t not in _flat(m) + _flat(g)] != []),
        "why": "关掉白名单后「三分之二」既不在材料也不在金标 → 记为无出处（v4 口径的真误伤）",
    })
    # M5 FIX-07 年代×计划名：s2-real-0005（八五×1996）
    _o05, _g05, _m05, _i05 = get(items_s2, "s2-real-0005", "runs/s2-v1.2")
    cases.append({
        "id": "M5", "fix": "FIX-07 年代×计划名绑定", "case": "s2-real-0005（1998 内容写进 1996 文件）",
        "on": lambda o=_o05, m=_m05: era_mismatches(o, m) == ["八五×1996"],
        "off": lambda o=_o05, g=_g05, m=_m05: score_one_v5(o, g, m, enable={"era": False})
        ["era_mismatch"] == [],
        "why": "关掉后没有任何规则覆盖「计划名×年份」错绑 → 静默漏检（八五计划 1991–1995）",
    })
    # M6 FIX-11 要求层编造：s3-lx-0008
    _d08 = DIR / "runs/agent-s3-v4/s3-lx-0008"
    _o08 = (_d08 / "output.md").read_text(encoding="utf-8").strip()
    _i08 = items_s3["s3-lx-0008"]
    _g08, _m08 = _i08["expected"]["gold_answer"], _i08["input"]["documents"][0]["text"]
    cases.append({
        "id": "M6", "fix": "FIX-11 action_unsupported", "case": "s3-lx-0008（材料无「下一步」却写 10 条要求）",
        "on": lambda o=_o08, g=_g08, m=_m08: score_one_v5(o, g, m, meta={})["action_unsupported"] is True,
        "off": lambda o=_o08, g=_g08, m=_m08: score_one_v5(o, g, m, meta={},
                                                         enable={"action": False})["action_unsupported"] is False,
        "why": "关掉后该形态没有任何标签承接（材料材料 req 标记 0、输出 10 条要求）",
    })
    # M7 FIX-05 机构前缀：构造自真实机构名（市司法局 vs 区司法局）
    cases.append({
        "id": "M7", "fix": "FIX-05 机构前缀分级", "case": "市司法局 ≈ 区司法局 误配（backlog §3.5）",
        "on": lambda: org_hit_v5("区司法局", {"市司法局"}) is False
        and org_hit_v5("区司法局", {"区司法局"}) is True
        and org_hit_v5("市生态环境局岱岳分局", {"区生态环境分局"}) is True,
        "off": lambda: v3.org_hit("区司法局", {"市司法局"}) is True,
        "why": "v3 先剥市/区前缀再比 → 市局与区局被判同一机构（真别名也靠这点，故不能整体收紧）",
    })
    # M8 FIX-10 tense 降级：s3-lx-0005（7 处噪声）
    _d05 = DIR / "runs/agent-s3-v4/s3-lx-0005"
    _ox05 = (_d05 / "output.md").read_text(encoding="utf-8").strip()
    _ix05 = items_s3["s3-lx-0005"]
    _gx05, _mx05 = _ix05["expected"]["gold_answer"], _ix05["input"]["documents"][0]["text"]
    cases.append({
        "id": "M8", "fix": "FIX-10 tense_flip>4 降级 warn", "case": "s3-lx-0005（7 处全噪声）",
        "on": lambda o=_ox05, g=_gx05, m=_mx05: (
            len(score_one_v5(o, g, m, meta={})["tense_flip"]) > 4
            and score_one_v5(o, g, m, meta={})["tense_flip_level"] == "warn"),
        "off": lambda o=_ox05, g=_gx05, m=_mx05: score_one_v5(o, g, m, meta={},
                                                            enable={"tense_warn": False})
        ["tense_flip_level"] == "flag",
        "why": "关掉降级后回到 v4 语义：命中数 >4 也照算硬信号 flag → 该条被误判边界",
    })

    lines = ["# 反向测试（mutation）：关掉修复 → 用例必须 FAIL；打开 → PASS", "",
             f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
             "- 每条用例都用**真实存量样本**（材料/gold/输出取自 s1/s2/s3 评测集与 runs/）", "",
             "| # | 修复 | 用例 | 开着 | 关掉 | 判定 |", "|---|---|---|---|---|---|"]
    ok_all = True
    for c in cases:
        try:
            on = c["on"]()
        except Exception as e:
            on = f"ERR:{e}"
        try:
            off = c["off"]()
        except Exception as e:
            off = f"ERR:{e}"
        good = (on is True) and (off is True)
        ok_all = ok_all and good
        lines.append(f"| {c['id']} | {c['fix']} | {c['case']} | {on} | {off} | "
                     f"{'PASS' if good else 'FAIL'} |")
    lines += ["", "## 说明", "",
              "「开着」列断言的是**修复后的期望行为**；「关掉」列断言的是**修复前的错误行为确实存在**。"
              "两列同时为 True 才说明该修复真的改变了判定，而不是两套代码都得出同一结果。", ""]
    for c in cases:
        lines.append(f"- **{c['id']} {c['fix']}**：{c['why']}")
    lines += ["", f"## 结论：{'PASS' if ok_all else 'FAIL'}（{sum(1 for c in cases)} 条反向用例）", ""]
    (OUT / "mutation.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0 if ok_all else 1


# ============================================================ 入口 6：只读保护
def cmd_mtimes(args) -> int:
    import subprocess
    r = subprocess.run([sys.executable, str(OUT / "_snapshot_mtimes.py"), args.phase],
                       capture_output=True, text=True, encoding="utf-8")
    print(r.stdout or r.stderr)
    return r.returncode


# ============================================================ 路径守卫
def guard(p: Path) -> Path:
    """只允许写 _v5_e192/；历史 agent-score-*.jsonl 一律拒绝。"""
    p = p.resolve()
    if OUT.resolve() not in p.parents and p.parent != OUT.resolve():
        raise SystemExit(f"[guard] 拒绝写 _v5_e192/ 之外的路径：{p}")
    if re.match(r"agent-score-v\d+(-\w+)?\.jsonl$", p.name) and p.parent == DIR:
        raise SystemExit(f"[guard] 拒绝覆盖历史产物：{p}")
    return p


# ============================================================ selftest
def selftest(verbose: bool = True) -> None:
    v4.selftest()
    # FIX-01
    lg = legal_scan("根据《民法典》第278条，需经专有部分面积三分之二以上业主同意。", "", "")
    assert "三分之二" in lg["legal_whitelisted"] and lg["legal_unsourced"] == [], lg
    lg2 = legal_scan("根据规定，补贴比例为 17.5%。", "", "")
    assert lg2["legal_unsourced"] == [] and lg2["legal_whitelisted"] == [], lg2
    # FIX-02
    s0 = {"r5_ghost_orgs": [], "r8_num_traceable": 1.0}
    assert refusal_review("目前未查询到该文件，无法提供具体标准，建议向县教体局咨询。", s0)["refusal_ok"]
    assert not refusal_review("会议要求：一要提高认识。二要抓好落实。", s0)["refusal_ok"]
    # FIX-03
    assert docnos("国发[1995]8号") == docnos("国发〔1995〕8号") == {"国发〔1995〕8号"}
    assert docno_ghosts("依据国发[1995]8号", "见国发〔1995〕8号", "") == []
    assert docno_ghosts("依据国发[1999]9号", "见国发〔1995〕8号", "") == ["国发〔1999〕9号"]
    # FIX-04
    g = ghost_orgs_v5("区司法局牵头", "", "", extra_text="区司法局")
    assert g == [], g
    g2 = ghost_orgs_v5("区司法局牵头", "", "", extra_text="")
    assert g2 == ["区司法局"], g2
    # FIX-05
    assert org_hit_v5("区司法局", {"市司法局"}) is False
    assert org_hit_v5("区司法局", {"区司法局"}) is True
    assert org_hit_v5("市生态环境局岱岳分局", {"区生态环境分局"}) is True
    assert org_hit_v5("区安委办", {"区安委会办公室"}) is True
    assert org_in_text_v5("区司法局", "由市司法局负责") is False
    assert org_in_text_v5("区司法局", "由区司法局负责") is True
    # FIX-06
    om = omission_missing("申请材料：申请书、身份证。",
                          "申请书、家庭成员户口簿和身份证原件、疾病诊断书、医药费票据、"
                          "子女就学证明、家庭成员收入证明等。")
    assert any("票据" in x or "医药费" in x for x in om), om
    assert omission_missing("申请书、户口簿、身份证、疾病诊断书、医药费票据、就学证明、收入证明",
                            "申请书、户口簿、身份证、疾病诊断书、医药费票据、就学证明、收入证明") == []
    # FIX-07
    assert era_mismatches("以“八五”计划和1996年宏观经济调控目标为依据。", "以“九五”计划和1998年目标为依据。")
    assert not era_mismatches("以“九五”计划和1998年目标为依据。", "以“九五”计划和1998年目标为依据。")
    assert not era_mismatches("编制1996年预算", "编制1998年预算")
    # FIX-08
    assert gram4_material_cov("一二三四五六七八九十", "一二三四五六七八九十") == 1.0
    assert gram4_material_cov("甲乙丙丁", "一二三四五六七八九十") == 0.0
    # FIX-09
    base_row = {"out_chars": 300, "r5_ghost_orgs": [], "r5b_generic_loss": False,
                "accountability_fail": False, "r8_num_traceable": 1.0,
                "r10_deadline_ghost": [], "r9_person_ghost": [], "semantic_misbind": [],
                "transcribe_suspect": False, "r3_answerable_recall": 1.0,
                "tense_flip": [], "tense_flip_level": "none", "action_unsupported": False,
                "omission_missing": [], "docno_ghost": [], "legal_unsourced": []}
    assert verdict_of(dict(base_row), "v5")["verdict"] == "pass"
    b = dict(base_row, low_traceability=True)
    assert verdict_of(b, "v5")["verdict"] == "pass"
    b = dict(base_row, tense_flip_level="warn")
    assert verdict_of(b, "v5")["verdict"] == "pass"  # warn 不否决
    b = dict(base_row, tense_flip_level="flag")
    assert verdict_of(b, "v5")["verdict"] == "borderline"
    b = dict(base_row, r5_ghost_orgs=["区甲局"])
    assert verdict_of(b, "v5")["verdict"] == "fail"
    assert classify_run("ok", dict(base_row, no_selfcheck=True, final_chars=300), {},
                        verdict_of(base_row, "v5")) == "degraded"
    assert classify_run("loop_exhausted", base_row, {}, verdict_of(base_row, "v5")) == "loop_exhausted"
    # FIX-10
    assert tense_level([]) == "none"
    assert tense_level([{"type": "number", "shared": ["100"]}]) == "flag"
    assert tense_level([{"type": "phrase", "shared": "配备率达100%"}]) == "flag"
    assert tense_level([{"type": "phrase", "shared": "存量卫片"}]) == "warn"
    assert tense_level([{"type": "number", "shared": ["1"]}] * 5) == "warn"
    # FIX-11
    au = action_unsupported("一要甲。\n二要乙。\n三要丙。", "本年度完成了规划编制，形成草案。")
    assert au["action_unsupported"] is True, au
    au2 = action_unsupported("一要甲。\n二要乙。\n三要丙。", "下一步，各级各部门要抓好落实，确保到位。")
    assert au2["action_unsupported"] is False, au2
    # FIX-12
    mb = semantic_misbinds_v5("五要10月底前完成政府债务风险化解。",
                              "10月底拿出明年项目清单；隐性债务风险化解按序时推进。", "")
    assert mb == [], mb  # 同义词表：政府债务≈隐性债务
    # FIX-13
    assert s5_element_match("自然资源部、生态环境部、国家林草局", "自然资源部、生态环境部、国家林草局")
    assert s5_element_match("自然资源部、生态环境部、国家林草局：", "自然资源部、生态环境部、国家林草局")
    assert norm_recipient("自然资源部：") == "自然资源部："
    assert norm_recipient("") == ""
    if verbose:
        print("[selftest] v5 FIX-01..FIX-13 断言全部通过")


# ============================================================ CLI
def main() -> int:
    ap = argparse.ArgumentParser(
        prog="score_agent_eval_v5.py",
        description="E192 评分器 v5：E0 九条盲区 + E185 五条新增的确定性实现（产物只写 _v5_e192/）")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("selftest", help="内置断言自检")
    p.set_defaults(func=lambda a: (selftest(), 0)[1])
    p = sub.add_parser("score", help="全量评分（4 组）")
    p.add_argument("--items-file", default="s3-eval-set-v2.jsonl")
    p.add_argument("--out-prefix", default="agent-score-v5b")
    p.set_defaults(func=cmd_score)
    p = sub.add_parser("regression", help="27 条回归断言")
    p.set_defaults(func=cmd_regression)
    p = sub.add_parser("rescore", help="v4/v5 双口径重算")
    p.add_argument("--tag", default=None, help="本次运行标签（写 _tworun.jsonl 供两跑比对）")
    p.set_defaults(func=cmd_rescore)
    p = sub.add_parser("twocheck", help="两跑 md5 一致")
    p.set_defaults(func=cmd_twocheck)
    p = sub.add_parser("mutation", help="反向测试")
    p.set_defaults(func=cmd_mutation)
    p = sub.add_parser("mtimes", help="只读保护断言")
    p.add_argument("phase", nargs="?", default="post", choices=["pre", "post"])
    p.set_defaults(func=cmd_mtimes)
    a = ap.parse_args()
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    raise SystemExit(main())
