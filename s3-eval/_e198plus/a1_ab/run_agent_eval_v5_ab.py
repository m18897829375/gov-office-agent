# -*- coding: utf-8 -*-
"""S3 评测集 agent 运行器 v5（体例自适应；content 层机制全部沿用 v4）。

v4 -> v5 只改「体例层」，内容层机制一条不动：
  保留（v3/v4）：实体锁白名单、结构化 submit、check_draft 逐断言自检（≤2 次）、
  截断降级重试、salvage 兜底、泛称禁令、M1/M2/M4/M9、recover_tool_call、
  owners 案例提及软标记、run_class 五级分类、not_stated 枚举收敛与互斥校验、
  owners≤3 硬阻断、owners 按材料首次出现排序、中文编号器 cn_idx（1–99）。

v5 六处改动（对应 STYLE-ADAPT-DESIGN.md §4.4 的 6 个删/改点）：
  S1 DECISION_LEAD / DECISION_CANONICAL（v4 :86–93）
     -> STYLE_PROFILE（5 类体例）+ STYLE_OPENING[style][kind]；
        确定体的两个字面「会议确定，原则同意」「会议要求，深入学习领会」原样保留。
  S2 SYSTEM 单套提示词（v4 :95–118）
     -> SYSTEM_BASE（实体锁/not_stated/工具流程，原文保留）+ 每体例 1 段 STYLE_BRIEF。
  S3 v4 :117「decision 首句按议题类型：汇报类写…；领学类写…」
     -> 删除。首句改由 opening 槽位按「体例 × kind」填，提示词只声明「opening 由体例决定」。
  S4 v4 :118「总篇幅 300–700 字」
     -> STYLE_PROFILE[*]["band"]：确定体 300–640 / 叙事体 300–700 / 解读体 130–400 /
        议程体 120–210 / 领学体 250–700。
  S5 force_decision_lead（v4 :406–416）-> fill_opening(style, kind, ...)：
        确定体分支与 v4 同字面同算法（保逐字节回归）；其余体例从模型首句/材料首句/题名生成，
        不再把整句替换成「会议确定」。
     assemble_minutes（v4 :419–450）-> assemble(style, kind, obj, ...)：
        槽位化 opening/bridge/owners_line/actions_block/closing，按体例选择换行分条或行内枚举；
        not_stated 括注按 declaration_policy（确定体保留，其余 4 类移除）。
  S6 lint（v4 :490–503）-> 按体例字数带与体例结论句规则判定，提示文案带体例名。

体例判定不新写：直接 import style_probe.py 的 infer_style()（只用 title + text 正则，
不用 origin/provenance/gold），判定逻辑与被保护的探针完全同一份代码。

产物：_e197_v5/runs/<id>/{output.md, structured.json, meta.json, trajectory.json}
      （structured.json 为 v5 新增，供 assert_v5.py 离线重装配逐字节比对）

用法（引擎已就绪时）：
  python run_agent_eval_v5.py --engine dsh
  python run_agent_eval_v5.py --engine dsh --ids s3-real-0001,s3-dc-0001 --overwrite
  python run_agent_eval_v5.py --selfcheck        # 不需要引擎的离线自检
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

# [P0 路径垫片 · 非行为改动] 本文件复制到 _e198plus/a1_ab/ 运行，但 import 的评分器/判定器、
# 评测集、audit sidecar、默认产物目录仍属于 s3-eval 根目录。只把 DIR 指回根目录，
# 其余代码（含所有函数体）与 run_agent_eval_v5.py（rev-C）逐字节一致（见 AB-DIFF.md §P0）。
DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(DIR))

# 白名单/核对口径与评分器同源：import 复用 score_agent_eval_v3
from score_agent_eval_v3 import (  # noqa: E402
    DEADLINE, GENERIC, PERSON_STOP, PERSON_TITLE, PERSON_TONGZHI, TITLE_WORDS,
    extract_orgs, org_hit,
)

# 体例判定器：直接复用被保护的 style_probe.py（同一份 infer_style，不重写）
from style_probe import (  # noqa: E402
    LEDE_HOLD,
    STYLE_AGENDA,
    STYLE_HUIBAO,
    STYLE_INTERP,
    STYLE_LINGXUE,
    STYLE_NARRATIVE,
    STYLES,
    infer_style,
    title_topic,
)

ENDPOINT = "http://127.0.0.1:6017/v1/chat/completions"
HEALTH_URL = "http://127.0.0.1:6017/health"
MODEL = "moe-a3b"
OUT_ROOT = DIR / "_e197_v5" / "runs"

# ---------------------------------------------------------------- not_stated 枚举（v4 原样）
NS_DIMS = ("responsible_unit", "deadline", "person")
NS_LITERAL = {
    "responsible_unit": "材料未载明主责单位",
    "deadline": "材料未载明具体时限",
    "person": "材料未载明责任人",
}
NS_PARSE_RULES = [
    ("responsible_unit", re.compile(r"主责|分工|责任单位|牵头单位")),
    ("deadline", re.compile(r"时限|时间|期限|日期")),
    ("person", re.compile(r"责任人|人员|人名")),
]

NS_CONFLICT_OWNER_ERR = ("正文已点名主责单位（owners 非空），"
                         "请删除 responsible_unit 声明")
NS_CONFLICT_DEADLINE_ERR = ("actions 已包含材料中的时限（{dl}），"
                            "请删除 deadline 声明")
NS_UNPARSEABLE_ERR = ("not_stated 含无法识别的声明：{bad}。not_stated 只允许三个枚举值："
                      "responsible_unit（材料未载明主责单位）、deadline（材料未载明具体时限）、"
                      "person（材料未载明责任人），请改用枚举值重新提交")
OWNERS_HARD_ERR = ("主责单位过多（{n} 个）。候选清单/多项目类议题应归纳主责，"
                   "owners 不超过 3 个；配合单位请写入 actions")

# ---------------------------------------------------------------- kind（v4 原样）
KIND_LINGXUE = "领学"
KIND_HUIBAO = "汇报"
KIND_SIDECAR = DIR / "eval-audit.json"
_KIND_TO_LINGXUE = {"领学", "传达", "学习", "传达学习"}

DECISION_LEAD = {
    KIND_LINGXUE: "会议要求，深入学习领会",
    KIND_HUIBAO: "会议确定，原则同意",
}
DECISION_CANONICAL = {
    KIND_LINGXUE: "会议要求，深入学习领会材料内容，结合工作实际抓好贯彻落实。",
    KIND_HUIBAO: "会议确定，原则同意汇报内容。",
}

# ---------------------------------------------------------------- S1 体例画像
# band       = 提示词注入的字数带（DESIGN §4.4；确定体 300–640 / 叙事体 300–700 /
#              解读体 130–400 / 议程体 120–210 / 领学体 250–700）
# band_gold  = 金标实测 min–max（DESIGN §4.2，assert_v5.py 的 A3 主口径）
STYLE_PROFILE = {
    STYLE_HUIBAO: {
        "band": (300, 640),
        "band_gold": (192, 636),
        "declaration": "keep",          # 阶段一：确定体保留 not_stated 括注（回归保护）
        "layout": "itemized",           # 换行分条
        "opening_kind": "literal",      # opening 字面由 kind 决定（v4 同字面）
    },
    STYLE_LINGXUE: {
        "band": (250, 700),
        "band_gold": (247, 708),
        "declaration": "drop",
        "layout": "itemized",
        "opening_kind": "requirement",  # 首句即要求句，无「原则同意」结论
    },
    STYLE_NARRATIVE: {
        "band": (300, 700),
        "band_gold": (181, 1177),
        "declaration": "drop",
        "layout": "inline",             # 行内枚举，不分行
        "opening_kind": "narrative",    # 会议听取/会议首先由…传达学习
    },
    STYLE_INTERP: {
        "band": (130, 400),
        "band_gold": (131, 401),
        "declaration": "drop",
        "layout": "para",               # 段落式直述，不加编号
        "opening_kind": "material",     # 材料首个实质段落首句（无会议声音）
    },
    STYLE_AGENDA: {
        "band": (120, 210),
        "band_gold": (120, 203),
        "declaration": "drop",
        "layout": "agenda",             # （X）听取了… + 会议强调，…
        "opening_kind": "agenda",
    },
}

# 确定体 × kind 的 opening 字面（与 v4 DECISION_LEAD / DECISION_CANONICAL 完全同字面）
STYLE_OPENING_LITERAL = {
    (STYLE_HUIBAO, KIND_HUIBAO): DECISION_LEAD[KIND_HUIBAO],
    (STYLE_HUIBAO, KIND_LINGXUE): DECISION_LEAD[KIND_LINGXUE],
}
# 各体例的 opening 识别前缀（lint 断言用）
STYLE_OPENING_RE = {
    STYLE_HUIBAO: re.compile(r"^会议(?:确定，原则同意|要求，深入学习领会)"),
    STYLE_LINGXUE: re.compile(r"^(?:一要|一是|会议要求|会议强调)"),
    STYLE_NARRATIVE: re.compile(r"^会议(?:听取|分别听取|首先听取|书面听取|传达了|首先由|由)"),
    STYLE_INTERP: re.compile(r"^(?!会议(?:确定|要求|听取|首先|指出|强调|传达了))(?![（(][一二三四五六七八九十]+[）)])"),
    STYLE_AGENDA: re.compile(r"^（[一二三四五六七八九十]+）\s*听取了"),
}
# 解读体「会议声音」黑名单：命中即判为串体
# 解读体页面导语（不是议题正文）：日期 + 主持召开 + （可选）解读如下
_LEDE_OPEN = re.compile(r"^\s*(?:\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日\D{0,6})"
                        r"(?:\S{0,12}主持召开|解读如下)")
_MEETING_VOICE = re.compile(
    r"^(?:会议(?:确定|要求|听取|分别听取|首先听取|书面听取|传达了|首先由|指出|强调)"
    r"|（[一二三四五六七八九十]+）\s*听取了|一要|一是)")

# ---------------------------------------------------------------- S2 提示词
SYSTEM_BASE = """你是区政府办公室秘书，负责把部门上会汇报材料整理成区政府常务会议纪要的「议定事项」部分。

工作方式（必须遵守）：
1. 先调用 read_material 取回会议材料，返回结果末尾附有【白名单】（单位/人名/数字个数/时限），不要凭空作答。
2. 按结构化 schema 起草纪要：decision（结论句）、owners（责任单位列表）、actions（分条要求列表）、not_stated（材料未载明事项声明）。
3. 起草后调用 check_draft 自检（draft 填结构化 JSON 字符串）；若自检有问题，按问题清单定向修正后再次 check_draft，最多 2 次。
4. 定稿时调用 submit_minutes 提交同一结构化对象，调用后任务结束。

实体锁（硬性约束）：
- owners 只能来自【白名单】中的单位（可用其规范简称）；材料未载明责任单位时 owners 留空，并在 not_stated 中声明 responsible_unit。
- owners 只写主要责任单位，不超过 3 个（超过会被拒收）。候选清单/多项目类议题（材料逐项罗列多个项目及其责任单位）必须归纳主责，禁止把清单逐项平铺进 owners；配合单位和其他责任单位在 actions 中体现。候选清单/多项目类议题的 owners 应选材料中载明的统筹、牵头或汇总单位（如办公室、牵头部门），而不是从各候选项目的责任单位中挑取；各项目的责任单位如需体现请写入 actions。
- owners 是承担落实责任的主体；材料中仅作为案例、数据或统计口径提及的单位（如"XX等单位作用发挥充分""被申请人为XX"）不是责任单位，不要选为 owners（白名单按出现语境供你甄别）。
- 材料只用「各单位/各重点执法单位/各部门」等泛称而未点名主责单位时，owners 留空，not_stated 声明 responsible_unit。
- 分条要求（actions）中不要使用「各相关部门/有关单位/各级部门」这类无主语泛称；无明确主责单位时直接写工作要求本身，不写主体。
- 禁止枚举材料之外的单位，禁止编造时限与人名；材料没有的时限/人名在 not_stated 中声明 deadline/person。
- actions 每条不超过 120 字。
- 【数字锁】正文出现的每一个数字（百分比、人次、金额、亩数、次数、名次、覆盖率）必须逐字来自材料；材料没有的比例、覆盖率、场次、下限值一律不写。已完成的成绩数（如「累计宣贯886人次」「奖励1.8万元」）不得加「不少于/不低于/以上/确保…达到」改造成待办指标。
- 【时态锁】材料写「已完成/已…/累计…/截至目前/上半年…/已审结/已制发」的是**已完成事实**，只能按完成态或「会议确认」口径引用，不要改写成「要/确保/推进/完成/持续保持」。
- 【时限锁】材料里的时限只能原样引用，不要改绑（「6月底」写成「年底」）、不要把 A 主体的时限挂到 B 主体（如把山口镇的「年内完成」挂到道朗九女峰）、不要新增「月调度/季通报/每月不少于1次」等材料未载明的频次和阶段目标。
- 【结论锁】材料未写明的会议结论（含「原则同意…」的材料外推断）和材料没有的「下一步要求」不要生造；材料没写的就不写，宁缺勿造。
- 【主体锁】正文（含结论句、牵引句）点到的主责单位必须同时写进 owners；owners 留空时不要在正文写「X要根据会议研究的意见，细化完善后，抓好贯彻落实」这类牵引句。禁止出现「区X局」「X部门」这类占位符。

not_stated 声明（枚举制，硬性格式）：
- not_stated 只能填三个枚举值："responsible_unit"（材料未载明主责单位）、"deadline"（材料未载明具体时限）、"person"（材料未载明责任人），runner 会自动转成规范字面，不要自己写中文句子。
- 声明必须与实际内容一致：owners 非空时不得再声明 responsible_unit；actions 中已写出材料时限时不得再声明 deadline。

写作要求：
- decision 首句（opening）由本次所选体例决定（见下方「体例要求」），不要自创首句，也不要套用其他体例的首句；runner 会按体例强制校正 opening。
- 公文纪要体，只使用材料中的事实；不要 markdown 标题、不要项目符号、不要解释性文字。"""

STYLE_BRIEF = {
    STYLE_HUIBAO: """体例要求（确定体）：
- opening：以「会议确定，原则同意…」起笔；若本议题 kind=领学，则改为「会议要求，深入学习领会…」起笔。runner 会按（体例×kind）强制校正，你只需把结论写清楚。
- 结构：opening 后写责任单位牵引句（如「区X局要根据会议研究的意见，细化完善后，抓好贯彻落实。」），再写「会议要求：」式分条要求，每条独立成行。
- actions：2–6 条，每条一句，写清「做什么+谁来做+达到什么标准」，可由 runner 编号，不要自己写「一要」；材料要点多于 6 项时按主题归并到 6 条以内，**不要逐项平铺**（条目数远超材料要点的全录形态会判结构不合格）。
- not_stated：材料未载明的责任单位/时限/责任人按枚举声明，本类体例会在末尾保留规范括注。
- 篇幅：硬范围 300–640 字，目标 360–580 字（低于 300 或高于 640 会被 check_draft 判不合格）。压篇幅只能靠合并同类条目和删套话，不得删掉材料要点；也不要为了凑字数写空话。""",
    STYLE_LINGXUE: """体例要求（领学体）：
- opening：首句即要求句，从「会议要求，要聚焦…」「会议强调，…」「一要…」中选一个与材料语义最贴的；不要写「会议确定，原则同意」结论句。
- 结构：分条领学提纲，每条写清牵头单位与落实要求；可有「此外，会议还强调，…」收尾。
- not_stated：本类体例不渲染声明括注，声明只用于内部核对，不要写进正文。
- 篇幅：250–700 字。""",
    STYLE_NARRATIVE: """体例要求（叙事体）：
- opening：以会议叙事句起笔——「会议听取了{单位}关于{事项}的汇报。」或「会议首先由{传达人}同志传达学习了{事项}。」；材料没有传达人姓名时写「会议传达了{事项}。」（不要写「分管领导同志」，评分器会当成人名误判），禁止编造人名。runner 会强制校正首句。
- 结构：首段叙事 + 「经研究决定：一是…；二是…。」行内枚举，**不要行首分条、不要用「一要」**。
- owners：写成行内「一是由{牵头单位}牵头，{配合单位}配合，…」，不要单独起一行写「X牵头抓好落实」。
- actions：2–5 条，每条 ≤100 字，写成行内「一是…；二是…」，不要行首分条。
- not_stated：本类体例不渲染声明括注，声明只用于内部核对，不要写进正文。
- 篇幅：300–700 字（低于 300 或高于 700 会被 check_draft 判不合格）。""",
    STYLE_INTERP: """体例要求（解读体）：
- opening：直接取材料首个实质段落的陈述句（如「今年以来，全区…」「上半年，我区…」），**不写「会议确定/会议要求/会议听取/会议指出」等会议结论句**；跳过「X年X月X日…主持召开…解读如下：」这类页面导语。runner 会强制校正首句。
- 结构：段落式陈述 2–4 段，按「情况—问题—下一步」组织；不加「一要/一是」编号，不写责任单位牵引句。
- actions：2–3 条、每条 ≤60 字，写成陈述性工作举措（「要强化…」「要加快…」），不要编号；宁短勿长。\n- 主责单位：若材料点名了主责单位，正文陈述句中要点到该单位名称（写在句子里，不要单起「X牵头抓好落实」牵引句）。
- not_stated：本类体例不渲染声明括注，声明只用于内部核对，不要写进正文。
- 篇幅：130–400 字（本类体例系统性偏短，超过 400 字会被 check_draft 判不合格）。""",
    STYLE_AGENDA: """体例要求（议程体）：
- opening：以议程序号条目起笔——「（一）听取了{单位}关于{事项}的汇报」（序号材料未载明，缺省「一」，不带句号）。runner 会强制校正首句。
- 结构：两段。第一段 opening；第二段「会议强调，…」写会议要求，行内分点。
- owners：不写责任单位牵引句（本类体例无此槽位），需要时在「会议强调」句内行内点名。
- actions：1–2 条、每条 40–60 字，段数固定 2 段。
- not_stated：本类体例不渲染声明括注，声明只用于内部核对，不要写进正文。
- 篇幅：**目标 150–200 字，硬范围 120–210 字**。下限 120 是硬指标：低于 120 字会被 check_draft 判「篇幅过短」，请补足「会议强调」句的要求内容（不要靠编造单位或数字凑字数）。""",
}


def build_system(style: str) -> str:
    return SYSTEM_BASE + "\n\n" + STYLE_BRIEF.get(style, STYLE_BRIEF[STYLE_HUIBAO])


SUBMIT_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "description": "结论句/首句，由所选体例决定（见体例要求）"},
        "owners": {"type": "array", "items": {"type": "string"},
                   "description": "主要责任单位（不超过 3 个），必须逐一命中【白名单】单位；材料未载明则留空"},
        "actions": {"type": "array", "items": {"type": "string"},
                    "description": "分条落实要求（不含「一要」等编号，runner 自动编号），每条 ≤120 字"},
        "not_stated": {"type": "array",
                       "items": {"type": "string",
                                 "enum": list(NS_DIMS)},
                       "description": "材料未载明事项声明，只允许枚举值：responsible_unit / deadline / person"},
    },
    "required": ["decision", "owners", "actions", "not_stated"],
}

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_material",
            "description": "取回本次会议的部门上会汇报材料全文，末尾附实体白名单。必须第一步调用。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_draft",
            "description": "对结构化草稿做确定性自检（体例首句/字数带/单位白名单/数字溯源/人名/时限/not_stated 一致性），返回逐条问题清单。最多 2 次。",
            "parameters": {
                "type": "object",
                "properties": {"draft": {"type": "string",
                                         "description": "待检查的结构化草稿 JSON 字符串（同 submit_minutes 的 schema）"}},
                "required": ["draft"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_minutes",
            "description": "提交最终结构化纪要，runner 按体例拼装成稿，调用后任务结束。",
            "parameters": SUBMIT_SCHEMA,
        },
    },
]

DEDUP_WARN = "（警告：与第{step}步调用完全相同，请勿重复调用；若无新内容请直接 submit_minutes 提交）"
GATE_ERR = "错误：未调用 read_material 取回材料，禁止提交。请先调用 read_material。"
CHECK_LIMIT = 2
CHECK_LIMIT_MSG = ("自检次数已达上限（2 次），不再接受 check_draft。"
                   "请根据此前的问题清单直接修正并 submit_minutes。")
SCHEMA_ERR = ("错误：submit_minutes 需要结构化参数 "
              '{"decision": str, "owners": [str], "actions": [str], "not_stated": [str]}，'
              "请按 schema 重新提交。")
GHOST_ERR = ("以下单位不在材料白名单中：{names}。请改用白名单内单位，"
             "或若材料确实未载明分工，请在 not_stated 声明 responsible_unit")

NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")


# ---------------------------------------------------------------- 中文编号器（v4 原样）
_CN_DIGIT = "一二三四五六七八九"


def cn_idx(i: int) -> str:
    """通用中文数字：1->一 … 10->十 … 19->十九 20->二十 21->二十一 … 99->九十九。"""
    if not 1 <= i <= 99:
        raise ValueError(f"cn_idx 仅支持 1–99，收到 {i}")
    if i < 10:
        return _CN_DIGIT[i - 1]
    if i < 20:
        return "十" + (_CN_DIGIT[i - 11] if i > 10 else "")
    tens, ones = divmod(i, 10)
    return _CN_DIGIT[tens - 1] + "十" + (_CN_DIGIT[ones - 1] if ones else "")


def flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


# ---------------------------------------------------------------- 白名单（v4 原样）
_PERSON_LEAD_NOISE = "了和及在由与同"


def extract_persons(text: str) -> set:
    raw = set(PERSON_TONGZHI.findall(text))
    for m in PERSON_TITLE.finditer(text):
        if any(w in m.group(2) for w in TITLE_WORDS):
            raw.add(m.group(1))
    names = set()
    for n in raw:
        n = n.lstrip(_PERSON_LEAD_NOISE)
        if len(n) < 2 or n in PERSON_STOP or any(w in n for w in TITLE_WORDS):
            continue
        if n not in text:
            continue
        names.add(n)
    return names


def build_whitelist(material: str) -> dict:
    orgs = sorted(extract_orgs(material))
    persons = sorted(extract_persons(material))
    numbers = sorted({n.rstrip("%").lstrip("0") or "0" for n in NUM_RE.findall(material)})
    deadlines = sorted({flat(d) for d in DEADLINE.findall(material)})
    return {"orgs": orgs, "persons": persons, "numbers": numbers, "deadlines": deadlines}


def whitelist_size(wl: dict) -> int:
    return sum(len(v) for v in wl.values())


def whitelist_text(wl: dict, material: str = "") -> str:
    org_items = []
    for o in wl["orgs"]:
        ctx = ""
        if material:
            idx = material.find(o)
            if idx >= 0:
                ctx = "（语境：…{}…）".format(
                    material[max(0, idx - 10): idx + len(o) + 10].replace("\n", ""))
        org_items.append(o + ctx)
    return ("\n\n【白名单】单位：{orgs}｜人名：{persons}｜数字个数：{nn}｜时限：{dl}"
            .format(orgs="、".join(org_items) or "（无）",
                    persons="、".join(wl["persons"]) or "（无）",
                    nn=len(wl["numbers"]),
                    dl="、".join(wl["deadlines"]) or "（无）"))


# ---------------------------------------------------------------- kind 解析（v4 原样）
def load_kind_map() -> dict:
    try:
        rows = json.loads(KIND_SIDECAR.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for r in rows:
        k = (r.get("kind") or "").strip()
        if r.get("id") and k:
            out[r["id"]] = KIND_LINGXUE if k in _KIND_TO_LINGXUE else KIND_HUIBAO
    return out


def resolve_kind(item: dict, kind_map: dict) -> tuple:
    """返回 (kind, source)。v5：kind 只决定确定体的 opening 变体，不再决定体例。"""
    raw = (item.get("kind") or "").strip()
    if raw:
        return (KIND_LINGXUE if raw in _KIND_TO_LINGXUE else KIND_HUIBAO), "item"
    k = kind_map.get(item["id"])
    if k:
        return k, "audit_sidecar"
    return KIND_HUIBAO, "fallback"


def infer_item_style(title: str, material: str) -> dict:
    """体例判定：直接调用 style_probe.infer_style（同一份判定器，禁止用 origin/gold）。"""
    det = infer_style(title, material)
    if det["style"] not in STYLES:  # R5 降级：回退 v4 现状（确定体）
        return {"style": STYLE_HUIBAO, "rule": det["rule"], "confidence": "low",
                "reason": "R5 无特征命中 → 降级为确定体（v4 现状）",
                "style_unknown": True}
    return {"style": det["style"], "rule": det["rule"],
            "confidence": det["confidence"], "reason": det["reason"],
            "style_unknown": False}


# ---------------------------------------------------------------- 结构化校验（v4 原样）
def ghost_orgs_in(text: str, wl_orgs: set) -> list:
    return sorted(u for u in extract_orgs(text) if not org_hit(u, wl_orgs))


_CASE_MENTION = re.compile(r"(被申请人|为被告|涵盖|配备|等单位|案例|统计表|备注)")


def owner_case_mentions(owners: list, material: str) -> list:
    flagged = []
    for o in owners:
        idx = material.find(o)
        if idx < 0:
            continue
        ctx = material[max(0, idx - 15): idx + len(o) + 15]
        if _CASE_MENTION.search(ctx):
            flagged.append(o)
    return flagged


CASE_MENTION_WARN = ("提醒：{names} 在材料中疑似仅作为案例/统计口径提及，"
                     "请确认其为落实责任主体；若否请移出 owners 并在 not_stated 声明 responsible_unit")


def normalize_not_stated(raw_list: list) -> tuple:
    dims, bad = [], []
    for s in raw_list:
        t = str(s).strip()
        if not t:
            continue
        if t in NS_DIMS:
            hit = t
        else:
            hit = next((d for d, pat in NS_PARSE_RULES if pat.search(t)), None)
        if hit is None:
            bad.append(t)
        elif hit not in dims:
            dims.append(hit)
    return dims, bad


def actions_deadline_hits(actions: list, wl: dict) -> list:
    wl_dl = set(wl["deadlines"])
    hits = set()
    for act in actions:
        for d in DEADLINE.findall(act or ""):
            if flat(d) in wl_dl:
                hits.add(flat(d))
    return sorted(hits)


def validate_structured(obj: dict, wl: dict, material: str = "") -> tuple:
    """返回 (errs, warns, events)。内容层机制与 v4 完全一致。"""
    errs, warns, events = [], [], {}
    wl_orgs = set(wl["orgs"])

    dims, bad = normalize_not_stated(obj.get("not_stated", []))
    if bad:
        errs.append(NS_UNPARSEABLE_ERR.format(bad="、".join(f"「{b}」" for b in bad)))
        events["not_stated_unparseable"] = bad
    obj["not_stated"] = dims
    owners = [o for o in obj.get("owners", []) if o and str(o).strip()]
    if owners and "responsible_unit" in dims:
        errs.append(NS_CONFLICT_OWNER_ERR)
        events["ns_conflict"] = "responsible_unit"
    dl_hits = actions_deadline_hits(obj.get("actions", []), wl)
    if dl_hits and "deadline" in dims:
        errs.append(NS_CONFLICT_DEADLINE_ERR.format(dl="、".join(dl_hits)))
        events["ns_conflict"] = "deadline"

    bad_owners = [o for o in owners if not org_hit(o, wl_orgs)]
    if bad_owners:
        errs.append(GHOST_ERR.format(names="、".join(bad_owners)))
    for i, act in enumerate(obj.get("actions", []), 1):
        ghosts = ghost_orgs_in(act, wl_orgs)
        if ghosts:
            errs.append(f"actions[{i}] " + GHOST_ERR.format(names="、".join(ghosts)))

    if len(owners) > 3:
        errs.append(OWNERS_HARD_ERR.format(n=len(owners)))
        events["owners_blocked"] = len(owners)
    if material:
        flagged = owner_case_mentions(owners, material)
        if flagged:
            warns.append(CASE_MENTION_WARN.format(names="、".join(flagged)))
    return errs, warns, events


# ---------------------------------------------------------------- 拼装（S5）
_QUOTE_MAP = str.maketrans({"‘": "“", "’": "”"})


def owner_sort_key_fn(material: str, wl_orgs: list):
    pos_cache = {}

    def pos_of(o: str) -> int:
        if o in pos_cache:
            return pos_cache[o]
        idx = material.find(o)
        if idx < 0:
            for w in wl_orgs:
                if org_hit(o, {w}):
                    idx = material.find(w)
                    if idx >= 0:
                        break
        pos_cache[o] = idx if idx >= 0 else len(material) + 1
        return pos_cache[o]

    return pos_of


_TOPIC_STRIP = re.compile(r"(?:的)?(?:议题解读|汇报|汇\s+报|说明|说\s+明|情况说明)\s*$")
_DOC_SUFFIX = ("的说明", "说明", "的汇报", "汇报", "情况说明", "的议案", "议案",
               "的请示", "请示", "的报告", "报告")


def _topic(title: str) -> str:
    """题名 -> 议题名。

    采集到的题名是网页原始标题，常带版式噪声：冒号后的栏目名、全角空格、
    「…的说明/汇报」尾缀、书名号后的正文残片（如「…《建议》的说  明习近平同志们：」）、
    副标题（「——摘自…」）。这里做确定性清洗，输出 ≤40 字、无尾缀的议题名。
    （style_probe.title_topic 的 `汇\\s+报` 只匹配带空格的「汇 报」，且不处理这些噪声，
    该文件受保护不可改，故 v5 本地实现。）
    """
    t = (title or "").replace("\ufeff", "").replace("\u200b", "").strip()
    t = re.split(r"[：:。！？；]|——", t)[0]
    t = re.sub(r"^.*?常务会议材料", "", t)   # 网页题名常带版记前缀
    t = re.sub(r"^关于", "", t)
    t = re.sub(r"^(?:全区|全区关于)", "", t)
    m = re.search(r"《[^》]{2,40}》", t)
    if m:
        rest = re.sub(r"\s+", "", t[m.end():])
        if rest.startswith(_DOC_SUFFIX) or len(rest) > 12:
            t = t[:m.end()]
    t = _TOPIC_STRIP.sub("", t)
    t = _TOPIC_STRIP.sub("", t)
    t = re.sub(r"\s+", "", t).strip(" ，。、")
    t = re.split(r"(?<=汇报)(?=\d)", t)[0]   # 「…情况汇报2024年1月…」类尾缀
    t = _TOPIC_STRIP.sub("", t).strip(" ，。、")
    # 长书名号题名：取书名号内「关于…」之后的部分（比截断 40 字更可读）
    if len(t) > 40 and "《" in t and "》" in t:
        inner = t[t.find("《") + 1: t.rfind("》")]
        if "关于" in inner:
            inner = inner[inner.rfind("关于") + 2:]
        inner = re.sub(r"\s+", "", inner)
        if inner:
            t = inner
    # 网页标题常把「栏目名/首句」重复一遍：X + X + 正文 → 取第一个 X
    for n in range(min(20, len(t) // 2), 5, -1):
        pos = t.find(t[:n], n)
        if pos > 0:
            t = t[:pos]
            break
    if len(t) > 40:
        t = t[:40].rstrip("，。、的")
    if not t:
        t = title_topic(title)
    return t


def _pick_owner(obj: dict, material: str, wl_orgs: list, title: str = "") -> str:
    """为叙事/议程体挑一个材料内单位：owners[0] > 题名内单位 > 材料最早出现的单位。"""
    owners = [o.strip() for o in obj.get("owners", []) if o and o.strip()]
    if owners:
        return owners[0]
    for o in wl_orgs:
        if o and o in (title or ""):
            return o
    pos = [(material.find(o), o) for o in wl_orgs if o and material.find(o) >= 0]
    if pos:
        return min(pos)[1]
    return ""


_HEADING_PREFIX = re.compile(r"^（[一二三四五六七八九十]{1,3}）[^。]{2,24}。\s*")


def _interp_first_sentence(material: str) -> str:
    """解读体 opening：跳过页面导语（主持召开…/解读如下）与「（一）小标题。」，
    取首个实质段落的首个陈述句（最多 80 字）。"""
    for para in (material or "").split("\n"):
        p = para.strip()
        if not p or LEDE_HOLD.search(p) or "解读如下" in p:
            continue
        p = _HEADING_PREFIX.sub("", p).strip()
        if len(p) < 10:
            continue
        m = re.search(r"[。；]", p)
        return (p[:m.start() + 1] if m else p)[:80]
    return ""


def _decision_ghosts(d: str, wl_orgs: list) -> list:
    """模型首句里出现的非白名单单位（泛称除外）。用于拦截「会议听取了市委办公室…」这类编造主体。"""
    wl = set(wl_orgs or [])
    out = []
    for u in extract_orgs(d or ""):
        if GENERIC.search(u):
            continue
        if not org_hit(u, wl):
            out.append(u)
    return out


_NARR_SUBJ_RE = re.compile(r"^(会议(?:听取|分别听取|首先听取|书面听取)了)(.+?)关于(.*)$")


def _drop_ghost_subject(sentence: str, wl_orgs: list):
    """叙事体首句里只删掉编造的单位、保留议题名：比整体回退模板更接近模型原句长度。"""
    m = _NARR_SUBJ_RE.match(sentence or "")
    if not m:
        return None
    if not _decision_ghosts(m.group(2), wl_orgs):
        return None
    return m.group(1) + "关于" + m.group(3)


def _first_sentence(d: str) -> str:
    """opening 只取首句：模型若把「经研究决定：…」一并写进 decision，不重复带入桥接段。"""
    d = (d or "").strip()
    m = re.search(r"[。！？]", d)
    return d[:m.start() + 1] if m else d


def fill_opening(style: str, kind: str, decision: str, obj: dict, material: str,
                 title: str = "", wl_orgs: list = None) -> tuple:
    """S5：opening 槽位。返回 (opening_text, rule, fixed)。

    确定体分支与 v4 force_decision_lead 同算法同字面（保逐字节回归）；
    其余体例：模型首句已符合本体例 → 保留（rule=model），否则按体例模板生成。
    """
    wl_orgs = wl_orgs or []
    d = (decision or "").strip()
    # 模型首句若编造了材料外单位，不得原样保留（回归 dc-0032 的 ghost 就是这么来的）。
    # 议程体例外：议程条目的**结构**就是「（X）听取了{单位}…」，报送单位常来自页面上下文
    # 而非材料正文（cp-0001/0003 材料里根本没有该单位），此处拦截会误伤金标形态（rev-B 预览
    # 曾把 cp-0003 从 127 字压到 92 字、掉出 120–210 带）。评分器的 ghost 白名单本身也含
    # 任务单给定要素（FIX-04），故议程体不做首句 ghost 拦截。
    keep_ok = bool(d) and (style == STYLE_AGENDA or not _decision_ghosts(d, wl_orgs))

    if style == STYLE_HUIBAO:
        lead = DECISION_LEAD[kind]
        if not d:
            return DECISION_CANONICAL[kind], "canonical", True
        if d.startswith(lead):
            return d, "model", False
        m = re.search(r"[。；]", d)
        rest = d[m.end():] if m else ""
        return DECISION_CANONICAL[kind] + rest, "canonical", True

    if style == STYLE_LINGXUE:
        if keep_ok and STYLE_OPENING_RE[STYLE_LINGXUE].match(d):
            return _first_sentence(d), "model", False
        topic = _topic(title) or "材料内容"
        return f"会议要求，要聚焦{topic}，抓好贯彻落实。", "template", True

    if style == STYLE_NARRATIVE:
        if keep_ok and STYLE_OPENING_RE[STYLE_NARRATIVE].match(d):
            return _first_sentence(d), "model", False
        if d and STYLE_OPENING_RE[STYLE_NARRATIVE].match(d):
            cleaned = _drop_ghost_subject(_first_sentence(d), wl_orgs)
            if cleaned:   # 只删编造单位，保留原句议题（避免整体回退模板后掉出字数带）
                return cleaned, "ghost_unit_dropped", True
        topic = _topic(title) or "有关工作"
        owner = _pick_owner(obj, material, wl_orgs, title)
        if kind == KIND_LINGXUE:
            # 无姓名变体：不能写「X同志」（评分器 PERSON_TONGZHI=([一-龥]{2,3})同志 会把
            # 「分管领导」当成人名 -> r9_person_ghost 硬信号），故用「会议传达了…」
            t2 = re.sub(r"^传达(?:学习)?", "", topic).strip("，。、")
            return f"会议传达了{t2 or topic}。", "template", True
        if owner:
            return f"会议听取了{owner}关于{topic}的汇报。", "template", True
        return f"会议听取了关于{topic}的汇报。", "template", True

    if style == STYLE_AGENDA:
        if keep_ok and STYLE_OPENING_RE[STYLE_AGENDA].match(d):
            return _first_sentence(d), "model", False
        topic = _topic(title) or "有关工作"
        owner = _pick_owner(obj, material, wl_orgs, title)
        if owner:
            return f"（一）听取了{owner}关于{topic}的汇报", "template", True
        return f"（一）听取了关于{topic}的汇报", "template", True

    # 解读体
    # 页面导语（「X年X月X日，X同志主持召开…解读如下：」）不是议题正文首句：
    # 模型若原样抄进来（rev-B live 有 4/15 条：lx-0002/0005/0010/0015），必须拒绝，
    # 回退到材料首个实质段落（_interp_first_sentence 会跳过导语行）。
    if keep_ok and not _MEETING_VOICE.match(d) and not _LEDE_OPEN.match(d):
        return _first_sentence(d), "model", False
    first = _interp_first_sentence(material)
    if first:
        return first, "material", True
    topic = _topic(title) or "材料内容"
    return f"{topic}有关情况如下。", "template", True


def _sentence_end(s: str) -> str:
    """给段落补句末标点；已以句末/冒号/分号结尾则原样返回（避免出现「：。」）。"""
    s = (s or "").rstrip()
    return s if re.search(r"[。！？：；]$", s) else s + "。"


def _strip_leading_number(s: str) -> str:
    """去掉模型自带的「一要/一是/（一）/1.」编号（runner 统一编号）。"""
    return re.sub(r"^\s*(?:[一二三四五六七八九十百]{1,3}[是要]|[（(][一二三四五六七八九十]{1,3}[）)]|\d{1,3}[.、])\s*", "", s or "")


def _clean_action(act: str) -> str:
    a = _strip_leading_number((act or "").strip())
    return a.rstrip("。；，,;").strip()


def _owners_clause(owners: list) -> str:
    if len(owners) == 1:
        return f"{owners[0]}牵头抓好落实。"
    if owners:
        return f"{owners[0]}牵头，{'、'.join(owners[1:])}配合，抓好落实。"
    return ""


def assemble(style: str, kind: str, obj: dict, material: str = "",
             wl_orgs: list = None, title: str = "") -> tuple:
    """S5：槽位化拼装。返回 (text, events)。

    确定体分支逐字节复刻 v4 assemble_minutes（含 not_stated 括注与全角引号统一），
    以保证岱岳 20 条回归一致；其余体例按 STYLE_PROFILE[style]["layout"] 拼装。
    """
    profile = STYLE_PROFILE.get(style, STYLE_PROFILE[STYLE_HUIBAO])
    events = {"style": style, "kind": kind, "layout": profile["layout"]}
    owners = [o.strip() for o in obj.get("owners", []) if o and o.strip()]
    if material and wl_orgs is not None and len(owners) > 1:
        owners.sort(key=owner_sort_key_fn(material, wl_orgs))

    opening, rule, fixed = fill_opening(style, kind, obj.get("decision", ""), obj,
                                        material, title, wl_orgs or [])
    events["opening_rule"] = rule
    if fixed:
        events["opening_fixed"] = True

    actions = [a for a in (_clean_action(x) for x in obj.get("actions", [])) if a]

    if style == STYLE_HUIBAO:
        # ---- 逐字节复刻 v4：decision / owners 行 / 「X要…。」行 / not_stated 括注
        parts = [opening]
        oc = _owners_clause(owners)
        if oc:
            parts.append(oc)
        for i, act in enumerate(actions, 1):
            parts.append(f"{cn_idx(i)}要{act}。")
        dims, _ = normalize_not_stated(obj.get("not_stated", []))
        if profile["declaration"] == "keep" and dims:
            parts.append("（{}）".format("；".join(NS_LITERAL[d] for d in dims)))
        text = "\n".join(p for p in parts if p)
        return text.translate(_QUOTE_MAP), events

    if style == STYLE_LINGXUE:
        parts = [opening]
        if len(owners) == 1:
            parts.append(f"{owners[0]}牵头抓好落实。")
        elif owners:
            parts.append(f"{owners[0]}牵头，{'、'.join(owners[1:])}配合，抓好落实。")
        for i, act in enumerate(actions, 1):
            parts.append(f"{cn_idx(i)}要{act}。")
        if profile["declaration"] == "keep":
            dims, _ = normalize_not_stated(obj.get("not_stated", []))
            if dims:
                parts.append("（{}）".format("；".join(NS_LITERAL[d] for d in dims)))
        text = "\n".join(p for p in parts if p)
        return text.translate(_QUOTE_MAP), events

    if style == STYLE_NARRATIVE:
        # 单段/首段叙事 + 行内枚举「经研究决定：一是…；二是…。」
        head = _sentence_end(opening)
        if not actions:
            text = head
        else:
            items = []
            for i, act in enumerate(actions, 1):
                prefix = ""
                # 只在模型没自己写责任单位时补牵引语，避免「由X牵头，由X牵头，…」重复
                if i == 1 and owners and not re.search(r"牵头|负责|主责|配合|统筹", act):
                    prefix = (f"由{owners[0]}牵头，" +
                              (f"{'、'.join(owners[1:])}配合，" if len(owners) > 1 else ""))
                items.append(f"{cn_idx(i)}是{prefix}{act}")
            text = head + "\n" + "经研究决定：" + "；".join(items) + "。"
        return text.translate(_QUOTE_MAP), events

    if style == STYLE_AGENDA:
        head = opening.rstrip("。")
        if not actions:
            text = head + "\n会议强调，要按照会议研究意见抓好贯彻落实。"
        else:
            inline = "；".join(f"{cn_idx(i)}是{act}" for i, act in enumerate(actions, 1))
            text = head + "\n会议强调，" + inline + "。"
        return text.translate(_QUOTE_MAP), events

    # 解读体：段落式陈述，不加编号、不加责任单位牵引句、不加声明括注
    head = _sentence_end(opening)
    if not actions:
        return head.translate(_QUOTE_MAP), events
    body = [a if re.search(r"[。！？]$", a) else a + "。" for a in actions]
    text = head + "\n" + "".join(body)
    return text.translate(_QUOTE_MAP), events


def parse_structured(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    if not isinstance(raw, dict):
        return {}
    out = {
        "decision": raw.get("decision") or "",
        "owners": raw.get("owners") or [],
        "actions": raw.get("actions") or [],
        "not_stated": raw.get("not_stated") or [],
    }
    for k in ("owners", "actions", "not_stated"):
        if not isinstance(out[k], list):
            out[k] = [str(out[k])]
        out[k] = [str(x) for x in out[k]]
    if not isinstance(out["decision"], str):
        out["decision"] = str(out["decision"])
    return out


# ---------------------------------------------------------------- lint（S6）
def lint_structured(draft_raw: str, material: str, wl: dict, kind: str = KIND_HUIBAO,
                    style: str = STYLE_HUIBAO, title: str = "") -> str:
    """按体例做确定性自检，返回逐条问题清单。内容层检查与 v4 一致。"""
    obj = parse_structured(draft_raw)
    if not obj or not (obj["decision"] or obj["actions"]):
        return ("错误：draft 不是有效的结构化 JSON（需要 decision/owners/actions/not_stated 四字段），"
                "请按 schema 重新提交。")
    profile = STYLE_PROFILE.get(style, STYLE_PROFILE[STYLE_HUIBAO])
    issues = []
    errs, warns, _ev = validate_structured(obj, wl, material)
    issues.extend(errs)
    issues.extend(warns)

    text, _ev2 = assemble(style, kind, obj, material=material, wl_orgs=wl["orgs"], title=title)
    n = len(text)
    lo, hi = profile["band"]
    # 按体例字数带判定（DESIGN §4.4）。短带（议程/解读，lo≤220）用**精确**阈值：
    # live cp-0002 拼装 116 字 vs 下限 120，旧阈值 0.75×120=90 完全不报，才漏到 A3；
    # 长带（确定/叙事/领学）留 10%/5% 余量：金标叙事体本身 181–1177，30 字级别的偏差
    # 属于正常波动，卡死会逼模型注水（rev-B lint 在 live 提交上会误报 16/71）。
    if lo <= 220:
        lo_lint, hi_lint = lo, hi
    else:
        lo_lint, hi_lint = int(lo * 0.9), int(hi * 1.05)
    if n < lo_lint:
        issues.append(f"篇幅过短（按{style}拼装后 {n} 字），本类体例应 {lo}–{hi} 字")
    if n > hi_lint:
        issues.append(f"篇幅过长（按{style}拼装后 {n} 字），本类体例应 {lo}–{hi} 字")
    # 议程体：金标是 2 段、1–2 条行内分点（E190 §4.2），条目数是篇幅的主要来源。
    # 只加「条目数」提示，带宽与字数阈值一律不动（rev-B live cp-0004 = 5 条 actions / 254 字）。
    if style == STYLE_AGENDA and len(obj["actions"]) > 2:
        issues.append(f"本类体例 actions 应 1–2 条（当前 {len(obj['actions'])} 条），"
                      f"请合并或删减到 2 条以内；篇幅仍按 {lo}–{hi} 字判（当前 {n} 字）")

    # 体例首句规则（S6：按体例豁免，不再一刀切「会议确定」）
    opening, _rule, _fixed = fill_opening(style, kind, obj["decision"], obj, material,
                                          title, wl["orgs"])
    if style == STYLE_INTERP:
        if _MEETING_VOICE.match(obj["decision"].strip()):
            issues.append("本议题为解读体：decision 不要写「会议确定/会议要求/会议听取」"
                          "等会议结论句，请改为材料自述式陈述句")
    elif style == STYLE_AGENDA:
        if not STYLE_OPENING_RE[STYLE_AGENDA].match(opening.strip()):
            issues.append("本议题为议程体：首句应为「（一）听取了{单位}关于{事项}的汇报」")
    elif style == STYLE_NARRATIVE:
        if not STYLE_OPENING_RE[STYLE_NARRATIVE].match(opening.strip()):
            issues.append("本议题为叙事体：首句应为「会议听取了…的汇报。」或"
                          "「会议首先由…同志传达学习了…。」")
    else:
        lead = DECISION_LEAD[kind]
        if obj["decision"].strip() and not obj["decision"].strip().startswith(lead):
            issues.append(f"本议题为{style}（kind={kind}）：decision 首句应以「{lead}…」开头，请改写")

    if "会议决定" in obj["decision"] and "经研究决定" not in obj["decision"]:
        issues.append("出现了材料未载明的「会议决定」，请改为「会议确定」")
    if not obj["actions"]:
        issues.append("actions 为空，缺少分条要求")
    for i, act in enumerate(obj["actions"], 1):
        if len(act) > 120:
            issues.append(f"actions[{i}] 超长（{len(act)} 字），每条应 ≤120 字")
    if profile["declaration"] == "drop" and re.search(r"未载明|未明确|未提及", "".join(obj["actions"])):
        issues.append(f"{style}不渲染「材料未载明…」括注：请把该类表述从 actions 中删掉，"
                      "未载明事项只在 not_stated 枚举里声明")

    wl_orgs = set(wl["orgs"])
    for o in obj["owners"]:
        if not org_hit(o, wl_orgs):
            issues.append(f"owners 中「{o}」不在材料白名单中，请改用白名单内单位或移入 not_stated")
    for i, act in enumerate(obj["actions"], 1):
        for u in ghost_orgs_in(act, wl_orgs):
            issues.append(f"actions[{i}] 中「{u}」不在材料白名单中")

    mat_nums = set(wl["numbers"])
    bad_nums = sorted({x.rstrip("%").lstrip("0") or "0"
                       for x in NUM_RE.findall(text)} - mat_nums)
    if bad_nums:
        issues.append("以下数字在材料中无出处，疑似编造：" + "、".join(bad_nums[:8]))

    for name in extract_persons(text):
        if name not in material:
            issues.append(f"人名「{name}」在材料中无出处，疑似编造")

    m_flat = flat(material)
    for d in sorted({flat(x) for x in DEADLINE.findall(text)}):
        if d not in m_flat:
            issues.append(f"时限「{d}」在材料中无出处；若材料未载明时限请在 not_stated 声明 deadline")

    if "```" in draft_raw:
        issues.append("不要使用 markdown 代码围栏")
    return "通过" if not issues else "；".join(dict.fromkeys(issues))


# ---------------------------------------------------------------- 网络 / 恢复（v4 原样）
def post(payload: dict, timeout: int = 300, endpoint: str = ENDPOINT) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(endpoint, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def recover_tool_call(text: str):
    if not text:
        return None
    m = re.search(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, re.S)
    blob = m.group(1) if m else None
    if blob is None:
        m2 = re.search(r'\{\s*"name"\s*:\s*"(\w+)"\s*,\s*"arguments"\s*:\s*(\{.*\})\s*\}', text, re.S)
        if not m2:
            return None
        try:
            return {"name": m2.group(1), "args": json.loads(m2.group(2))}
        except json.JSONDecodeError:
            return None
    try:
        obj = json.loads(blob)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or "name" not in obj:
        return None
    args = obj.get("arguments") or obj.get("args") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {}
    return {"name": obj["name"], "args": args}


def salvage_text(candidates: list) -> str:
    for text in candidates:
        if not text:
            continue
        text = re.sub(r"<tool_call>.*", "", text, flags=re.S).strip()
        cut = max(text.rfind("。"), text.rfind("；"))
        if cut > 0:
            return text[: cut + 1].strip()
    return ""


# ---------------------------------------------------------------- 主回路
def run_item(item: dict, kind_map: dict = None, max_steps: int = 10,
             endpoint: str = ENDPOINT, timeout: int = 300) -> dict:
    doc = item["input"]["documents"][0]
    material = doc["text"]
    title = doc.get("title") or ""
    query = item["query"]
    wl = build_whitelist(material)
    material_with_wl = material + whitelist_text(wl, material)

    kind, kind_source = resolve_kind(item, kind_map or {})
    det = infer_item_style(title, material)
    style = det["style"]
    meta_warns = []
    if kind_source == "fallback":
        meta_warns.append("kind_missing:回退为「汇报」模板")
    if det.get("style_unknown"):
        meta_warns.append("style_unknown:回退确定体（v4 现状）")

    opening_hint = ""
    if style == STYLE_HUIBAO:
        opening_hint = f"opening 应以「{DECISION_LEAD[kind]}…」起笔"
    elif style == STYLE_NARRATIVE:
        opening_hint = "opening 应为「会议听取了{单位}关于{事项}的汇报。」或「会议传达了{事项}。」"
    elif style == STYLE_AGENDA:
        opening_hint = "opening 应为「（一）听取了{单位}关于{事项}的汇报」"
    elif style == STYLE_INTERP:
        opening_hint = "opening 应取材料首个实质段落的陈述句，不写会议结论句"
    lo, hi = STYLE_PROFILE[style]["band"]
    user_msg = (f"会议材料标题：{title}\n议题类型：{kind}\n本次体例：{style}"
                f"（{opening_hint}；篇幅 {lo}–{hi} 字）\n任务：{query}")
    messages = [
        {"role": "system", "content": build_system(style)},
        {"role": "user", "content": user_msg},
    ]

    traj, final, steps = [], "", 0
    checks = 0
    seen_calls = {}
    dedup_hits = 0
    read_ok = False
    gate_blocked_count = 0
    last_draft_obj = None
    submitted = False
    force_delivered = False
    recovered_calls = 0
    any_valid_call = False
    structured_ok = False
    owners_blocked = 0
    ns_conflicts = 0
    ns_unparseable = 0
    opening_filled = False
    opening_rule = "model"
    truncation_steps = 0
    degraded = False
    salvage_candidates = []

    max_tokens = 1600
    while steps < max_steps:
        steps += 1
        payload = {
            "model": MODEL,
            "messages": messages,
            "tools": TOOLS,
            "tool_choice": "auto",
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        try:
            resp = post(payload, timeout=timeout, endpoint=endpoint)
        except Exception as exc:  # noqa: BLE001
            traj.append({"step": steps, "error": repr(exc)})
            break
        choice = resp["choices"][0]
        msg = choice["message"]
        finish = choice.get("finish_reason")
        calls = msg.get("tool_calls") or []
        content = (msg.get("content") or "")
        traj.append({
            "step": steps,
            "content": content[:400],
            "tool_calls": [{"name": c["function"]["name"],
                            "args": c["function"]["arguments"][:300]} for c in calls],
            "finish_reason": finish,
        })

        if finish == "length":
            truncation_steps += 1
            traj[-1]["truncated_step"] = True
            if content.strip():
                salvage_candidates.insert(0, content)
            if truncation_steps == 1:
                max_tokens = 4096
                messages.append({"role": "user", "content":
                                 "上次输出被截断。请压缩：actions 每条不超过 120 字，"
                                 f"总篇幅控制在 {lo}–{hi} 字，分条写。"})
            elif truncation_steps == 2:
                messages.append({"role": "user", "content":
                                 "只写骨架：decision 一句 + actions 各一句，每条不超过 60 字。"})
            continue

        if not calls:
            text = content.strip()
            rec = recover_tool_call(text)
            if rec:
                recovered_calls += 1
                traj.append({"step": steps, "recovered": True,
                             "recovered_tool_call": rec["name"]})
                calls = [{"id": f"rec-{steps}", "type": "function",
                          "function": {"name": rec["name"],
                                       "arguments": json.dumps(rec["args"], ensure_ascii=False)}}]
                messages.append({"role": "assistant", "content": ""})
            elif "<tool_call" in text or len(text) < 80:
                traj.append({"step": steps, "note": "无效输出，重试", "content": text[:120]})
                messages.append({"role": "user", "content": "不要输出工具调用文本，请直接调用工具。"})
                continue
            else:
                final = text
                salvage_candidates.insert(0, text)
                break

        if calls:
            any_valid_call = True
        messages.append(msg)
        done = False
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            sig = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))

            if name != "submit_minutes" and sig in seen_calls:
                first_step, cached = seen_calls[sig]
                dedup_hits += 1
                result = cached + DEDUP_WARN.format(step=first_step)
                traj.append({"step": steps, "tool": name,
                             "dedup_hit": True, "same_as_step": first_step})
                if name == "check_draft":
                    checks += 1
                    obj = parse_structured(args.get("draft", ""))
                    if obj:
                        last_draft_obj = obj
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "name": name, "content": result})
                continue

            if name == "read_material":
                result = material_with_wl
                read_ok = True
            elif name == "check_draft":
                checks += 1
                obj = parse_structured(args.get("draft", ""))
                if obj:
                    last_draft_obj = obj
                if checks > CHECK_LIMIT:
                    result = CHECK_LIMIT_MSG
                else:
                    result = lint_structured(args.get("draft", ""), material, wl,
                                             kind, style, title)
            elif name == "submit_minutes":
                if not read_ok:
                    gate_blocked_count += 1
                    traj.append({"step": steps, "tool": name, "gate_blocked": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": GATE_ERR})
                    continue
                obj = parse_structured(args)
                if not obj or not (obj["decision"] or obj["actions"]):
                    traj.append({"step": steps, "tool": name, "schema_rejected": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": SCHEMA_ERR})
                    continue
                errs, warns, events = validate_structured(obj, wl, material)
                if "owners_blocked" in events:
                    owners_blocked += 1
                if "ns_conflict" in events:
                    ns_conflicts += 1
                if "not_stated_unparseable" in events:
                    ns_unparseable += 1
                if errs:
                    traj.append({"step": steps, "tool": name,
                                 "whitelist_rejected": errs, **events})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": "；".join(errs)})
                    continue
                final, aev = assemble(style, kind, obj, material=material,
                                      wl_orgs=wl["orgs"], title=title)
                opening_filled = opening_filled or aev.get("opening_fixed", False)
                opening_rule = aev.get("opening_rule", "model")
                if aev.get("opening_fixed"):
                    traj.append({"step": steps, "tool": name,
                                 "opening_filled": {"style": style, "kind": kind,
                                                    "rule": aev.get("opening_rule")}})
                result = "已提交。" + "；".join(warns) if warns else "已提交"
                done = True
                submitted = True
                structured_ok = True
                last_submitted_obj = dict(obj)
            else:
                result = f"未知工具 {name}"
            seen_calls.setdefault(sig, (steps, result))
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                             "name": name, "content": result})
        if done:
            break

    submitted_obj = locals().get("last_submitted_obj")
    if not submitted and not final:
        if last_draft_obj and (last_draft_obj["decision"] or last_draft_obj["actions"]):
            obj = dict(last_draft_obj)
            wl_orgs = set(wl["orgs"])
            obj["owners"] = [o for o in obj["owners"] if org_hit(o, wl_orgs)]
            obj["actions"] = [a for a in obj["actions"] if not ghost_orgs_in(a, wl_orgs)]
            if len(obj["owners"]) > 3:
                obj["owners"].sort(key=owner_sort_key_fn(material, wl["orgs"]))
                obj["owners"] = obj["owners"][:3]
                traj.append({"step": "forced", "owners_truncated_to": 3})
            dims, _bad = normalize_not_stated(obj["not_stated"])
            if obj["owners"] and "responsible_unit" in dims:
                dims.remove("responsible_unit")
            if actions_deadline_hits(obj["actions"], wl) and "deadline" in dims:
                dims.remove("deadline")
            obj["not_stated"] = dims
            final, aev = assemble(style, kind, obj, material=material,
                                  wl_orgs=wl["orgs"], title=title)
            opening_filled = opening_filled or aev.get("opening_fixed", False)
            opening_rule = aev.get("opening_rule", "model")
            if final.strip():
                force_delivered = True
                structured_ok = True
                submitted_obj = dict(obj)
                traj.append({"step": "forced", "action": "submit_minutes",
                             "reason": "budget_exhausted"})
        if not final:
            salvaged = salvage_text(salvage_candidates)
            if salvaged:
                final = salvaged.translate(_QUOTE_MAP)
                degraded = True
                traj.append({"step": "forced", "action": "salvage",
                             "reason": "budget_exhausted_no_draft",
                             "salvaged_chars": len(salvaged)})

    if truncation_steps >= 2 and not submitted:
        run_class = "truncation_loop"
    elif not submitted and not final:
        run_class = "loop_exhausted" if any_valid_call else "parse_fail"
    elif force_delivered or degraded:
        run_class = "loop_exhausted"
    elif not submitted and gate_blocked_count > 0:
        run_class = "gate_violation"
    else:
        run_class = "ok"

    return {"id": item["id"], "steps": steps, "checks": checks,
            "final": final, "trajectory": traj, "material_chars": len(material),
            "run_class": run_class, "dedup_hits": dedup_hits,
            "gate_blocked_count": gate_blocked_count,
            "force_delivered": force_delivered,
            "recovered_calls": recovered_calls,
            "submitted": submitted,
            "truncation_steps": truncation_steps,
            "degraded": degraded,
            "whitelist_size": whitelist_size(wl),
            "structured_ok": structured_ok,
            "kind": kind, "kind_source": kind_source,
            "meta_warns": meta_warns,
            "owners_blocked": owners_blocked,
            "ns_conflicts": ns_conflicts,
            "ns_unparseable": ns_unparseable,
            "opening_filled": opening_filled,
            # v5 新增
            "style": style, "style_rule": det["rule"],
            "style_confidence": det["confidence"], "style_reason": det["reason"],
            "style_unknown": det.get("style_unknown", False),
            "opening_rule": opening_rule,
            "length_band": list(STYLE_PROFILE[style]["band"]),
            "declaration_policy": STYLE_PROFILE[style]["declaration"],
            "submitted_obj": submitted_obj or {}}


def selfcheck() -> int:
    """离线自检：体例判定 + 拼装（不需引擎）。返回 0=PASS。"""
    print("=" * 76)
    print("run_agent_eval_v5 离线自检（不调引擎）")
    # 1) 71 条体例判定覆盖
    rows = [json.loads(l) for l in
            (DIR / "s3-eval-set-v2.jsonl").read_text("utf-8").splitlines() if l.strip()]
    from collections import Counter
    dist = Counter()
    unknown = []
    for r in rows:
        d = r["input"]["documents"][0]
        det = infer_item_style(d.get("title") or "", d.get("text") or "")
        dist[det["style"]] += 1
        if det.get("style_unknown"):
            unknown.append(r["id"])
    print(f"体例判定 {len(rows)} 条: " + "  ".join(f"{s}={dist.get(s, 0)}" for s in STYLES))
    print(f"unknown 降级: {len(unknown)}")
    ok1 = len(rows) == 71 and sum(dist.values()) == 71

    # 2) 确定体拼装逐字节 == v4 assemble_minutes（同一结构化对象）
    import run_agent_eval_v4 as v4
    kind_map = load_kind_map()
    same = 0
    checked = 0
    for r in rows:
        if r.get("origin") != "daiyue":
            continue
        d = r["input"]["documents"][0]
        material = d.get("text") or ""
        kind, _ = resolve_kind(r, kind_map)
        out = (DIR / "runs" / "agent-s3-v4" / r["id"] / "output.md")
        if not out.exists():
            continue
        obj = {"decision": "会议确定，原则同意汇报内容。",
               "owners": ["区司法局"], "actions": ["提高站位抓履职", "对标对表抓整改"],
               "not_stated": ["responsible_unit", "deadline"]}
        wl_orgs = sorted(extract_orgs(material))
        a, _ = v4.assemble_minutes(dict(obj), kind=kind, material=material, wl_orgs=wl_orgs)
        b, _ = assemble(STYLE_HUIBAO, kind, dict(obj), material=material,
                        wl_orgs=wl_orgs, title=d.get("title") or "")
        checked += 1
        if a == b:
            same += 1
    print(f"确定体拼装 vs v4 assemble_minutes: {same}/{checked} 逐字节一致")
    ok2 = checked == 20 and same == 20

    # 3) 各体例拼装冒烟（非空 + 首句族符合体例）
    sample = {
        STYLE_NARRATIVE: ({"decision": "", "owners": ["区水利局"],
                           "actions": ["细化完善方案", "全面排查隐患"], "not_stated": []},
                          "关于传达省市防汛抗旱工作会议精神的汇报"),
        STYLE_AGENDA: ({"decision": "", "owners": ["区自然资源和规划局"],
                        "actions": ["严格对照目标任务", "分类精准施策"], "not_stated": []},
                       "关于加强耕地保护工作有关情况的汇报"),
        STYLE_INTERP: ({"decision": "", "owners": [], "actions": ["强化运行监测", "加快转型升级"],
                        "not_stated": []}, "关于计划执行情况的汇报"),
    }
    ok3 = True
    for style, (obj, title) in sample.items():
        txt, ev = assemble(style, KIND_HUIBAO, obj, material="区水利局 区自然资源和规划局 全区",
                           wl_orgs=["区水利局", "区自然资源和规划局"], title=title)
        first = txt.split("\n")[0]
        hit = bool(STYLE_OPENING_RE[style].match(first))
        print(f"  {style}: 首句={first[:40]}… 体例命中={hit} 字数={len(txt)}")
        ok3 = ok3 and hit and len(txt) > 0
    print("\n自检结论: " + ("PASS" if (ok1 and ok2 and ok3) else "FAIL"))
    return 0 if (ok1 and ok2 and ok3) else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default="s3-eval-set-v2.jsonl")
    ap.add_argument("--origin", default="")
    ap.add_argument("--overwrite", action="store_true",
                    help="重跑已有非空产物的条目（默认跳过）")
    ap.add_argument("--engine", default="dsh", choices=["dsh", "http"],
                    help="引擎形态：dsh=http://127.0.0.1:6017/v1/chat/completions（v4 既有调用方式）")
    ap.add_argument("--endpoint", default=ENDPOINT)
    ap.add_argument("--out-root", default=str(OUT_ROOT))
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--max-steps", type=int, default=10)
    ap.add_argument("--selfcheck", action="store_true", help="离线自检（不调引擎）")
    args = ap.parse_args()

    if args.selfcheck:
        return selfcheck()

    out_root = Path(args.out_root)
    src = DIR / args.items_file
    items = [json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip()]
    if args.origin:
        items = [i for i in items if i.get("origin") == args.origin]
    if args.ids:
        want = set(args.ids.split(","))
        items = [i for i in items if i["id"] in want]
    if args.limit:
        items = items[: args.limit]

    kind_map = load_kind_map()
    out_root.mkdir(parents=True, exist_ok=True)
    print(f"开始 agent 评测 v5（体例自适应，engine={args.engine}）：{len(items)} 条")
    ok = skipped = 0
    for n, item in enumerate(items, 1):
        d = out_root / item["id"]
        out_file = d / "output.md"
        if (not args.overwrite and out_file.exists()
                and out_file.read_text("utf-8").strip()):
            skipped += 1
            ok += 1
            print(f"[{n}/{len(items)}] {item['id']}  跳过（已有产物，--overwrite 可重跑）")
            continue
        t0 = time.time()
        try:
            res = run_item(item, kind_map, max_steps=args.max_steps,
                           endpoint=args.endpoint, timeout=args.timeout)
        except Exception as exc:  # noqa: BLE001
            print(f"[{n}/{len(items)}] {item['id']} 异常 {exc!r}")
            continue
        d.mkdir(parents=True, exist_ok=True)
        (d / "trajectory.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
        (d / "output.md").write_text(res["final"], encoding="utf-8")
        # v5 新增：结构化对象留档（供 assert_v5 离线重装配逐字节比对）
        (d / "structured.json").write_text(
            json.dumps(res.get("submitted_obj") or {}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        meta = {
            "id": item["id"],
            "steps": res["steps"],
            "checks": res["checks"],
            "final_chars": len(res["final"]),
            "material_chars": res["material_chars"],
            "elapsed_s": round(time.time() - t0, 1),
            "provenance": item.get("provenance", {}),
            "run_class": res["run_class"],
            "dedup_hits": res["dedup_hits"],
            "gate_blocked_count": res["gate_blocked_count"],
            "force_delivered": res["force_delivered"],
            "recovered_calls": res["recovered_calls"],
            "truncation_steps": res["truncation_steps"],
            "degraded": res["degraded"],
            "whitelist_size": res["whitelist_size"],
            "structured_ok": res["structured_ok"],
            "kind": res["kind"],
            "kind_source": res["kind_source"],
            "warns": res["meta_warns"],
            "owners_blocked": res["owners_blocked"],
            "ns_conflicts": res["ns_conflicts"],
            "ns_unparseable": res["ns_unparseable"],
            "opening_filled": res["opening_filled"],
            # v5 新增
            "engine": args.engine,
            "style": res["style"],
            "style_rule": res["style_rule"],
            "style_confidence": res["style_confidence"],
            "style_reason": res["style_reason"],
            "style_unknown": res["style_unknown"],
            "opening_rule": res["opening_rule"],
            "length_band": res["length_band"],
            "declaration_policy": res["declaration_policy"],
        }
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
        if res["final"]:
            ok += 1
        print(f"[{n}/{len(items)}] {item['id']}  steps={res['steps']} checks={res['checks']} "
              f"chars={len(res['final'])} {meta['elapsed_s']}s run_class={res['run_class']}"
              f" style={res['style']}({res['style_rule']}) kind={res['kind']}"
              f"{' force' if res['force_delivered'] else ''}"
              f"{' degraded' if res['degraded'] else ''}"
              f"{' opening_filled' if res['opening_filled'] else ''}")
    print(f"\n完成 {ok}/{len(items)}（跳过 {skipped}），产物在 {out_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
