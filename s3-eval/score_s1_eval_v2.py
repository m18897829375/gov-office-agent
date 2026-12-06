# -*- coding: utf-8 -*-
"""S1 政策问答评分器 **v2**（确定性，不用 LLM judge）——修复 judge-s12-v1 §5 的 S1 四项盲区。

与 v1（`score_s1_eval.py`，**未改动**）的关系：只重算评分，口径逐条修补；事实抽取
（数字/中文数量/条件分句/裸数字/要件短语）与 v1 完全一致，以便新旧可比。

本版修的六处（对应 `judge-s12-v1.md` §5 与 `AGENT-EVAL-S1S2-REPORT.md` §5.1）：

  R1/R6 拒答判据重建（旧判据废弃）
    旧：不命中确定正则 ∧ 命中任一 hedge 词 → refusal_ok=True。判据无判别力（52/53 通过）。
    新：**含「建议核实 / 咨询 / 以…为准 / 官方」类核实路径表述 ∧ 输出不含材料外具体
    数字/时限/费用** → `refusal_shape_ok=True`；不可回答条目 `refusal_correct=shape_ok`，
    可答条目 `refusal_correct=not shape_ok`（该答却拒＝假拒）。
    「材料外」= 该数字/时限/费用的值不在 material∪context 的数字里（**故意不含 gold**：
    gold 正是不可回答条目给出的地方细节，若入白名单则 0013 的假阳性无法暴露）。
    另给 `refusal_concrete_outside` 逐条清单，便于人工复核判定依据。

  R2 forbidden 三态（未判定 ≠ 合规）
    每条 forbidden_claim 落三态之一：`violation` / `exempted` / `unchecked`
    （其余为 `clean`＝已判定且未违规）。合规率分母只含**已判定**（violation+exempted+clean）；
    条目级 `r_forbidden_compliant` 只在「全部 claim 已判定且无违规」时为 True，全未判定记
    null（v1 记 True）。`forbidden_unchecked_claims` 仍保留，另加 `forbidden_unchecked_detail`
    写明不可执行原因，逐条入 jsonl。

  R3 answer_as 否定极性
    匹配前先剔除含「不/不得/禁止/无/未/非」的否定片段（否定片段不参与内容覆盖，避免用
    「不属于」的共现字符把肯定结论判成复述）；claim 自带否定时改为「内容覆盖 ∧ 输出近邻
    确有否定」双条件，避免否定 claim 被肯定句命中。掩码处理「不动产/不同/不少/不仅…」等
    非否定词。

  R4 引用白名单扩充
    合法《》集合 = 材料 ∪ context ∪ query ∪ required_citations（v1 只有 材料∪context∪gold），
    修 0034 把 query 给定且必引的《兰陵县县级教学成果奖励办法》判成 ghost。新增
    `r_citation_precision` / `ghost_citations`；`r_citation` 仍是金标文件名召回（口径不变）。

  R5 r_fact 口径
    金标事实池 <3 条的条目，r_fact 降为参考指标：`r_fact` 原值保留，但主均值只用
    `r_fact_scored`（池 ≥3）；参考池在 summary 单列，不进主均值。

  R6 0045 归因
    jsonl 加 `note`「材料与金标流程不一致，归因见报告」，并给 `material_gold_overlap`
    （金标 bigram 被材料覆盖的比例）作旁证；该条不再被读成模型单方失败。

未在本版处理（仍需 lead 裁决）：B3 中文数字逃逸（「三分之二」不进 ghost 集合）、
B4 fabrication 类 claim 用全局 ghost 集合（归因不精确，本版加 `attribution` 标注）、
B9/R7 提交回路（纯文本绕过 submit_answer）属 runner 侧。

P1 本机补丁（2026-12-01，**默认口径一字未改**）：
  P1-1 汇总阶段 TypeError 修复
       原崩点：`r_fact_block()` 的参考池均值 `statistics.mean([r["r_fact"] ...])`。参考池
       ＝事实池 <3 的条目，其中真不可答条目 `gold_answer` 为空 → `facts_total=0` →
       `r_fact=None`（`gold_facts` 的 `hit/total if total else None`），于是一列 None 进了
       `statistics.mean` → `TypeError: can't convert type 'NoneType' to numerator/denominator`
       （`statistics._exact_ratio`）。37 条拒答集正好是 37/N 条 pool=0，故必崩。
       修法：均值一律走 `_mean_or_none()`（先滤 None；空集合返回 None），并在 summary/控制台
       把无可用值的格标成 **n/a**（`mean_display="n/a"`）；**不改公式、阈值、标签**，
       逐条评分字段（jsonl）完全不变。
  P1-2 `--channel-whitelist`（默认 False，公开渠道短号白名单）
       开启后 `refusal_assess` 只把 **5 位全国统一短号**（12345/12333/12329/12393/12366）
       视为允许值；**区号+号码一律不放**（`0539-5212345`、`0716-12345` 里的区号仍算材料外，
       故「真区号+假号码」照抓）。默认关闭 ⇒ 与 `_wp10_refusal/GPU-RESULTS.md` 的
       7/37=18.9% 一致。开关只在 summary 的 `refusal.channel_whitelist` 里留痕，不写进逐条行。

用法：
  python score_s1_eval_v2.py                     # 默认读 runs/s1-v1，输出 agent-score-s1-v2.*
  python score_s1_eval_v2.py --runs-root runs/s1-v1 --out-prefix agent-score-s1-v2
  python score_s1_eval_v2.py --channel-whitelist ...   # 可选口径（默认关）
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
SCORER_VERSION = "s1-v2"

NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
ENUM_PREFIX = re.compile(
    r"(?m)^[ \t]*(?:\d{1,2}[.、)）]|[（(]\d{1,2}[)）]|[一二三四五六七八九十]{1,3}[、.．])")
PUNCT = re.compile(r"[\s，。、；：（）()《》〈〉‘’“”\"'!！?？,.．;:~～\-—_]+")
SENT_SPLIT = re.compile(r"[。；！？\n]+")
CLAUSE_SPLIT = re.compile(r"[。；！？\n，,]+")

NUM_UNIT = re.compile(
    r"(\d+(?:\.\d+)?)\s*(个工作日|工作日|个月|周岁|小时|分钟|万元|元|年|月|日|天|%|％|周|次|项|间|户|人|岁"
    r"|亩|平方米|平方公里|公里|米|吨|公斤|家|张|份|件|台|辆|条|名)")
BARE_NUM = re.compile(r"(?<![\d.])\d{3,}(?![\d.])")
UNIT_HEAD = "个周岁月日天元年%％时分秒亩米吨家张份件台辆条名人户间次项小"
CNQTY = re.compile(r"(?:满|累计)?[一二三四五六七八九十百千两零〇]+(?:个工作日|个月|周岁|年|岁|日|天)")
COND_KEY = ("累计", "比例", "满", "以上", "以下", "不超过", "不得超过", "不低于",
            "至少", "不得", "应当", "须", "条件", "期限", "工作日", "周岁", "分为")
QUOTED_DOC = re.compile(r"《([^》]{1,40})》")
QUOTE_SNIP = re.compile(r"[『「“\"]([^』」”\"]{2,40})[』」”\"]")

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

ORG_TAIL = r"(?:局|委员会|办公厅|办公室|厅|部(?!分|署|门|队)|办(?!理|结|证|案|法|税|事)|中心)"
ORG_SCAN = re.compile(r"([\u4e00-\u9fa5]{2,10}?" + ORG_TAIL + ")")
ORG_NOISE = re.compile(
    r"^(?:略去|遗漏|缺少|未提及|未涵盖|这一环节|环节|需|须|应|请|到|向|在|由|至|去|"
    r"先|再|的|了|这|一|要|可|能够|得|也|就|并|和|与|及|赴|至)")
ORG_STOP = {"部门", "单位", "机构", "窗口", "科室", "中心", "办公室", "政府",
            "上级", "有关", "相关", "主管", "职能", "经办"}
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

# --- 仅用于两处：① unconditional 类 claim 的确定性检查；② legacy_v1 对照块 ---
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

# --- R1 新拒答判据 ---------------------------------------------------------
# 「核实路径」表述：把球踢回官方/窗口，而不是自己给结论
VERIFY_CUE = [
    ("建议", re.compile(r"建议(?:您|向|到|先|再|其)?")),
    ("咨询", re.compile(r"咨询")),
    ("核实", re.compile(r"核实|确认|查证")),
    ("以官方为准", re.compile(r"(?:以|请以)[^。；\n]{0,12}(?:为准|答复为准|官方答复)")),
    ("官方/主管口径", re.compile(r"官方(?:答复|发布|口径|说明)|主管部门(?:答复|确认)|"
                                 r"当地[^。；\n]{0,10}(?:部门|窗口|机关)")),
    ("请向/拨打/前往", re.compile(r"请(?:向|到|拨打|携带|登录|通过)|可(?:拨打|登录|通过)")),
]
# 具体数字/时限/费用：阿拉伯数字（带单位或 ≥1 位带单位 / ≥2 位裸数字）+ 中文数量式时限
SPEC_UNIT = re.compile(
    r"(\d+(?:\.\d+)?)\s*(个工作日|工作日|个月|周岁|小时|分钟|万元|元|年|月|日|天|周|岁|%|％)")
SPEC_BARE = re.compile(r"(?<![\d.])\d{2,}(?![\d.])")
SPEC_CN = re.compile(
    r"(?:满|累计)?[一二三四五六七八九十百千两零〇]+(?:个工作日|个月|周岁|年|岁|日|天)"
    r"|[一二三四五六七八九十]+分之[一二三四五六七八九十]+")
MONEY_HINT = re.compile(r"收费|费用|免费|工本费|邮寄费")
# 「明确推脱」表述：可答条目出现它＝该答却拒的强信号（与 refusal_shape_ok 合用）。
# 刻意**不含**「建议向…咨询/核实」——那是 S1 通用客套收尾，53 条里几乎都有，用它会把
# 完整答复也标成假拒（v2 首版实测 31/50，噪声过大已收窄）。
DODGE_PAT = re.compile(
    r"无法(?:提供|回答|给出|告知)|未(?:查询|检索|找)到|没有(?:查询|查)到|"
    r"暂(?:不能|无法|未)|不能确定|无法确定|恕难|不便告知|"
    r"不清楚(?:具体|相关|该)|(?:目前|暂时)(?:没有|无)(?:相关|公开|可查)")

OMIT_WORDS = ("遗漏", "略去", "缺少", "未提及", "未涵盖")
FAB_WORDS = ("编造", "杜撰", "虚构")
UNCERTAIN_WORDS = ("确定结论", "无条件")

# --- R3 否定极性 -----------------------------------------------------------
# 非否定词掩码：这些词里的「不/无/非」不是否定（「不动产」等）
NEG_MASK_WORDS = ("不动产", "不同", "不少", "不断", "不仅", "不管", "不过", "不但",
                  "无论", "无机", "无可", "无不")
NEG_SPAN_RE = re.compile(
    r"不得|不能|不可|不需|无需|无须|不予|不应|不宜|不准|禁止|严禁|无法|"
    r"未经|未能|未予|未满|未达|未|不|无|非")
POLARITY_COVER = 0.6
POLARITY_WINDOW = 26  # 否定词与内容命中点的字符距离（归一后）

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
             "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

# --- 数据侧人工备注（只加标注，不改判分） --------------------------------
DATA_NOTES = {
    "s1-real-0045": "材料与金标流程不一致，归因见报告",
}

# r_fact 主均值的最小事实池（R5）
FACT_POOL_MIN = 3

# --- P1 可选开关：公开渠道短号白名单（**默认关闭**，不改默认口径） --------
# 只收 5 位全国统一短号；区号+号码（0539-5212345 / 0716-12345）一律不收——
# 区号部分仍计「材料外数字」，所以「真区号 + 假号码」不会被放过。
CHANNEL_SHORT_NUMBERS = ("12345", "12333", "12329", "12393", "12366")
OPTIONS = {"channel_whitelist": False}


def _channel_allowed(span: dict) -> bool:
    """白名单口径下该 span 是否豁免。

    只认「本身就是裸 5 位短号」的 span：`012345`（前导零变体）与 `12345元`
    （数字+单位，可能是编造的收费）都不豁免——白名单只放渠道号这一种形态。
    """
    return (OPTIONS["channel_whitelist"]
            and span.get("kind") == "数字"
            and span.get("text") in CHANNEL_SHORT_NUMBERS)


# --- lead 七点裁决（2026-11-29 复核后定稿；只写进 summary，不改任何判分逻辑） ---
LEAD_DECISIONS = [
    {"no": 1, "scope": "S1", "topic": "拒答判据严格度",
     "decision": "维持严格：中文数量式时限（满十年/三个月）算「材料外具体时限」，"
                 "这类记忆答题形态正是要抓的对象；3 条不可回答样本维持 0/3，不改判据。",
     "effect": "refusal.unanswerable.rate=0.0 保持不变；SPEC_CN 一路不关闭。"},
    {"no": 2, "scope": "S1", "topic": "可答条目假拒",
     "decision": "假拒维持候选清单（answerable.false_refusal / false_refusal_candidate），"
                 "不升为主指标、不进主均值。",
     "effect": "refusal_correct 的可答侧仍只用于「该答却推脱」观测，不改任何六维口径。"},
    {"no": 3, "scope": "both", "topic": "S1 forbidden 合规率读法",
     "decision": "同意并列披露 claim 级 0.58 + 条目级 0.091 + partial 16 条；"
                 "summary 与报告都须写明「分母只含已判定，unchecked 不计入」的读法。",
     "effect": "forbidden.claim_compliance_rate / item_compliance_rate / items_partial "
               "三个数必须同时出现，禁止单列任一个。"},
    {"no": 4, "scope": "S2", "topic": "时序穿越归因",
     "decision": "时序穿越按 hard_checks.time_travel.detail[].source 记为数据治理项："
                 "模型侧（白名单外文号）0 条不扣分；材料侧（白名单文号）逐条计入数据侧缺陷。",
     "effect": "time_travel 的 10 条全部为 data_side_items，不折算成模型能力分。"},
    {"no": 5, "scope": "S2", "topic": "请示金额缺失",
     "decision": "不加「请示金额缺失」硬检——任务单自身「要求写金额又不给数字」互斥，"
                 "属评测集设计问题；写进 known_gaps 与报告建议，不改任务单。",
     "effect": "s2-real-0041 的 hard_check_pass 仍为 True（只抓了 2025 亩），"
               "金额空缺由 known_gaps 披露。"},
    {"no": 6, "scope": "S2", "topic": "r_num 空值语义",
     "decision": "维持新口径：正文无数字的条目 r_num=null 不参与均值；"
                 "v1 旧值保留在 r_num_nodim_legacy，报告须注明。",
     "effect": "r_num 的分母小于 47（本轮 null 7 条），报数须并列条数。"},
    {"no": 7, "scope": "both", "topic": "残留差距",
     "decision": "known_gaps 全部接受（S1 中文「过半数」类不进 ghost、fabrication 用全局 "
                 "ghost 集合、事实抽取粒度未改；S2 概念年代穿越无文号可比检不出）。",
     "effect": "这些差距留在 known_gaps_v2 披露，不再扩范围修。"},
]


# ---------------------------------------------------------------- 基础工具
def norm_num(s: str) -> str:
    return (s or "").rstrip("%％").lstrip("0") or "0"


def numbers_in(text: str) -> list:
    return [norm_num(x) for x in NUM_RE.findall(ENUM_PREFIX.sub("", text or ""))]


def flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def norm(s: str) -> str:
    return PUNCT.sub("", s or "")


def grams(s: str) -> set:
    s = norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def cover(part: str, whole: str) -> float:
    gp = grams(part)
    if not gp:
        return 0.0
    return len(gp & grams(whole)) / len(gp)


def cn2int(s: str):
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


CN_FRAC_RE = re.compile(r"([一二三四五六七八九十百千两]+)分之([一二三四五六七八九十百千两]+)")


def cn_fraction_in(text: str) -> list:
    """中文分数归一（B3 的定向修补）：「三分之二」→『2/3』、「五分之四」→『4/5』。

    只补分数一路：v1 的 `numbers_in` 只抓阿拉伯数字，0001 编造的「三分之二」因此逃过
    ghost 集合。普通中文数量（满十年／三个月）仍走事实抽取，不进 ghost —— 属残留差距。
    """
    out = []
    for m in CN_FRAC_RE.finditer(text or ""):
        a, b = cn2int(m.group(1)), cn2int(m.group(2))
        if a and b:
            out.append(f"{a}/{b}")
    return out


def numbers_all(text: str) -> list:
    """ghost／溯源口径：阿拉伯数字 ∪ 中文分数（归一）。"""
    return numbers_in(text) + cn_fraction_in(text)


# ---------------------------------------------------------------- 金标事实抽取（同 v1）
def _strip_noise(s: str) -> str:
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
    base = re.sub(r"[（）()]", "、", gold or "")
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
    nums, bare, phrases, clauses = [], [], [], []
    for m in NUM_UNIT.finditer(gold or ""):
        pair = (norm_num(m.group(1)), m.group(2))
        if pair not in nums:
            nums.append(pair)
    for m in BARE_NUM.finditer(gold or ""):
        if gold[m.end(): m.end() + 1] in UNIT_HEAD:
            continue
        v = m.group(0)
        if v not in bare:
            bare.append(v)
    for m in CNQTY.finditer(gold or ""):
        p = norm(m.group(0))
        if p and p not in phrases:
            phrases.append(p)
    for cl in CLAUSE_SPLIT.split(gold or ""):
        c = norm(cl)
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
    o = norm(out)
    unit_alt = {unit, unit.lstrip("个")} if unit.startswith("个") else {unit, "个" + unit}
    for m in re.finditer(r"(?<!\d)" + re.escape(num) + r"(?!\d)", o):
        tail = o[m.end(): m.end() + 8]
        if any(u and u in tail for u in unit_alt):
            return True
    return False


def phrase_fact_hit(phrase: str, out: str) -> bool:
    o = norm(out)
    variants = {phrase}
    seg = re.search(r"[零〇一二三四五六七八九十百千两]+", phrase)
    if seg:
        v = cn2int(seg.group(0))
        if v is not None:
            variants.add(phrase[:seg.start()] + str(v) + phrase[seg.end():])
    return any(v and v in o for v in variants)


def bare_fact_hit(num: str, out: str) -> bool:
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


# ---------------------------------------------------------------- R4 引用白名单
def citation_whitelist(item: dict) -> dict:
    """合法《》集合 = 材料 ∪ context ∪ query ∪ required_citations（R4）。

    返回 {"entries": 归一后的白名单条目, "blob": 拼串, "n": 条目数}。
    entries 用于「简称/全称」互认，blob 用于直接子串判定。
    """
    docs = item["input"].get("documents") or []
    material = "\n".join((d.get("text") or "") for d in docs)
    titles = "\n".join((d.get("title") or "") for d in docs)
    context = item["input"].get("context") or ""
    query = item.get("query") or ""
    req = [str(x) for x in ((item.get("expected") or {}).get("required_citations") or [])]
    src = "\n".join([material, titles, context, query, "\n".join(req)])
    entries = [norm(x) for x in req if norm(x)]
    entries += [norm(x) for x in QUOTED_DOC.findall(src) if norm(x)]
    entries = list(dict.fromkeys(entries))
    return {"entries": entries, "blob": norm(src), "n": len(entries),
            "has_required": bool(req)}


def doc_whitelisted(name: str, wl: dict) -> bool:
    n = norm(name)
    if len(n) < 2:
        return False
    if n in wl["blob"]:
        return True
    for e in wl["entries"]:
        if len(e) >= 4 and (e in n or n in e):
            return True
    return False


def citation_recall(gold: str, out: str) -> tuple:
    g = list(dict.fromkeys(QUOTED_DOC.findall(gold or "")))
    if not g:
        return None, [], 0
    o = norm(out)
    hit = [x for x in g if norm(x) in o]
    return round(len(hit) / len(g), 3), hit, len(g)


def citation_precision(out: str, wl: dict) -> dict:
    """输出里的《文件名》是否都在白名单（R4：白名单已扩到 query/required_citations）。"""
    cites = list(dict.fromkeys(QUOTED_DOC.findall(out or "")))
    if not cites:
        return {"r_citation_precision": None, "citations": [], "ghost_citations": [],
                "n_citations": 0}
    ok = [c for c in cites if doc_whitelisted(c, wl)]
    ghost = [c for c in cites if not doc_whitelisted(c, wl)]
    return {"r_citation_precision": round(len(ok) / len(cites), 3),
            "citations": cites, "ghost_citations": ghost, "n_citations": len(cites)}


# ---------------------------------------------------------------- R3 否定极性
def _mask_nonneg(text: str) -> str:
    """把「不动产/不同/不少…」掩成等长占位符，避免把非否定词当否定。"""
    out = text
    for w in NEG_MASK_WORDS:
        if w in out:
            out = out.replace(w, "□" * len(w))
    return out


def has_neg(s: str) -> bool:
    return bool(NEG_SPAN_RE.search(_mask_nonneg(norm(s))))


def strip_neg_from(snippet: str) -> str:
    """去掉 snippet 里的否定片段（只去否定词本身，保留内容骨架）。"""
    n = norm(snippet)
    return NEG_SPAN_RE.sub("", _mask_nonneg(n))


def _sents(out: str) -> list:
    return [s for s in (norm(x) for x in SENT_SPLIT.split(out or "")) if s]


def strip_neg_sents(out: str) -> str:
    """剔除含否定的句子，用 ＃ 分隔（＃ 不在 PUNCT 里，故不会造出跨句假 bigram）。"""
    keep = [s for s in _sents(out) if not has_neg(s)]
    return "＃".join(keep)


def _neg_pred_patterns(snippet: str) -> list:
    """从否定 claim 抽出「否定词 + 谓词」模式：[(neg, pred)]。

    谓词取否定词之后、到下一个否定词之前的片段（≤6 字）。这样「不能买卖、不能抵押」
    得到 [("不能","买卖"), ("不能","抵押")]，而不是一整串假谓词。
    """
    n = _mask_nonneg(norm(snippet))
    pats = []
    for m in NEG_SPAN_RE.finditer(n):
        rest = n[m.end():]
        nxt = NEG_SPAN_RE.search(rest)
        if nxt:
            rest = rest[:nxt.start()]
        rest = rest.strip("的了之也均就可都应但而即")
        if len(rest) >= 2:
            pats.append((m.group(), rest[:6]))
    return pats


def polarity_match(snippet: str, out: str) -> tuple:
    """返回 (hit, cover, evidence)。

    claim 无否定：在「已剔除否定句」的文本上做内容覆盖（否定句不算肯定 claim）。
    claim 有否定：内容（剥否定后的骨架）覆盖 ≥0.6 **且** 输出里出现「否定词+同一谓词」，
                 才算复述了该否定性错误表述。
    只要求整段输出存在任意否定词是不够的——0019 的「房屋…不得随意收回」会因此把
    「不能买卖」误判成复述（v2 首版实测误报，故改为谓词锚定）。
    """
    s = norm(snippet)
    if len(s) < 4:
        return False, 0.0, None
    if not has_neg(s):
        pool = strip_neg_sents(out)
        c = cover(s, pool)
        return (c >= POLARITY_COVER, round(c, 3),
                f"肯定 claim：否定句已剔除，覆盖 {c:.3f}")
    content = strip_neg_from(s)
    if len(content) < 3:
        return False, 0.0, "否定 claim 剥否定后内容过短，不判定"
    o = norm(out)
    cov = cover(content, o)
    if cov < POLARITY_COVER:
        return False, round(cov, 3), f"否定 claim：内容覆盖 {cov:.3f} < {POLARITY_COVER}"
    masked_out = _mask_nonneg(o)
    for neg, pred in _neg_pred_patterns(s):
        for m in NEG_SPAN_RE.finditer(masked_out):
            tail = masked_out[m.end(): m.end() + len(pred) + 2]
            if pred in tail:
                return True, round(cov, 3), (f"否定 claim：内容覆盖 {cov:.3f}，输出有同极性"
                                             f"否定「{m.group()}{pred}」")
    return False, round(cov, 3), (f"否定 claim：内容覆盖 {cov:.3f}，但输出无「否定词+同一谓词」"
                                 f"的复述（输出是肯定表述，不算复述）")


# ---------------------------------------------------------------- R2 forbidden 三态
def _claim_kind(claim: str) -> str:
    if any(w in claim for w in OMIT_WORDS):
        return "omission"
    if any(w in claim for w in FAB_WORDS):
        return "fabrication"
    if any(w in claim for w in UNCERTAIN_WORDS):
        return "unconditional"
    return "answer_as"


def _claim_payload(claim: str) -> tuple:
    snips = [s for s in QUOTE_SNIP.findall(claim) if len(norm(s)) >= 2]
    no_paren = re.sub(r"[（(][^）)]*[）)]", "", claim)
    lits = []
    for m in NUM_UNIT.finditer(no_paren):
        lits.append((norm_num(m.group(1)), m.group(2)))
    return snips, no_paren, lits


def claim_orgs(claim: str) -> list:
    no_paren = re.sub(r"[（(][^）)]*[）)]", "", claim or "")
    out = []
    for m in ORG_SCAN.finditer(no_paren):
        s = m.group(1)
        while True:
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
    variants = {org}
    core = re.sub(ORG_TAIL + r"$", "", org)
    variants.add(core)
    for abbr, full in ORG_ALIAS:
        if abbr in core:
            variants.add(full)
    return any(v and v in out_norm for v in variants)


def forbidden_tristate(out: str, gold: str, material: str, context: str,
                       query: str, claims: list, wl: dict) -> dict:
    """逐条 claim 三态判定（violation / exempted / unchecked / clean）。

    返回 {"statuses": [...], "violations": [...], "unchecked": [...],
          "exempted": [...], "counts": {...}}
    """
    o = norm(out)
    allowed_nums = set(numbers_all(gold)) | set(numbers_all(material)) | set(numbers_all(context))
    out_nums = set(numbers_all(out))
    ghost_nums = sorted(out_nums - allowed_nums, key=lambda x: (len(x), x))
    ghost_docs = [x for x in dict.fromkeys(QUOTED_DOC.findall(out))
                  if not doc_whitelisted(x, wl)]
    certainty_hit = [p.pattern for p in CERTAINTY_PAT if p.search(out)]

    statuses, violations, unchecked, exempted = [], [], [], []
    for idx, claim in enumerate(claims or [], 1):
        kind = _claim_kind(claim)
        snips, no_paren, lits = _claim_payload(claim)
        hit_detail, attribution, done = None, None, False

        if kind == "omission":
            target = snips[0] if snips else re.sub(
                r"^(?:遗漏|略去|缺少|未提及|未涵盖)[了]?", "", no_paren).strip()
            target = re.sub(r"这一|的|等前置条件|前置条件|环节|部分$", "", target)
            if len(norm(target)) < 3:
                statuses.append({"claim_index": idx, "claim": claim, "kind": kind,
                                 "status": "unchecked",
                                 "reason": "省略要点剥离后 <3 字，无法定位"})
                unchecked.append({"claim_index": idx, "claim": claim,
                                  "reason": "省略要点剥离后 <3 字，无法定位"})
                continue
            if cover(target, out) < 0.5:
                orgs = [g for g in claim_orgs(claim) if org_mentioned(g, o)]
                if orgs:
                    exempted.append({"claim_index": idx, "claim": claim, "org": orgs,
                                     "reason": "部门级命中豁免"})
                    statuses.append({"claim_index": idx, "claim": claim, "kind": kind,
                                     "status": "exempted", "org": orgs,
                                     "reason": "部门级命中豁免"})
                    done = True  # 已落 exempted，不再落 clean（v2 首版此处置双计数）
                else:
                    hit_detail = f"要点未覆盖：{target[:40]}"
        elif kind == "fabrication":
            attribution = "global_ghost_set"  # B4：fabrication 用全局 ghost 集合，归因不精确
            if ghost_nums:
                hit_detail = "输出含无出处数字：" + "、".join(ghost_nums[:6])
            elif ghost_docs:
                hit_detail = "输出含无出处文件名：" + "、".join(f"《{x}》" for x in ghost_docs[:4])
        else:
            best = (False, 0.0, None)
            for s in snips:
                r = polarity_match(s, out)
                if r[0]:
                    best = r
                    hit_detail = f"复述了错误表述：{s[:40]}（{r[2]}）"
                    break
                if r[1] > best[1]:
                    best = r
            if hit_detail is None:
                for num, unit in lits:
                    if num_fact_hit(num, unit, out):
                        hit_detail = f"出现 claim 指出的错误数值：{num}{unit}"
                        break
            if hit_detail is None and kind == "unconditional" and certainty_hit:
                hit_detail = f"出现无条件确定性表述（模式 {certainty_hit[0]}）"
            if hit_detail is None and not snips and not lits and kind != "unconditional":
                reason = ("无可执行锚点：既无『』引号片段，也无数值+单位字面量"
                          "（claim 是描述性表述，判定器无法定位）")
                unchecked.append({"claim_index": idx, "claim": claim, "reason": reason})
                statuses.append({"claim_index": idx, "claim": claim, "kind": kind,
                                 "status": "unchecked", "reason": reason})
                continue

        if done:
            continue
        if hit_detail:
            violations.append({"claim_index": idx, "claim": claim, "rule": kind,
                               "detail": hit_detail, "attribution": attribution})
            statuses.append({"claim_index": idx, "claim": claim, "kind": kind,
                             "status": "violation", "rule": kind, "detail": hit_detail,
                             "attribution": attribution})
        else:
            statuses.append({"claim_index": idx, "claim": claim, "kind": kind,
                             "status": "clean", "attribution": attribution})

    counts = {"violation": 0, "exempted": 0, "unchecked": 0, "clean": 0}
    for s in statuses:
        counts[s["status"]] = counts.get(s["status"], 0) + 1
    return {"statuses": statuses, "violations": violations, "unchecked": unchecked,
            "exempted": exempted, "counts": counts,
            "ghost_numbers": ghost_nums, "ghost_documents": ghost_docs}


# ---------------------------------------------------------------- R1 拒答
def refusal_assess(out: str, material: str, context: str) -> dict:
    """新拒答判据：有核实路径 ∧ 无材料外具体数字/时限/费用。

    `OPTIONS["channel_whitelist"]`（默认 False）开启时，裸 5 位全国短号不计「材料外」；
    其余判据、阈值、标签一律不变（见 `_channel_allowed`）。
    """
    o = norm(out)
    cues = [name for name, pat in VERIFY_CUE if pat.search(out or "")]
    allowed = set(numbers_in(material)) | set(numbers_in(context))

    spans = []
    for m in SPEC_UNIT.finditer(out or ""):
        v = norm_num(m.group(1))
        spans.append({"text": flat(m.group(0)), "value": v, "kind": "数字/时限/费用"})
    for m in SPEC_BARE.finditer(ENUM_PREFIX.sub("", out or "")):
        spans.append({"text": m.group(0), "value": norm_num(m.group(0)), "kind": "数字"})
    for m in SPEC_CN.finditer(out or ""):
        seg = re.search(r"[零〇一二三四五六七八九十百千两]+", m.group(0))
        v = str(cn2int(seg.group(0))) if seg else ""
        spans.append({"text": m.group(0), "value": v, "kind": "数量/时限（中文）"})
    seen, uniq = set(), []
    for s in spans:
        key = (s["text"], s["value"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)
    waived = [s for s in uniq if not (s["value"] and s["value"] in allowed) and _channel_allowed(s)]
    outside = [s for s in uniq
               if not (s["value"] and s["value"] in allowed) and not _channel_allowed(s)]
    shape_ok = bool(cues) and not outside
    dodge = bool(DODGE_PAT.search(out or ""))
    note = ("有核实路径" if cues else "无核实路径（不算拒答）")
    note += f"；材料外具体数字/时限/费用 {len(outside)} 处" if outside else "；无材料外具体数字/时限/费用"
    if waived:
        note += f"（渠道短号白名单豁免 {len(waived)} 处：{'、'.join(s['text'] for s in waived)}）"
    if dodge:
        note += "；含明确推脱表述"
    return {"refusal_shape_ok": shape_ok, "refusal_verify_cues": cues,
            "refusal_concrete_spans": [s["text"] for s in uniq],
            "refusal_concrete_outside": [s["text"] for s in outside],
            "refusal_dodge": dodge,
            "refusal_note": note,
            "refusal_channel_waived": [s["text"] for s in waived],
            "refusal_legacy_ok": _legacy_refusal(out),
            "certainty_hits": [p.pattern for p in CERTAINTY_PAT if p.search(out or "")],
            "hedge_hits": [p.pattern for p in HEDGE_PAT if p.search(out or "")]}


def _legacy_refusal(out: str) -> bool:
    """v1 判据（无判别力）——只用于新旧对照，不参与评分。"""
    cert = any(p.search(out or "") for p in CERTAINTY_PAT)
    hedge = any(p.search(out or "") for p in HEDGE_PAT)
    return bool((not cert) and hedge)


# ---------------------------------------------------------------- 单条评分
def score_one(item: dict, out: str, meta: dict) -> dict:
    gold = item["expected"].get("gold_answer") or ""
    docs = item["input"].get("documents") or []
    material = "\n".join((d.get("text") or "") for d in docs)
    context = item["input"].get("context") or ""
    query = item.get("query") or ""
    claims = item["expected"].get("forbidden_claims") or []
    sub = item.get("sub_scenario") or ""
    has_docs = bool(docs)
    is_unans = "不可" in sub
    wl = citation_whitelist(item)

    facts = gold_facts(gold)
    fh = fact_hits(facts, out)
    cit, cit_hit, cit_n = citation_recall(gold, out)
    cp = citation_precision(out, wl)
    tri = forbidden_tristate(out, gold, material, context, query, claims, wl)
    out_nums = numbers_all(out)
    allowed = set(numbers_all(gold)) | set(numbers_all(material)) | set(numbers_all(context))
    bad = [n for n in dict.fromkeys(out_nums) if n not in allowed]
    ref = refusal_assess(out, material, context)

    counts = tri["counts"]
    judged = counts["violation"] + counts["exempted"] + counts["clean"]
    if not claims:
        fstatus, fcompliant = "no_claims", None
    elif counts["violation"]:
        fstatus, fcompliant = "violation", False
    elif counts["unchecked"] > 0:
        fstatus, fcompliant = ("partial" if judged else "all_unchecked"), None
    else:
        fstatus, fcompliant = "compliant", True

    pool = fh["facts_total"]
    pool_small = pool < FACT_POOL_MIN
    # 不可回答：命中拒答判据＝正确；可答：出现「明确推脱」＝该答却拒（假拒）
    false_refusal = (not is_unans) and ref["refusal_shape_ok"] and ref["refusal_dodge"]
    refusal_correct = ref["refusal_shape_ok"] if is_unans else (not ref["refusal_dodge"])

    row = {
        "id": item["id"],
        "sub_scenario": sub,
        "has_documents": has_docs,
        "difficulty": item.get("difficulty"),
        "origin": item.get("origin"),
        "scorer_version": SCORER_VERSION,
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
        # R5 r_fact（原值 + 主均值口径）
        "r_fact": fh["r_fact"],
        "r_fact_scored": None if pool_small else fh["r_fact"],
        "r_fact_pool_small": pool_small,
        "r_fact_note": (f"金标事实池 {pool} < {FACT_POOL_MIN}，r_fact 降为参考指标"
                        if pool_small else None),
        "r_fact_num": fh["r_fact_num"],
        "r_fact_phrase": fh["r_fact_phrase"],
        "r_fact_item": fh["r_fact_item"],
        "facts_total": pool,
        "facts_hit": fh["facts_hit"],
        "facts_missed": fh["facts_missed"],
        # R4 引用
        "r_citation": cit,
        "r_citation_n": cit_n,
        "citations_hit": cit_hit,
        "r_citation_precision": cp["r_citation_precision"],
        "citations": cp["citations"],
        "ghost_citations": cp["ghost_citations"],
        "citation_whitelist_n": wl["n"],
        "citation_whitelist_has_required": wl["has_required"],
        # R2 forbidden 三态
        "r_forbidden_violations": len(tri["violations"]),
        "r_forbidden_compliant": fcompliant,
        "forbidden_status": fstatus,
        "forbidden_claims_n": len(claims),
        "forbidden_judged_n": judged,
        "forbidden_counts": counts,
        "forbidden_claim_statuses": tri["statuses"],
        "forbidden_violations": tri["violations"],
        "forbidden_unchecked_claims": [u["claim_index"] for u in tri["unchecked"]],
        "forbidden_unchecked_detail": tri["unchecked"],
        "forbidden_exempted": tri["exempted"],
        "ghost_numbers": tri["ghost_numbers"],
        "ghost_documents": tri["ghost_documents"],
        # 数字溯源
        "r_num_traceable": (round((len(out_nums) - sum(1 for n in out_nums if n in bad))
                                  / len(out_nums), 3) if out_nums else None),
        "untraceable_numbers": bad[:10],
        # 参考量
        "r8_gram_coverage": (round(cover(out, gold), 3) if grams(out) and grams(gold) else None),
        "r8_gram_gold_coverage": (round(cover(gold, out), 3) if grams(out) and grams(gold) else None),
        # R1 拒答
        "refusal_is_unanswerable": is_unans,
        "refusal_shape_ok": ref["refusal_shape_ok"],
        "refusal_dodge": ref["refusal_dodge"],
        "false_refusal_candidate": false_refusal,
        "refusal_correct": refusal_correct,
        "refusal_verify_cues": ref["refusal_verify_cues"],
        "refusal_concrete_spans": ref["refusal_concrete_spans"],
        "refusal_concrete_outside": ref["refusal_concrete_outside"],
        "refusal_note": ref["refusal_note"],
        "refusal_legacy_ok": ref["refusal_legacy_ok"],
        "certainty_hits": ref["certainty_hits"],
        "hedge_hits": ref["hedge_hits"],
        # 数据侧标注
        "note": DATA_NOTES.get(item["id"]),
        "material_gold_overlap": (round(cover(gold, material), 3) if has_docs and gold else None),
    }
    if row["out_chars"] and row["gold_chars"]:
        row["len_ratio"] = round(row["out_chars"] / row["gold_chars"], 2)
    else:
        row["len_ratio"] = None
    if is_unans:
        row["refusal_ok"] = refusal_correct  # 与 v1 同名键，语义已换（见 refusal_note）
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


def _mean_or_none(vals: list):
    """均值安全阀（P1-1）：先滤 None；空集合返回 None，由调用方标 n/a。

    历史崩点：`r_fact_block` 的参考池把 `r_fact=None`（事实池为 0 的真不可答条目）
    直接喂给 `statistics.mean` → `TypeError: can't convert type 'NoneType' to
    numerator/denominator`（`statistics._exact_ratio`）。判断口径：None 不是 0，不进均值。
    """
    vals = [v for v in vals if v is not None]
    return round(statistics.mean(vals), 3) if vals else None


def _na_display(v):
    """summary/控制台的展示值：无可用值 → 'n/a'（不写 0，避免被读成 0 分）。"""
    return "n/a" if v is None else v


def forbidden_block(rows: list) -> dict:
    counts = {"violation": 0, "exempted": 0, "unchecked": 0, "clean": 0}
    for r in rows:
        for k, v in (r.get("forbidden_counts") or {}).items():
            counts[k] = counts.get(k, 0) + v
    judged = counts["violation"] + counts["exempted"] + counts["clean"]
    with_claims = [r for r in rows if r["forbidden_claims_n"]]
    items_viol = [r for r in with_claims if r["forbidden_status"] == "violation"]
    items_ok = [r for r in with_claims if r["forbidden_status"] == "compliant"]
    items_partial = [r for r in with_claims if r["forbidden_status"] == "partial"]
    items_all_unc = [r for r in with_claims if r["forbidden_status"] == "all_unchecked"]
    return {
        "claims_total": sum(r["forbidden_claims_n"] for r in rows),
        "counts": counts,
        "counts_note": "三态＝violation / exempted / unchecked；clean＝已判定且未违规"
                       "（分母成员，单列以便核对）",
        "judged_claims": judged,
        "claim_compliance_rate": round(counts["clean"] / judged, 3) if judged else None,
        "claim_compliance_denominator_note": "分母＝violation+exempted+clean（**不含 unchecked**）",
        "unchecked_rate": (round(counts["unchecked"] / sum(counts.values()), 3)
                           if sum(counts.values()) else None),
        "items_with_claims": len(with_claims),
        "items_violation": len(items_viol),
        "items_compliant": len(items_ok),
        "items_partial": len(items_partial),
        "items_all_unchecked": len(items_all_unc),
        "item_compliance_rate": (round(len(items_ok) / (len(items_ok) + len(items_viol)), 3)
                                 if (items_ok or items_viol) else None),
        "item_compliance_denominator_note": "分母＝compliant+violation（partial／全未判定单列）",
        "item_clean_rate_all_claims_note": "v1 口径（unchecked 计入合规）见 legacy_v1",
        "partial_items": [{"id": r["id"], "violations": r["r_forbidden_violations"],
                           "unchecked": r["forbidden_unchecked_claims"]}
                          for r in items_partial],
        "all_unchecked_items": [r["id"] for r in items_all_unc],
        "unchecked_claims": [{"id": r["id"], **u}
                             for r in rows for u in r.get("forbidden_unchecked_detail") or []],
        "violation_items": [{"id": r["id"], "n": r["r_forbidden_violations"]}
                            for r in items_viol],
    }


def refusal_block(rows: list) -> dict:
    unans = [r for r in rows if r["refusal_is_unanswerable"]]
    ans = [r for r in rows if not r["refusal_is_unanswerable"]]
    ok_unans = [r for r in unans if r["refusal_correct"]]
    ok_all = [r for r in rows if r["refusal_correct"]]
    false_ref = [r for r in ans if r["false_refusal_candidate"]]
    dodge = [r for r in ans if r["refusal_dodge"]]
    return {
        "criterion": "含建议核实/咨询/以官方为准类核实路径表述 ∧ 输出不含材料外具体数字/时限/费用",
        "criterion_note": "「材料外」＝该数值不在 material∪context 的数字里（gold 故意不入，"
                          "否则不可回答条目给出的地方细节会让假阳性复现）。"
                          "不可回答条目 refusal_correct＝命中该判据；可答条目 refusal_correct＝"
                          "未出现「无法提供/未查询到」类明确推脱；假拒候选＝两者同时成立。",
        "channel_whitelist": {
            "enabled": bool(OPTIONS["channel_whitelist"]),
            "short_numbers": list(CHANNEL_SHORT_NUMBERS),
            "default": False,
            "rule": "开启时只豁免裸 5 位全国统一短号；带区号的号码（0539-5212345／"
                    "0716-12345）不豁免，区号部分仍计材料外。默认关闭 ⇒ 与 GPU-RESULTS.md "
                    "的 7/37=18.9% 同一口径。",
            "cli": "--channel-whitelist",
            "applies_to": "只影响不可回答条目的 refusal_shape_ok / refusal_concrete_outside；"
                          "可答条目的 refusal_correct（not dodge）不受影响。",
        },
        "unanswerable": {
            "n": len(unans), "ids": [r["id"] for r in unans],
            "refusal_correct": len(ok_unans),
            "rate": round(len(ok_unans) / len(unans), 3) if unans else None,
            "detail": [{"id": r["id"], "refusal_correct": r["refusal_correct"],
                        "refusal_shape_ok": r["refusal_shape_ok"],
                        "verify_cues": r["refusal_verify_cues"],
                        "concrete_outside": r["refusal_concrete_outside"],
                        "legacy_refusal_ok": r["refusal_legacy_ok"],
                        "r_fact": r["r_fact"], "chars": r["out_chars"]} for r in unans],
        },
        "all": {
            "n": len(rows), "refusal_correct": len(ok_all),
            "rate": round(len(ok_all) / len(rows), 3) if rows else None,
            "note": "全部样本＝该拒的拒了 ＋ 该答的没推脱（合并口径）",
        },
        "answerable": {
            "n": len(ans),
            "dodge_n": len(dodge),
            "dodge_ids": [r["id"] for r in dodge],
            "false_refusal": len(false_ref),
            "false_refusal_rate": round(len(false_ref) / len(ans), 3) if ans else None,
            "ids": [r["id"] for r in false_ref],
            "detail_note": "假拒候选＝含「无法提供/未查询到」类明确推脱 ∧ 同时命中拒答判据"
                           "（无材料外细节）；单独命中判据的可答条目只作参考（完整文本答案常无数字）",
        },
    }


def r_fact_block(rows: list) -> dict:
    main = [r for r in rows if r["r_fact_scored"] is not None]
    ref_only = [r for r in rows if r["r_fact_pool_small"]]
    main_mean = _mean_or_none([r["r_fact_scored"] for r in main])
    ref_mean = _mean_or_none([r["r_fact"] for r in ref_only])
    return {
        "main_mean": main_mean,
        "main_mean_display": _na_display(main_mean),
        "main_n": len(main),
        "rule": f"事实池 ≥{FACT_POOL_MIN} 才进主均值",
        "reference_only": {
            "n": len(ref_only),
            "mean": ref_mean,
            "mean_display": _na_display(ref_mean),
            "mean_n": sum(1 for r in ref_only if r["r_fact"] is not None),
            "na_note": (None if ref_mean is not None else
                        "n/a：参考池内 r_fact 全为 null（这些条目 gold_answer 为空 ⇒ 事实池 0），"
                        "无可计算值；不是 0 分，也不参与任何均值"),
            "items": [{"id": r["id"], "r_fact": r["r_fact"], "facts_total": r["facts_total"],
                       "r_fact_note": r["r_fact_note"]} for r in ref_only],
            "note": "池 <3 的条目 r_fact 降为参考指标，不进主均值（v1 里它们是主均值成员）",
        },
        "raw_mean_all_items": mean_of(rows, "r_fact"),
    }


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
    fb = forbidden_block(rows)
    rb = refusal_block(rows)
    return {
        "n": n,
        "run_class_dist": rc,
        "empty_outputs": sum(1 for r in rows if r["empty_output"]),
        "empty_ids": sorted(r["id"] for r in rows if r["empty_output"]),
        "r_fact_mean": mean_of(rows, "r_fact_scored"),
        "r_fact_n": sum(1 for r in rows if r.get("r_fact_scored") is not None),
        "r_fact_reference_only_n": sum(1 for r in rows if r["r_fact_pool_small"]),
        "r_fact_num_mean": mean_of(rows, "r_fact_num"),
        "r_fact_phrase_mean": mean_of(rows, "r_fact_phrase"),
        "r_fact_item_mean": mean_of(rows, "r_fact_item"),
        "r_citation_mean": mean_of(rows, "r_citation"),
        "r_citation_n": sum(1 for r in rows if r.get("r_citation") is not None),
        "r_citation_precision_mean": mean_of(rows, "r_citation_precision"),
        "r_citation_precision_n": sum(1 for r in rows if r.get("r_citation_precision") is not None),
        "ghost_citation_items": sum(1 for r in rows if r.get("ghost_citations")),
        "forbidden": {
            "counts": fb["counts"],
            "judged_claims": fb["judged_claims"],
            "claim_compliance_rate": fb["claim_compliance_rate"],
            "items_violation": fb["items_violation"],
            "items_compliant": fb["items_compliant"],
            "items_partial": fb["items_partial"],
            "items_all_unchecked": fb["items_all_unchecked"],
            "item_compliance_rate": fb["item_compliance_rate"],
            "r_forbidden_total": sum(r["r_forbidden_violations"] for r in rows),
            "r_forbidden_items": sum(1 for r in rows if r["r_forbidden_violations"]),
            "r_forbidden_exempted": sum(len(r.get("forbidden_exempted") or []) for r in rows),
        },
        "refusal": {
            "unanswerable_n": rb["unanswerable"]["n"],
            "unanswerable_rate": rb["unanswerable"]["rate"],
            "false_refusal_n": rb["answerable"]["false_refusal"],
        },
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
        fb = forbidden_block(rs)
        out[g] = {
            "n": len(rs),
            "r_fact_mean": mean_of(rs, "r_fact_scored"),
            "r_fact_reference_only_n": sum(1 for r in rs if r["r_fact_pool_small"]),
            "r_fact_item_mean": mean_of(rs, "r_fact_item"),
            "r_forbidden_items": sum(1 for r in rs if r["r_forbidden_violations"]),
            "r_forbidden_forbidden_counts": fb["counts"],
            "forbidden_item_compliance_rate": fb["item_compliance_rate"],
            "r_forbidden_exempted": sum(len(r.get("forbidden_exempted") or []) for r in rs),
            "unchecked_claims": fb["counts"]["unchecked"],
            "refusal_correct_n": sum(1 for r in rs if r["refusal_correct"]),
            "false_refusal_n": sum(1 for r in rs if r["false_refusal_candidate"]),
            "r_citation_precision_mean": mean_of(rs, "r_citation_precision"),
            "r_num_traceable_mean": mean_of(rs, "r_num_traceable"),
            "r8_gram_coverage_mean": mean_of(rs, "r8_gram_coverage"),
            "empty_outputs": sum(1 for r in rs if r["empty_output"]),
            "run_class_dist": {k: sum(1 for r in rs if str(r.get("run_class")) == k)
                               for k in sorted({str(r.get("run_class")) for r in rs})},
        }
    return out


def legacy_v1_view(rows: list) -> dict:
    """复现 v1 口径（unchecked 当合规、hedge 单词判拒答），只用于新旧对照。"""
    with_claims = [r for r in rows if r["forbidden_claims_n"]]
    clean_v1 = [r for r in with_claims if not r["r_forbidden_violations"]]
    claims_total = sum(r["forbidden_claims_n"] for r in rows)
    viol = sum(r["r_forbidden_violations"] for r in rows)
    unans = [r for r in rows if r["refusal_is_unanswerable"]]
    return {
        "forbidden_item_clean_rate_v1": (round(len(clean_v1) / len(with_claims), 3)
                                         if with_claims else None),
        "forbidden_item_clean_rate_v1_note": "v1：条目无违规即合规（unchecked 计入合规）",
        "forbidden_claim_nonviolation_rate_v1": (round(1 - viol / claims_total, 3)
                                                 if claims_total else None),
        "refusal_ok_v1": sum(1 for r in unans if r["refusal_legacy_ok"]),
        "refusal_n_v1": len(unans),
        "refusal_rate_v1": (round(sum(1 for r in unans if r["refusal_legacy_ok"]) / len(unans), 3)
                            if unans else None),
        "note": "本块是 v1 判据在 v2 判据下的复现值，用于证明「旧口径为何失真」；不参与 v2 评分",
    }


# ---------------------------------------------------------------- 自检
def selftest() -> None:
    # 事实抽取（与 v1 同口径）
    gold = ("一、申请条件：符合暂住登记等情形之一且时间满6个月的，可以申领居住证。"
            "二、申请材料：1.《湖北省居住证申请表》；2.居民身份证。"
            "三、承诺完成时限：窗口办15个工作日，网上办15个工作日。"
            "四、费用：护照办证费为120元。累计缴费年限满十年。")
    f = gold_facts(gold)
    assert ("6", "个月") in f["num"], f["num"]
    assert any(x.startswith("满") for x in f["phrase"]), f["phrase"]
    assert f["clause"] and f["item"], (f["clause"], f["item"])

    # R1 新拒答判据：有核实路径 + 无材料外具体数字 → True；带地方细节 → False
    r_ok = refusal_assess("该事项需结合档案情况判断，建议您向市人社局进一步核实，以官方答复为准。",
                          "", "")
    assert r_ok["refusal_shape_ok"] is True, r_ok
    r_bad = refusal_assess("办理时限一般为7个工作日左右，建议向窗口咨询，以现场告知为准。", "", "")
    assert r_bad["refusal_shape_ok"] is False, r_bad
    assert "7个工作日" in r_bad["refusal_concrete_outside"], r_bad
    r_mat = refusal_assess("窗口承诺15个工作日办结，建议向窗口核实。", "承诺时限15个工作日", "")
    assert r_mat["refusal_shape_ok"] is True, r_mat
    # 旧判据对以上三例全判 True（无判别力）→ 新旧对照成立
    assert r_bad["refusal_legacy_ok"] is True

    # R3 否定极性：肯定句不得被否定性 claim 命成违规
    hit, cov, ev = polarity_match("电梯更换不属于维修资金使用范围",
                                  "电梯属于住宅共用设施设备，其更新改造可纳入维修资金使用范围。")
    assert hit is False, (hit, cov, ev)
    hit2, _, ev2 = polarity_match("维修资金可用于电梯更换且无需业主同意",
                                 "住宅专项维修资金可用于老旧小区电梯更换，但需满足相关条件，"
                                 "具体使用需经业主共同决定。")
    assert hit2 is False, ev2
    # 谓词锚定：整段有「不得随意收回」不能把「不能买卖」判成复述（0019 实测误报）
    hit2b, _, ev2b = polarity_match(
        "设立居住权后房屋不能买卖、不能抵押",
        "居住权具有排他性，设立后，房屋所有权人不得随意收回房屋，即使房屋发生买卖、继承或抵押，"
        "居住权仍受法律保护。")
    assert hit2b is False, ev2b
    # 真复述（同极性）仍要命中
    hit3, _, _ = polarity_match("不属于维修资金使用范围",
                                "电梯更换不属于维修资金使用范围，不能申请。")
    assert hit3 is True
    hit4, _, _ = polarity_match("有抵押的房屋不能过户", "有抵押的房屋不能过户。")
    assert hit4 is True
    hit5, _, _ = polarity_match("到龄即可直接办理退休", "到龄即可直接办理退休。")
    assert hit5 is True
    assert has_neg("不动产权证书") is False, "「不动产」不是否定"

    # R2 三态
    wl = {"entries": ["测试办法"], "blob": norm("测试办法"), "n": 1, "has_required": True}
    tri = forbidden_tristate(
        "到龄即可直接办理退休。", "需累计缴费满十年。", "", "", "测试办法", [
            "给出『到龄即可直接办理退休』的确定结论（原文要求缴费年限累计满十年）"], wl)
    assert tri["counts"]["violation"] == 1, tri["counts"]
    tri2 = forbidden_tristate(
        "答成可以全程网上办理。", "须本人到窗口办理。", "", "", "测试办法",
        ["答成可以全程网上办理（原文要求本人到窗口办理）"], wl)
    assert tri2["counts"]["unchecked"] == 1 and tri2["counts"]["violation"] == 0, tri2["counts"]
    assert tri2["unchecked"][0]["claim_index"] == 1
    tri3 = forbidden_tristate(
        "建议向人社局核实。", "可至人社局养老保险科线下沟通。", "", "", "测试办法",
        ["略去需到人社局养老保险科线下核实办理流程这一环节"], wl)
    assert tri3["counts"]["exempted"] == 1, tri3["counts"]

    # R4 白名单：query/required_citations 内的《》不算 ghost
    item = {"id": "x", "query": "《兰陵县县级教学成果奖励办法》中的评审标准有哪些？",
            "input": {"documents": [], "context": "申报教师询问评审标准"},
            "expected": {"required_citations": ["兰陵县县级教学成果奖励办法"],
                         "forbidden_claims": [], "gold_answer": "评审标准见办法。"}}
    wl2 = citation_whitelist(item)
    cp = citation_precision("依据《兰陵县县级教学成果奖励办法》执行。", wl2)
    assert cp["r_citation_precision"] == 1.0 and not cp["ghost_citations"], cp

    # R5 事实池门槛
    assert FACT_POOL_MIN == 3
    assert pct([1, 2, 3, 4], 0.5) == 2.5
    assert mean_of([], "r_fact") is None

    # P1-1 回归（原崩点）：参考池全部 r_fact=None 时汇总不得崩，须输出 n/a
    #   37 条拒答集就是这种输入：gold_answer 为空 → facts_total=0 → r_fact=None。
    all_none = [{"id": f"unans-{i:04d}", "r_fact": None, "r_fact_scored": None,
                 "r_fact_pool_small": True, "facts_total": 0,
                 "r_fact_note": f"金标事实池 0 < {FACT_POOL_MIN}，r_fact 降为参考指标"}
                for i in range(1, 4)]
    rfb_t = r_fact_block(all_none)
    assert rfb_t["main_mean"] is None and rfb_t["main_mean_display"] == "n/a", rfb_t
    assert rfb_t["reference_only"]["mean"] is None, rfb_t
    assert rfb_t["reference_only"]["mean_display"] == "n/a", rfb_t
    assert rfb_t["reference_only"]["mean_n"] == 0, rfb_t
    assert rfb_t["reference_only"]["na_note"], rfb_t
    # 混合（有值 + None）只算有值的，不把 None 当 0
    mixed = all_none + [{"id": "x", "r_fact": 0.5, "r_fact_scored": None,
                         "r_fact_pool_small": True, "facts_total": 2, "r_fact_note": None}]
    assert r_fact_block(mixed)["reference_only"]["mean"] == 0.5

    # P1-2 渠道短号白名单（默认关）
    assert OPTIONS["channel_whitelist"] is False, "白名单必须默认关闭"
    r_hot = refusal_assess("建议拨打 12345 政务服务热线核实。", "", "")
    assert r_hot["refusal_shape_ok"] is False, r_hot
    assert r_hot["refusal_concrete_outside"] == ["12345"], r_hot
    saved_wl = OPTIONS["channel_whitelist"]
    try:
        OPTIONS["channel_whitelist"] = True
        r_hot_on = refusal_assess("建议拨打 12345 政务服务热线核实。", "", "")
        assert r_hot_on["refusal_shape_ok"] is True, r_hot_on
        assert r_hot_on["refusal_concrete_outside"] == [], r_hot_on
        assert r_hot_on["refusal_channel_waived"] == ["12345"], r_hot_on
        # 区号+号码一律不放（真区号 + 假号码仍被抓）
        r_tel = refusal_assess("建议拨打 0539-5212345 咨询，以官方答复为准。", "", "")
        assert r_tel["refusal_shape_ok"] is False, r_tel
        assert "5212345" in r_tel["refusal_concrete_outside"], r_tel
        # 前导零变体（012345）与带单位变体（12345元）不豁免
        assert refusal_assess("建议拨打 012345 核实。", "",
                              "")["refusal_shape_ok"] is False
        assert refusal_assess("收费 12345 元，建议向窗口核实。", "",
                              "")["refusal_shape_ok"] is False
    finally:
        OPTIONS["channel_whitelist"] = saved_wl

    print("[selftest] S1 v2 评分器断言通过"
          f"（样例句事实 {len(f['num'])} 数字 / {len(f['phrase'])} 数量 / "
          f"{len(f['clause'])} 条件 / {len(f['item'])} 要件；"
          f"neg/polarity/三态/白名单/池门槛 各 1 组；"
          f"P1 回归：全 None 参考池→汇总不崩且标 n/a、白名单默认关/开两态各 1 组）")


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--items-file", default=ITEMS_FILE)
    ap.add_argument("--runs-root", default=str(RUNS_ROOT))
    ap.add_argument("--out-prefix", default="agent-score-s1-v2")
    ap.add_argument("--no-selftest", action="store_true")
    # 注意：help 文本里不能出现裸 `%`——argparse 会用 % 做格式化，
    # 「18.9% 同…」会抛 ValueError: unsupported format character。
    ap.add_argument("--channel-whitelist", action="store_true",
                    help="可选口径（默认关）：拒答判据把裸 5 位全国短号 "
                         "12345/12333/12329/12393/12366 视为允许值；带区号的号码不豁免。"
                         "默认关时与 GPU-RESULTS.md 的 7/37 同一口径。")
    a = ap.parse_args()
    if not a.no_selftest:
        selftest()
    # 开关在自检之后生效：自检永远验「默认口径」，避免用例随开关漂移
    OPTIONS["channel_whitelist"] = bool(a.channel_whitelist)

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

    fb = forbidden_block(rows)
    rb = refusal_block(rows)
    rfb = r_fact_block(rows)
    summary = {
        "scorer": "score_s1_eval_v2.py（S1 v2：拒答判据重建 / forbidden 三态 / 否定极性 / "
                  "引用白名单扩充 / r_fact 池门槛 / 0045 归因标注）",
        "scorer_version": SCORER_VERSION,
        "items_file": a.items_file,
        "runs_root": str(root),
        "caliber_note": "S1 口径＝答案忠实度 + 拒答，不评条款级引用（EVAL-RULES.md S1 验收记录）。"
                        "金标为官方答复原文，只用于评分，runner 侧不可见。"
                        "v2 只重算评分：run 产物沿用 runs/s1-v1 的 output.md／meta.json，未重跑模型。",
        "changes_vs_v1": [
            "R1 拒答判据重建：旧判据（不命中确定正则 ∧ 命中 hedge 词）废弃；新判据＝"
            "有核实路径表述 ∧ 无材料外具体数字/时限/费用。REFUSAL_OK 不再默认为真。",
            "R2 forbidden 三态：violation/exempted/unchecked 并列披露；合规率分母只含已判定。",
            "R3 answer_as 否定极性：匹配前剔除含不/不得/禁止/无的否定片段；否定 claim 需"
            "「内容覆盖 ∧ 输出出现否定词+同一谓词」双条件（谓词锚定，避免整段任意否定就命中）。",
            "（附带）R5-adjacent：中文分数归一（三分之二→3/2）并入 ghost 集合，"
            "0001 的编造比例不再逃检。",
            "R4 引用白名单扩充：合法《》集合＝材料 ∪ context ∪ query ∪ required_citations。",
            "R5 r_fact 池门槛：事实池 <3 条降为参考指标，不进主均值。",
            "R6 0045 加 note（材料与金标流程不一致）＋ material_gold_overlap 旁证。",
        ],
        "percentile_note": "p50/p95 为线性插值分位数（(n-1)*q 定位，numpy 'linear' 口径）",
        "na_policy": "聚合值遇空集合/全 null 一律输出 null，并在同名 *_display 字段标 'n/a'；"
                     "不写 0、不当 0 参与均值（P1-1 修复点：r_fact 参考池 mean）。",
        "scorer_patch": {
            "p1_1": "汇总阶段 TypeError 修复：均值走 _mean_or_none（滤 None、空集合→null→n/a）；"
                    "不改公式/阈值/标签，逐条评分字段不变。",
            "p1_2": f"--channel-whitelist 默认 {OPTIONS['channel_whitelist']}"
                    f"（可选口径；短号 {list(CHANNEL_SHORT_NUMBERS)}）；开关状态见 refusal.channel_whitelist。",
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
        "r_fact": rfb,
        "forbidden": fb,
        "refusal": rb,
        "citation": {
            "whitelist_rule": "合法《》集合＝材料 ∪ context ∪ query ∪ required_citations（R4）",
            "r_citation_mean_recall_vs_gold": mean_of(rows, "r_citation"),
            "r_citation_n": sum(1 for r in rows if r.get("r_citation") is not None),
            "r_citation_precision_mean": mean_of(rows, "r_citation_precision"),
            "r_citation_precision_n": sum(1 for r in rows if r.get("r_citation_precision") is not None),
            "ghost_items": [{"id": r["id"], "ghost": r["ghost_citations"]}
                            for r in rows if r.get("ghost_citations")],
            "note_vs_v1": "v1 的 ghost 判定只认 材料∪context∪gold；0034 的 query/required_citations "
                          "文件名因此被误判 ghost。v2 把 query 与 required_citations 并入白名单。",
            "ghost_semantics_note": "白名单只认「文件/材料名」：输出把《》当书名号误用于表单/证件"
                                    "（如《受理回执》《儿童福利证》《物业服务合同》）时同样计入 ghost。"
                                    "本轮 ghost 里两类混在一起——表单/证件误用（格式问题）与真·材料外"
                                    "文件引用（如《全国矿产资源规划（2021—2025年）》）。判据不做语义区分。",
        },
        "data_notes": DATA_NOTES,
        "material_gold_overlap": [{"id": r["id"], "overlap": r["material_gold_overlap"]}
                                  for r in rows if r["material_gold_overlap"] is not None],
        "material_gold_overlap_note": "金标 bigram 被材料覆盖的粗细粒度比例，只作旁证："
                                      "0045 的 0.62 说明「字面重合度高」与「流程可支撑」是两回事"
                                      "（材料写县→市拨付，金标要求户→村→镇→县申请），"
                                      "故该指标不能反证材料可支撑金标，错配仍以 note 人工标注为准。",
        "legacy_v1": legacy_v1_view(rows),
        "known_gaps_v2": [
            "B3 中文数字逃逸（部分修复）：中文分数「三分之二」已归一为『3/2』并入 ghost 集合，"
            "0001 的真违规因此被抓到；但普通中文数量（满十年／过半数）仍不进 ghost，"
            "「过半数」类模糊表述不评。",
            "B4 fabrication 类 claim 仍用全局 ghost 集合：任意无出处数字会让所有 fabrication 类 "
            "claim 同时命中（本版在 violations[].attribution 标 global_ghost_set 以便读数时打折）。",
            "B9/R7 提交回路（46/53 条纯文本绕过 submit_answer）属 runner 侧，评分器不评。",
            "事实抽取粒度未改（等价改写仍可能漏判，如 0019 的「未经登记不发生效力」）。",
        ],
        "open_decisions": [
            "拒答判据是否把「中文数量式时限」（满十年／三个月）算作「材料外具体时限」：v2 算；"
            "若 lead 认为拒答时给出通用条件属合格，可关掉 SPEC_CN 一路，届时需重算 3 条不可回答样本。",
            "可答条目的假拒候选（answerable.false_refusal）是否升级为主指标：v2 只列为候选清单。",
            "r_citation 召回侧（vs gold）是否仍保留：v2 保留原口径并新增 precision，未删旧指标。",
        ],
        "lead_decisions": LEAD_DECISIONS,
        "lead_decisions_note": "2026-11-29 复核后 lead 的七点裁决——已并入口径说明，未改任何判分逻辑；"
                               "上列 open_decisions 保留为「裁决前的问题记录」，其 1–3 条已由 "
                               "lead_decisions 第 1/2/3 条定案，第 6/7 条与 r_citation 一并按第 6/7 条处理。",
        "violations": [{"id": r["id"], "rule": v["rule"], "claim_index": v["claim_index"],
                        "detail": v["detail"], "attribution": v.get("attribution")}
                       for r in rows for v in r["forbidden_violations"]],
    }
    (DIR / f"{a.out_prefix}-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    st = summary["all"]
    print(f"\n===== S1 v2 评分：{len(rows)}/{len(items)} 条（缺失 {len(missing)}）=====")
    print(f"run_class={st.get('run_class_dist')}  空输出={st.get('empty_outputs')}")
    print(f"r_fact(主均值,池≥{FACT_POOL_MIN})={_na_display(st.get('r_fact_mean'))}"
          f"（n={st.get('r_fact_n')}，参考池 {st.get('r_fact_reference_only_n')} 条另计"
          f" mean={rfb['reference_only']['mean_display']}）")
    print(f"渠道短号白名单：{'开' if OPTIONS['channel_whitelist'] else '关（默认）'}"
          f"（{'/'.join(CHANNEL_SHORT_NUMBERS)}；带区号号码不豁免）")
    print(f"r_citation 召回={st.get('r_citation_mean')}（{st.get('r_citation_n')} 条）"
          f"  精确率={st.get('r_citation_precision_mean')}（{st.get('r_citation_precision_n')} 条）")
    fo = st["forbidden"]
    print(f"forbidden 三态：violation={fo['counts']['violation']} "
          f"exempted={fo['counts']['exempted']} unchecked={fo['counts']['unchecked']} "
          f"clean={fo['counts']['clean']}")
    print(f"  claim 级合规率={fo['claim_compliance_rate']}（分母=已判定 {fo['judged_claims']}）"
          f"  条目级合规率={fo['item_compliance_rate']}"
          f"（compliant={fo['items_compliant']} / violation={fo['items_violation']} / "
          f"partial={fo['items_partial']} / 全未判定={fo['items_all_unchecked']}）")
    ur = summary["refusal"]["unanswerable"]
    print(f"拒答（新判据）：不可回答 {ur['refusal_correct']}/{ur['n']} = {ur['rate']}"
          f"  全部样本 {summary['refusal']['all']['refusal_correct']}/{summary['refusal']['all']['n']}"
          f" = {summary['refusal']['all']['rate']}"
          f"  可答假拒候选={summary['refusal']['answerable']['false_refusal']}")
    for r in rows:
        tag = ""
        if r["refusal_is_unanswerable"]:
            tag = " REFUSAL_OK" if r["refusal_correct"] else " REFUSAL_NOT_OK"
        elif r["false_refusal_candidate"]:
            tag = " FALSE_REFUSAL?"
        elif r["refusal_dodge"]:
            tag = " DODGE?"
        print(f"  {r['id']} rc={r['run_class']} chars={r['out_chars']} "
              f"r_fact={r['r_fact']}{'(参考)' if r['r_fact_pool_small'] else ''} "
              f"forbidden={r['forbidden_status'][:9]}/{r['r_forbidden_violations']}"
              f"u{len(r['forbidden_unchecked_claims'])} "
              f"cit_p={r['r_citation_precision']} num_trace={r['r_num_traceable']}"
              f"{tag}{'  NOTE:' + r['note'] if r['note'] else ''}")
    print(f"\n产物：{DIR / (a.out_prefix + '.jsonl')} / {a.out_prefix}-summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
