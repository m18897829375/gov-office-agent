# -*- coding: utf-8 -*-
"""S3 评测集 agent 运行器 v4（在 run_agent_eval_v3 基础上演进，v3 全部机制保留）。

保留（v3/W1+W2+P0）：实体锁白名单、结构化 submit、check_draft 逐断言自检（≤2 次）、
截断降级重试、salvage 兜底、泛称禁令、M1/M2/M4/M9、recover_tool_call、
owners 案例提及软标记、run_class 五级分类。

v4 新增四项：
  V1 not_stated 声明一致性（治 6/15 矛盾）
     - not_stated 收敛为枚举数组：["responsible_unit", "deadline", "person"]，
       runner 按维度映射统一字面（材料未载明主责单位/具体时限/责任人）；
     - 宽容解析自由文本（含「主责/分工」→responsible_unit、「时限/时间」→deadline、
       「责任人/人员」→person），解析不了的原样退回错误；
     - 互斥校验：owners 非空 + responsible_unit → 拒收；
       actions 任一含白名单内时限词 + deadline → 拒收。
  V2 owners 硬约束与排序（治 dc-0024 过选）
     - owners > 3 由软警告升级为阻断；
     - owners 按材料中首次出现位置排序，拼装分两档：首家「X 牵头」、
       其余「Y、Z 配合」；单家维持「X 牵头抓好落实。」。
  V3 中文编号器（治 dc-0007「20要」）：通用中文数字算法，1–99 全覆盖，
     禁止回退阿拉伯数字。
  V4 kind 模板分支（治领学硬套）
     - kind 来源：条目 kind 字段 → eval-audit.json 旁车映射 → 缺失回退
       「汇报」并记 meta warn；
     - 领学 → decision 首句强制「会议要求，深入学习领会…」；
       汇报 → 「会议确定，原则同意…」；不一致时拼装层直接替换首句；
     - 拼装时全角引号统一（‘ ’ → “ ”），半角括号保留。

产物：runs/agent-s3-v4/<id>/{trajectory.json, output.md, meta.json}
"""
import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(DIR))

# 白名单/核对口径与评分器同源：import 复用 score_agent_eval_v3
from score_agent_eval_v3 import (  # noqa: E402
    DEADLINE, PERSON_STOP, PERSON_TITLE, PERSON_TONGZHI, TITLE_WORDS,
    extract_orgs, org_hit,
)

ENDPOINT = "http://127.0.0.1:6017/v1/chat/completions"
MODEL = "moe-a3b"
OUT_ROOT = DIR / "runs" / "agent-s3-v4"

# ---------------------------------------------------------------- V4 not_stated 枚举
NS_DIMS = ("responsible_unit", "deadline", "person")
NS_LITERAL = {
    "responsible_unit": "材料未载明主责单位",
    "deadline": "材料未载明具体时限",
    "person": "材料未载明责任人",
}
# 自由文本宽容解析：命中关键词 -> 维度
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

# ---------------------------------------------------------------- V4 kind 模板分支
KIND_LINGXUE = "领学"
KIND_HUIBAO = "汇报"
# 旁车映射：eval-audit.json（只读），条目级 kind；jsonl 本身无 kind 字段
KIND_SIDECAR = DIR / "eval-audit.json"
# 领学类同义值归一
_KIND_TO_LINGXUE = {"领学", "传达", "学习", "传达学习"}

DECISION_LEAD = {
    KIND_LINGXUE: "会议要求，深入学习领会",
    KIND_HUIBAO: "会议确定，原则同意",
}
DECISION_CANONICAL = {
    KIND_LINGXUE: "会议要求，深入学习领会材料内容，结合工作实际抓好贯彻落实。",
    KIND_HUIBAO: "会议确定，原则同意汇报内容。",
}

SYSTEM = """你是区政府办公室秘书，负责把部门上会汇报材料整理成区政府常务会议纪要的「议定事项」部分。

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
- actions 每条不超过 120 字；数字必须出自材料。

not_stated 声明（枚举制，硬性格式）：
- not_stated 只能填三个枚举值："responsible_unit"（材料未载明主责单位）、"deadline"（材料未载明具体时限）、"person"（材料未载明责任人），runner 会自动转成规范字面，不要自己写中文句子。
- 声明必须与实际内容一致：owners 非空时不得再声明 responsible_unit；actions 中已写出材料时限时不得再声明 deadline。

写作要求：
- decision 首句按议题类型：汇报类写「会议确定，原则同意汇报内容。」；领学/传达类写「会议要求，深入学习领会…」。runner 会按议题类型强制校正首句。
- 总篇幅 300–700 字，公文纪要体，不要 markdown 标题、不要项目符号、不要解释性文字。"""

SUBMIT_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "description": "结论句，如「会议确定，原则同意汇报内容。」"},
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
            "description": "对结构化草稿做确定性自检（长度/结论句/单位白名单/数字溯源/人名/时限/not_stated 一致性），返回逐条问题清单。最多 2 次。",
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
            "description": "提交最终结构化纪要，runner 拼装成稿，调用后任务结束。",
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


# ---------------------------------------------------------------- V3 中文编号器（1–99）
_CN_DIGIT = "一二三四五六七八九"


def cn_idx(i: int) -> str:
    """通用中文数字：1->一 … 10->十 … 19->十九 20->二十 21->二十一 … 99->九十九。

    禁止回退阿拉伯数字；超出 1–99 抛错（编号由 runner 生成，actions 不会破百）。
    """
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


# ---------------------------------------------------------------- 白名单
# 句首虚字：正则可能把「了/和/及…」粘进姓名候选（如"了林武"），入库前剥离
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
        if n not in text:  # 剥离后必须在原文独立出现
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
            if idx >= 0:  # 首次出现语境，供模型甄别"案例提及"与"责任主体"
                ctx = "（语境：…{}…）".format(
                    material[max(0, idx - 10): idx + len(o) + 10].replace("\n", ""))
        org_items.append(o + ctx)
    return ("\n\n【白名单】单位：{orgs}｜人名：{persons}｜数字个数：{nn}｜时限：{dl}"
            .format(orgs="、".join(org_items) or "（无）",
                    persons="、".join(wl["persons"]) or "（无）",
                    nn=len(wl["numbers"]),
                    dl="、".join(wl["deadlines"]) or "（无）"))


# ---------------------------------------------------------------- V4 kind 解析
def load_kind_map() -> dict:
    """旁车 kind 映射：eval-audit.json（只读）。文件缺失/损坏时返回空表。"""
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
    """返回 (kind, source)。source ∈ item/audit_sidecar/fallback。"""
    raw = (item.get("kind") or "").strip()
    if raw:
        return (KIND_LINGXUE if raw in _KIND_TO_LINGXUE else KIND_HUIBAO), "item"
    k = kind_map.get(item["id"])
    if k:
        return k, "audit_sidecar"
    return KIND_HUIBAO, "fallback"  # 缺失回退「会议确定，原则同意」，记 meta warn


# ---------------------------------------------------------------- 结构化校验与拼装
def ghost_orgs_in(text: str, wl_orgs: set) -> list:
    return sorted(u for u in extract_orgs(text) if not org_hit(u, wl_orgs))


# 单位首次出现语境中命中这些词，提示该单位疑似案例/统计提及而非责任主体
_CASE_MENTION = re.compile(r"(被申请人|为被告|涵盖|配备|等单位|案例|统计表|备注)")


def owner_case_mentions(owners: list, material: str) -> list:
    """返回疑似案例提及的 owner 列表（软提示用，不阻断）。"""
    flagged = []
    for o in owners:
        idx = material.find(o)
        if idx < 0:  # 别名写法，按归一后子串找一次
            continue
        ctx = material[max(0, idx - 15): idx + len(o) + 15]
        if _CASE_MENTION.search(ctx):
            flagged.append(o)
    return flagged


CASE_MENTION_WARN = ("提醒：{names} 在材料中疑似仅作为案例/统计口径提及，"
                     "请确认其为落实责任主体；若否请移出 owners 并在 not_stated 声明 responsible_unit")


def normalize_not_stated(raw_list: list) -> tuple:
    """not_stated 宽容解析。返回 (dims, unparseable)。

    dims 为去重后的维度列表（保持输入顺序）；unparseable 为解析不了的原文。
    """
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
    """actions 中命中的白名单内时限词（互斥校验用）。"""
    wl_dl = set(wl["deadlines"])
    hits = set()
    for act in actions:
        for d in DEADLINE.findall(act or ""):
            if flat(d) in wl_dl:
                hits.add(flat(d))
    return sorted(hits)


def validate_structured(obj: dict, wl: dict, material: str = "") -> tuple:
    """返回 (errs, warns, events)。errs 非空 = 硬校验拒绝；warns 为软提醒（不阻断）。

    v4：not_stated 已在此前置收敛为维度列表（obj["not_stated"] 被就地替换），
    解析不了的自由文本进 errs 原样退回。
    """
    errs, warns, events = [], [], {}
    wl_orgs = set(wl["orgs"])

    # V1：not_stated 枚举收敛 + 互斥校验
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

    # V2：owners > 3 硬阻断（v3 为软警告）
    if len(owners) > 3:
        errs.append(OWNERS_HARD_ERR.format(n=len(owners)))
        events["owners_blocked"] = len(owners)
    if material:
        flagged = owner_case_mentions(owners, material)
        if flagged:
            warns.append(CASE_MENTION_WARN.format(names="、".join(flagged)))
    return errs, warns, events


# ---------------------------------------------------------------- V2/V3/V4 拼装
_QUOTE_MAP = str.maketrans({"‘": "“", "’": "”"})  # V4: 全角引号统一，半角括号保留


def owner_sort_key_fn(material: str, wl_orgs: list):
    """owners 按材料中首次出现位置排序（别名写法回退到其命中的白名单单位位置）。"""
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


def force_decision_lead(decision: str, kind: str) -> tuple:
    """V4：kind 模板分支。首句与 kind 不一致时直接替换首句。返回 (decision, fixed)。"""
    lead = DECISION_LEAD[kind]
    d = (decision or "").strip()
    if not d:
        return DECISION_CANONICAL[kind], True
    if d.startswith(lead):
        return d, False
    m = re.search(r"[。；]", d)
    rest = d[m.end():] if m else ""
    return DECISION_CANONICAL[kind] + rest, True


def assemble_minutes(obj: dict, kind: str = KIND_HUIBAO, material: str = "",
                     wl_orgs: list = None) -> tuple:
    """结构化对象 -> 纪要成稿（纯文本，兼容下游评分器）。返回 (text, meta_events)。"""
    events = {}
    owners = [o.strip() for o in obj.get("owners", []) if o and o.strip()]
    # V2：owners 按材料首次出现位置排序
    if material and wl_orgs is not None and len(owners) > 1:
        owners.sort(key=owner_sort_key_fn(material, wl_orgs))

    decision, fixed = force_decision_lead(obj.get("decision"), kind)
    if fixed:
        events["decision_fixed"] = True
    parts = [decision]

    # V2：拼装分两档——首家牵头，其余配合；单家维持旧模板
    if len(owners) == 1:
        parts.append(f"{owners[0]}牵头抓好落实。")
    elif owners:
        parts.append(f"{owners[0]}牵头，{'、'.join(owners[1:])}配合，抓好落实。")

    for i, act in enumerate(obj.get("actions", []), 1):
        a = (act or "").strip().rstrip("。")
        if a:
            parts.append(f"{cn_idx(i)}要{a}。")

    # V1：not_stated 维度 -> 统一字面
    dims, _ = normalize_not_stated(obj.get("not_stated", []))
    if dims:
        parts.append("（{}）".format("；".join(NS_LITERAL[d] for d in dims)))

    text = "\n".join(p for p in parts if p)
    return text.translate(_QUOTE_MAP), events


def parse_structured(raw) -> dict:
    """容忍：传字符串 JSON / 缺字段 / 误传 minutes 纯文本。"""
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


# ---------------------------------------------------------------- lint（check_draft）
def lint_structured(draft_raw: str, material: str, wl: dict, kind: str = KIND_HUIBAO) -> str:
    """结构化草稿的确定性自检，返回逐条问题清单（供模型定向重写）。"""
    obj = parse_structured(draft_raw)
    if not obj or not (obj["decision"] or obj["actions"]):
        return ("错误：draft 不是有效的结构化 JSON（需要 decision/owners/actions/not_stated 四字段），"
                "请按 schema 重新提交。")
    issues = []
    # V1/V2：与 submit 同源的硬校验，提前暴露给模型
    errs, warns, _ev = validate_structured(obj, wl, material)
    issues.extend(errs)
    issues.extend(warns)

    text, _ev2 = assemble_minutes(obj, kind=kind, material=material, wl_orgs=wl["orgs"])
    n = len(text)
    if n < 250:
        issues.append(f"篇幅过短（拼装后 {n} 字），应 300–700 字")
    if n > 900:
        issues.append(f"篇幅过长（拼装后 {n} 字），应 300–700 字")
    if not re.search(r"会议(确定|原则同意|要求|指出)", obj["decision"]):
        issues.append("decision 缺少结论句（应以「会议确定，原则同意…」或「会议要求…」开头）")
    # V4：kind 一致性提前提示
    lead = DECISION_LEAD[kind]
    if obj["decision"].strip() and not obj["decision"].strip().startswith(lead):
        issues.append(f"本议题为{kind}类，decision 首句应以「{lead}…」开头，请改写")
    if "会议决定" in obj["decision"] and "经研究决定" not in obj["decision"]:
        issues.append("出现了材料未载明的「会议决定」，请改为「会议确定」")
    if not obj["actions"]:
        issues.append("actions 为空，缺少分条要求")
    for i, act in enumerate(obj["actions"], 1):
        if len(act) > 120:
            issues.append(f"actions[{i}] 超长（{len(act)} 字），每条应 ≤120 字")

    # 单位白名单核对（owner + action 逐条）
    wl_orgs = set(wl["orgs"])
    for o in obj["owners"]:
        if not org_hit(o, wl_orgs):
            issues.append(f"owners 中「{o}」不在材料白名单中，请改用白名单内单位或移入 not_stated")
    for i, act in enumerate(obj["actions"], 1):
        for u in ghost_orgs_in(act, wl_orgs):
            issues.append(f"actions[{i}] 中「{u}」不在材料白名单中")

    # 数字溯源：草稿数字必须是材料数字并集的子集
    mat_nums = set(wl["numbers"])
    bad_nums = sorted({x.rstrip("%").lstrip("0") or "0"
                       for x in NUM_RE.findall(text)} - mat_nums)
    if bad_nums:
        issues.append("以下数字在材料中无出处，疑似编造：" + "、".join(bad_nums[:8]))

    # 人名核对
    for name in extract_persons(text):
        if name not in material:
            issues.append(f"人名「{name}」在材料中无出处，疑似编造")

    # 时限核对
    m_flat = flat(material)
    for d in sorted({flat(x) for x in DEADLINE.findall(text)}):
        if d not in m_flat:
            issues.append(f"时限「{d}」在材料中无出处；若材料未载明时限请在 not_stated 声明 deadline")

    if "```" in draft_raw:
        issues.append("不要使用 markdown 代码围栏")
    return "通过" if not issues else "；".join(dict.fromkeys(issues))


# ---------------------------------------------------------------- 网络 / 恢复
def post(payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def recover_tool_call(text: str):
    """从纯文本里恢复被误渲染的 tool_call。"""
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
    """W2-3：从残稿/正文按中文句子边界（。；）截取完整前缀。"""
    for text in candidates:
        if not text:
            continue
        # 去掉可能残缺的 tool_call/JSON 尾巴
        text = re.sub(r"<tool_call>.*", "", text, flags=re.S).strip()
        cut = max(text.rfind("。"), text.rfind("；"))
        if cut > 0:
            return text[: cut + 1].strip()
    return ""


# ---------------------------------------------------------------- 主回路
def run_item(item: dict, kind_map: dict = None, max_steps: int = 10) -> dict:
    material = item["input"]["documents"][0]["text"]
    title = item["input"]["documents"][0]["title"]
    query = item["query"]
    wl = build_whitelist(material)
    material_with_wl = material + whitelist_text(wl, material)

    # V4：kind 解析（item 字段 -> 旁车映射 -> 回退）
    kind, kind_source = resolve_kind(item, kind_map or {})
    meta_warns = []
    if kind_source == "fallback":
        meta_warns.append("kind_missing:回退为「汇报」模板")

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content":
            f"会议材料标题：{title}\n议题类型：{kind}\n任务：{query}"},
    ]
    traj, final, steps = [], "", 0
    checks = 0
    # --- P0 状态 ---
    seen_calls = {}            # M1
    dedup_hits = 0
    read_ok = False            # M4
    gate_blocked_count = 0
    last_draft_obj = None      # M2: 最后一次 check_draft 的结构化草稿
    submitted = False
    force_delivered = False
    recovered_calls = 0
    any_valid_call = False     # M9
    structured_ok = False      # W1: 是否通过结构化校验拼装成稿
    # --- v4 状态 ---
    owners_blocked = 0         # V2: owners>3 硬阻断次数
    ns_conflicts = 0           # V1: not_stated 矛盾拒收次数
    ns_unparseable = 0         # V1: not_stated 自由文本无法解析次数
    decision_fixed = False     # V4: 首句被拼装层替换
    # --- W2 状态 ---
    truncation_steps = 0
    degraded = False
    salvage_candidates = []    # 最近一次在前的截断残稿/正文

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
            resp = post(payload)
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

        # ---------- W2-1/2：截断检测 + 降级重试（变条件） ----------
        if finish == "length":
            truncation_steps += 1
            traj[-1]["truncated_step"] = True
            if content.strip():
                salvage_candidates.insert(0, content)
            # 截断的 tool_call 一律不执行（W2-1，现状保留）
            if truncation_steps == 1:
                max_tokens = 4096
                messages.append({"role": "user", "content":
                                 "上次输出被截断。请压缩：actions 每条不超过 120 字，"
                                 "总篇幅 500 字以内，分条写。"})
            elif truncation_steps == 2:
                messages.append({"role": "user", "content":
                                 "只写骨架：decision 一句 + actions 各一句，每条不超过 60 字。"})
            # 第 3 次起不再放大预算、不再追加指令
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

            # M1 调用签名去重（submit_minutes 豁免）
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
                    result = lint_structured(args.get("draft", ""), material, wl, kind)
            elif name == "submit_minutes":
                # M4 工具前置门：未读过材料禁止提交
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
                final, aev = assemble_minutes(obj, kind=kind, material=material,
                                              wl_orgs=wl["orgs"])
                decision_fixed = decision_fixed or aev.get("decision_fixed", False)
                if aev.get("decision_fixed"):
                    traj.append({"step": steps, "tool": name,
                                 "decision_lead_replaced": kind})
                result = "已提交。" + "；".join(warns) if warns else "已提交"
                done = True
                submitted = True
                structured_ok = True
            else:
                result = f"未知工具 {name}"
            seen_calls.setdefault(sig, (steps, result))
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                             "name": name, "content": result})
        if done:
            break

    # ---------- M2 预算耗尽兜底链 ----------
    if not submitted and not final:
        if last_draft_obj and (last_draft_obj["decision"] or last_draft_obj["actions"]):
            # 有历史 check_draft 草稿：白名单过滤后强制拼装交付
            obj = dict(last_draft_obj)
            wl_orgs = set(wl["orgs"])
            obj["owners"] = [o for o in obj["owners"] if org_hit(o, wl_orgs)]
            obj["actions"] = [a for a in obj["actions"] if not ghost_orgs_in(a, wl_orgs)]
            # V2：硬约束同步到兜底链——排序后只保留前 3 个
            if len(obj["owners"]) > 3:
                obj["owners"].sort(key=owner_sort_key_fn(material, wl["orgs"]))
                obj["owners"] = obj["owners"][:3]
                traj.append({"step": "forced", "owners_truncated_to": 3})
            # V1：not_stated 收敛 + 矛盾剔除（兜底不拒收，直接修正）
            dims, _bad = normalize_not_stated(obj["not_stated"])
            if obj["owners"] and "responsible_unit" in dims:
                dims.remove("responsible_unit")
            if actions_deadline_hits(obj["actions"], wl) and "deadline" in dims:
                dims.remove("deadline")
            obj["not_stated"] = dims
            final, aev = assemble_minutes(obj, kind=kind, material=material,
                                          wl_orgs=wl["orgs"])
            decision_fixed = decision_fixed or aev.get("decision_fixed", False)
            if final.strip():
                force_delivered = True
                structured_ok = True
                traj.append({"step": "forced", "action": "submit_minutes",
                             "reason": "budget_exhausted"})
        if not final:
            # W2-3：无成功草稿时，从截断残稿/正文按句子边界 salvage
            salvaged = salvage_text(salvage_candidates)
            if salvaged:
                final = salvaged.translate(_QUOTE_MAP)
                degraded = True
                traj.append({"step": "forced", "action": "salvage",
                             "reason": "budget_exhausted_no_draft",
                             "salvaged_chars": len(salvaged)})

    # ---------- 分类：truncation_loop > loop_exhausted > parse_fail > gate_violation > ok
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
            # v4 新增
            "kind": kind, "kind_source": kind_source,
            "meta_warns": meta_warns,
            "owners_blocked": owners_blocked,
            "ns_conflicts": ns_conflicts,
            "ns_unparseable": ns_unparseable,
            "decision_fixed": decision_fixed}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default="s3-eval-set-v2.jsonl")
    ap.add_argument("--origin", default="")
    ap.add_argument("--overwrite", action="store_true",
                    help="重跑已有非空产物的条目（默认跳过）")
    args = ap.parse_args()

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

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    print(f"开始 agent 评测 v4：{len(items)} 条")
    ok = skipped = 0
    for n, item in enumerate(items, 1):
        d = OUT_ROOT / item["id"]
        out_file = d / "output.md"
        if (not args.overwrite and out_file.exists()
                and out_file.read_text("utf-8").strip()):
            skipped += 1
            ok += 1
            print(f"[{n}/{len(items)}] {item['id']}  跳过（已有产物，--overwrite 可重跑）")
            continue
        t0 = time.time()
        try:
            res = run_item(item, kind_map)
        except Exception as exc:  # noqa: BLE001
            print(f"[{n}/{len(items)}] {item['id']} 异常 {exc!r}")
            continue
        d.mkdir(parents=True, exist_ok=True)
        (d / "trajectory.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "output.md").write_text(res["final"], encoding="utf-8")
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
            # v4 新增
            "kind": res["kind"],
            "kind_source": res["kind_source"],
            "warns": res["meta_warns"],
            "owners_blocked": res["owners_blocked"],
            "ns_conflicts": res["ns_conflicts"],
            "ns_unparseable": res["ns_unparseable"],
            "decision_fixed": res["decision_fixed"],
        }
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        if res["final"]:
            ok += 1
        print(f"[{n}/{len(items)}] {item['id']}  steps={res['steps']} checks={res['checks']} "
              f"chars={len(res['final'])} {meta['elapsed_s']}s run_class={res['run_class']}"
              f" kind={res['kind']}({res['kind_source']})"
              f"{' force' if res['force_delivered'] else ''}"
              f"{' degraded' if res['degraded'] else ''}"
              f"{' trunc=' + str(res['truncation_steps']) if res['truncation_steps'] else ''}"
              f"{' ns_conflict=' + str(res['ns_conflicts']) if res['ns_conflicts'] else ''}"
              f"{' owners_blocked=' + str(res['owners_blocked']) if res['owners_blocked'] else ''}"
              f"{' decision_fixed' if res['decision_fixed'] else ''}"
              f"{' gate=' + str(res['gate_blocked_count']) if res['gate_blocked_count'] else ''}")
    print(f"\n完成 {ok}/{len(items)}（跳过 {skipped}），产物在 {OUT_ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
