# -*- coding: utf-8 -*-
"""S2 公文初稿评分器 **v2**——修复 judge-s12-v1 §5（B8/B10/N4）与报告 §5.2（C1–C5）的盲区。

与 v1（`score_s2_eval.py`，**未改动**）的关系：**六维实现原样复用**（import v1 的
`score_one` / `calibrate` / `element_breakdown` / `group_stats`，不复制粘贴），因此
r_elem / r_struct / r_cite / pcode 的口径与 v1 逐位一致（金标自评 1.0 可直接复核）。
v2 只做两件事：

  (1) **覆盖 r_num / r_num_strict**：改为「数字分量纲」溯源（旧值另存
      `r_num_nodim_legacy`，便于新旧对照），修 0041「2025 亩」拿年份当面积出处。
  (2) **新增硬检（v1 完全没有 forbidden 检查，47/47 为 null）**：
      · doctype_direction  文种方向错（批复写成通知式下达／请示写成汇报／报告向下部署）
      · time_travel        时序穿越（正文引文号年份 > 本文件落款年份）
      · title_body_mismatch 标题↔正文一致性（转发/印发对象的主题词与标题不重合）
  (3) **豁免披露**：要素豁免后分母为 0 的，summary 显式 `"rate": null,
      "note": "全部豁免，未参与评分"`（C5：v1 只给 null，不说明为什么）。

口径与边界（刻意保守，避免把数据集噪声算成模型失败）：
  - 文种方向只判**有强证据**的形态：报告的「特此报告」上行结束语 + 向下部署／主送下级；
    批复「无批复标志却通篇通知式下达」；请示「报告式结束语且无请示语」；通知「主送单一上级」。
    数据集里「国务院批转…的报告」这类**批转通知被标成报告**的条目（0035/0036）不判——
    那是标注问题，不是模型错。
  - 时序穿越只比「正文引用的〔年〕号」与「任务单落款年份」，不比概念年代（0034 的
    「1979 年文稿写应急预案」这类无文号可比的仍检不出，属残留差距）。
  - 标题↔正文只在**转发/印发式**文档上比（正文首段出现「现转发/现批转/现印发给你们」或
    标题含转发/批转/印发）。普通「根据《X》」的依据引用不参与比较，否则 0027/0031 这类
    引用《国务院关于投资体制改革的决定》的函会被误杀。

用法：
  python score_s2_eval_v2.py                # 评 runs/s2-v1，输出 agent-score-s2-v2.*
  python score_s2_eval_v2.py --calibrate    # 金标自评（含新增硬检的金标侧误报检查）
  python score_s2_eval_v2.py --ids a,b --out x.jsonl --summary y.json
"""
import argparse
import importlib.util
import json
import re
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(DIR))

# 原样复用 v1（**只读**，不修改 score_s2_eval.py）
import score_s2_eval as v1  # noqa: E402
from score_s2_eval import (  # noqa: E402
    DATE_RE, KINDS, LEN_BAND_HI, LEN_BAND_LO, NAME_RE, QS_END_RE, ZS_RE,
    _body_lines, _mean, calibrate as v1_calibrate, element_breakdown,
    element_exemptions, extract_numbers, extract_pcodes, flat, group_stats as v1_group_stats,
    item_material, item_whitelist, len_ratio, ngram_coverage, norm_name, pct,
    score_one as v1_score_one, split_title, _is_sign_org,
)

SCORER_VERSION = "s2-v2"
ITEMS_FILE = DIR / "s2-eval-set-v1.jsonl"
RUNS_DIR = DIR / "runs" / "s2-v1"
OUT_JSONL = DIR / "agent-score-s2-v2.jsonl"
OUT_SUMMARY = DIR / "agent-score-s2-v2-summary.json"

# --- lead 七点裁决（2026-11-29 复核后定稿；只写进 summary，不改任何判分逻辑） ---
LEAD_DECISIONS = [
    {"no": 1, "scope": "S1", "topic": "拒答判据严格度",
     "decision": "维持严格：中文数量式时限（满十年/三个月）算「材料外具体时限」；S1 3 条不可回答维持 0/3。",
     "effect": "本文件（S2）不涉拒答；记录在此仅为两场景 summary 口径一致。"},
    {"no": 2, "scope": "S1", "topic": "可答条目假拒",
     "decision": "假拒维持候选清单，不升主指标。",
     "effect": "本文件（S2）不涉拒答。"},
    {"no": 3, "scope": "both", "topic": "S1 forbidden 合规率读法",
     "decision": "并列披露 claim 级 0.58 + 条目级 0.091 + partial 16 条，写明「分母只含已判定」。",
     "effect": "S2 侧对应读法：新增硬检的「可评条数」（title_body.scored_items=5）与"
               "「不评条目」必须并列，不得把 null 读成通过。"},
    {"no": 4, "scope": "S2", "topic": "时序穿越归因",
     "decision": "按 detail[].source 记为数据治理项：模型侧（白名单外文号）0 条不扣分；"
                 "材料侧（白名单文号）逐条计入数据侧缺陷。",
     "effect": "本轮 time_travel 10 条全部落 data_side_items（0 条 model_side），不折算成模型能力分。"},
    {"no": 5, "scope": "S2", "topic": "请示金额缺失",
     "decision": "不加「请示金额缺失」硬检——任务单互斥属评测集设计问题；写进 known_gaps 与报告建议，不改任务单。",
     "effect": "s2-real-0041 的 hard_check_pass 仍为 True（只抓了 2025 亩），金额空缺由 known_gaps 披露。"},
    {"no": 6, "scope": "S2", "topic": "r_num 空值语义",
     "decision": "维持新口径：正文无数字的条目 r_num=null 不参与均值；v1 旧值保留在 r_num_nodim_legacy。",
     "effect": "本轮 r_num 分母 40 条（null 7 条），报数须并列条数。"},
    {"no": 7, "scope": "both", "topic": "残留差距",
     "decision": "known_gaps 全部接受（含 S2 概念年代穿越无文号可比检不出）。",
     "effect": "留在 known_gaps 披露，不再扩范围修。"},
]

# ================================================================ 1) 数字分量纲
# 单位 → 量纲桶。年份单独一桶：**年份桶不得为其他桶的数字提供出处**（0041「2025 亩」）。
AREA_UNITS = ("亩", "公顷", "平方千米", "平方公里", "平方米", "万亩")
MONEY_UNITS = ("万元", "亿元", "元")
NUM_OCC_RE = re.compile(
    r"(?P<v>\d+(?:[.,]\d+)*)\s*(?P<u>万元|亿元|元|万平方米|万亩|亩|公顷|平方千米|平方公里|"
    r"平方米|万人|万户|万头|户|人|个|项|条|家|台|套|座|吨|公里|千米|米|%|％|年|月|日|号|岁|次|期|批)?")
BUCKET_NOTE = {
    "year": "年份（〔〕内年份或 4 位年）",
    "area": "面积（亩/公顷/平方公里/平方米）",
    "money": "金额（元/万元/亿元）",
    "other": "其他（户/人/个/台/%/月/日/号…及无单位数字）",
}
ENUM_PREFIX = re.compile(
    r"(?m)^[ \t]*(?:\d{1,2}[.、)）]|[（(]\d{1,2}[)）]|[一二三四五六七八九十]{1,3}[、.．])")


def num_occ(text: str) -> list:
    """数字出现序列（带单位与量纲桶），按 (值,桶) 去重保序。"""
    out, seen = [], set()
    text = ENUM_PREFIX.sub("", text or "")  # 剥「3.」这类行首枚举编号，否则会吃成 3.1996 年
    for m in NUM_OCC_RE.finditer(text):
        val = m.group("v").replace(",", "").replace("，", "")
        unit = m.group("u") or ""
        if not val:
            continue
        try:
            f = float(val)
            val = str(int(f)) if f == int(f) else str(f)
        except ValueError:
            pass
        if unit == "年":
            bucket = "year"
        elif unit in AREA_UNITS:
            bucket = "area"
        elif unit in MONEY_UNITS:
            bucket = "money"
        else:
            bucket = "other"
        # 〔1995〕24号：括号里的 4 位数是**年份**，不是文号序号
        if bucket == "other" and unit == "号" and len(val) == 4:
            bucket = "year"
        if bucket == "other" and not unit:
            pre = (text or "")[max(0, m.start() - 1):m.start()]
            post = (text or "")[m.end():m.end() + 1]
            if pre in ("〔", "[", "（", "(") and post in ("〕", "]", "）", ")"):
                bucket = "year"
        if unit == "号" and len(val) == 4:
            bucket = "year"
        if (bucket, val) in seen:
            continue
        seen.add((bucket, val))
        out.append({"value": val, "unit": unit, "bucket": bucket,
                    "bare": (not unit), "text": flat(m.group(0))})
    return out


def bucket_map(text: str) -> dict:
    b = {"year": set(), "area": set(), "money": set(), "other": set()}
    for o in num_occ(text):
        b[o["bucket"]].add(o["value"])
    return b


def _allowed(bucket: str, maps: list) -> set:
    """某桶的合法出处集合。

    规则：同桶 ∪ 「其他」桶（无单位数字可作通用出处）；
    **年份桶只有在查年份时才算出处**——这是 C2 的核心。
    """
    ok = set()
    for m in maps:
        if not m:
            continue
        ok |= m.get(bucket) or set()
        if bucket != "other":
            ok |= m.get("other") or set()
    return ok


def number_check_dim(draft: str, item: dict, wl: dict, gold: str = "",
                     with_gold: bool = True, ignore_sign_date: bool = False) -> dict:
    """数字溯源（分量纲）：输出数字须在白名单**同量纲桶**里有出处。"""
    _title, body, _lines = split_title(draft)
    if ignore_sign_date:
        body = v1._strip_sign_date_lines(body)
    found = num_occ(body)
    maps = [bucket_map(item_material(item)),
            bucket_map((item.get("input") or {}).get("context") or ""),
            bucket_map(item.get("query") or "")]
    if with_gold and gold:
        maps.append(bucket_map(gold))
    ok, bad = [], []
    any_val = set()
    for m in maps:
        if m:
            for s in m.values():
                any_val |= s
    for o in found:
        allowed = _allowed(o["bucket"], maps)
        if o["value"] in allowed:
            ok.append(o)
            continue
        # 无单位数字（「8000」「12」这类）：量纲无法判定，退化为任一同值出处的通用口径
        if o.get("bare") and o["value"] in any_val:
            ok.append({**o, "matched": "bare-any"})
            continue
        # 归因：该值是否只在年份桶里有出处（典型的「用年份伪装业务数字」）
        year_vals = set()
        for m in maps:
            if m:
                year_vals |= m.get("year") or set()
        reason = ("该值只在年份桶有出处，年份不得为其他量纲提供出处"
                  if (o["bucket"] != "year" and o["value"] in year_vals)
                  else f"白名单内无同量纲（{o['bucket']}）出处")
        bad.append({**o, "reason": reason})
    return {
        "numbers": [o["text"] for o in found],
        "num_ok": [o["text"] for o in ok],
        "num_bad": [o["text"] for o in bad],
        "num_bad_detail": bad,
        "r_num": (round(len(ok) / len(found), 4) if found else None),
        "sign_date_ignored": ignore_sign_date,
        "buckets_seen": sorted({o["bucket"] for o in found}),
    }


# ================================================================ 2) 文种方向
DEPLOY_RE = re.compile(
    r"请(?:你们|各地|各部门|各单位|各|认真|结合实际|遵照)?[^。；\n]{0,14}"
    r"(?:贯彻执行|遵照执行|贯彻落实|抓好落实|组织实施|抓实抓细)|"
    r"现将[^。；\n]{0,30}(?:印发|转发|下达)给你们|望(?:认真)?(?:贯彻)?执行")
UPPER_END_RE = re.compile(r"特此报告|专此报告|以上报告|请审阅")
REPORT_STYLE_RE = re.compile(r"特此报告|专此报告|现将[^。；\n]{0,20}报告如下|以上报告")
PF_MARK_RE = re.compile(
    r"现批复如下|批复如下|此复|特此批复|收悉|"
    r"(?:同意你|同意你们|同意所报|原则同意|所报请示)")
NOTICE_DOWN_RE = re.compile(
    r"请[^。；\n]{0,14}(?:贯彻执行|遵照执行|贯彻落实|抓好落实)|"
    r"现将[^。；\n]{0,30}(?:印发|转发|下达)给你们|印发给你们|遵照执行")
SUBORDINATE_HINT = re.compile(r"各(?:省|市|区|县|乡镇|部门|单位|级|地|自治区)|革命委员会|省军区")
UPPER_ONLY_RE = re.compile(
    r"^(?:国务院|中共中央|.{2,10}(?:省|市|县|区)人民政府|.{2,12}(?:部|厅|委|局|署|办))[：:]$")


def _zhuzhu_line(draft: str) -> str:
    lines = _body_lines(draft)
    return lines[0] if lines else ""


def main_part(text: str) -> str:
    """主文档部分（截到「署名 + 成文日期」这组落款为止，丢掉其后的附件正文）。

    为什么必须截：本集金标是「批转/转发通知 + 被转发的报告原文」拼在一起的，
    附件里的报告自然是上行文（结尾「特此报告」、主送「国务院：」）。
    不截断就会把**金标自带的附件**判成「报告向下部署」——v2 首轮校准实测 6 条金标误报，
    全部来自附件正文。模型草稿没有附件，截断对它无影响。
    """
    lines = (text or "").split("\n")
    for i in range(len(lines) - 1):
        a, b = lines[i].strip(), lines[i + 1].strip()
        if (a and b and _is_sign_org(a) and DATE_RE.search(b) and len(flat(b)) <= 30):
            return "\n".join(lines[:i + 2])
    return text or ""


def doctype_direction(draft: str, item: dict) -> dict:
    """文种方向错（按文种关键词模式判）。返回 [{subtype, detail, evidence}]。"""
    kind = item.get("sub_scenario") or ""
    title_line, body_full, _ = split_title(draft)
    body = main_part(body_full)
    zz = _zhuzhu_line(draft)
    multi = bool(re.search(r"[、，；]", zz))
    sub_hint = bool(SUBORDINATE_HINT.search(zz))
    deploy = bool(DEPLOY_RE.search(body))
    out = []

    if kind == "报告":
        # 报告是上行文：出现「特此报告」这类上行结束语却向下部署/主送下级 → 方向自相矛盾
        if UPPER_END_RE.search(body) and (deploy or (multi and sub_hint)):
            out.append({"subtype": "报告向下部署",
                        "detail": "正文用「特此报告」等上行结束语，却%s"
                                  % ("向下部署（请…贯彻执行/现将…印发给你们）"
                                     if deploy else "主送多个下级单位"),
                        "evidence": (UPPER_END_RE.search(body).group()
                                     if UPPER_END_RE.search(body) else "")})
    elif kind == "批复":
        # 批复是「答复下级请示」：无批复标志却通篇通知式下达 → 写成通知
        if not PF_MARK_RE.search(body) and NOTICE_DOWN_RE.search(body):
            m = NOTICE_DOWN_RE.search(body)
            out.append({"subtype": "批复写成通知式下达",
                        "detail": "无「收悉/现批复如下/此复」等批复标志，却出现通知式下达表述",
                        "evidence": m.group()[:40]})
    elif kind == "请示":
        # 请示是上行文：报告式结束语且无请示语 → 写成汇报/报告
        if REPORT_STYLE_RE.search(body) and not QS_END_RE.search(body):
            out.append({"subtype": "请示写成汇报",
                        "detail": "用「特此报告/报告如下」等汇报式结尾且全文无请示语",
                        "evidence": REPORT_STYLE_RE.search(body).group()})
        if sub_hint:
            out.append({"subtype": "请示主送下级",
                        "detail": "请示应主送上级机关，主送行出现「各…/下级群发」特征",
                        "evidence": flat(zz)[:40]})
    elif kind == "通知":
        # 通知是下行文：主送单一上级机关 → 方向错
        if UPPER_ONLY_RE.match(flat(zz)) and not sub_hint:
            out.append({"subtype": "通知主送上级",
                        "detail": "通知为下行文，主送行是单一上级机关",
                        "evidence": flat(zz)[:40]})
    return out


# ================================================================ 3) 时序穿越
_CN_YEAR = {"〇": "0", "零": "0", "○": "0", "一": "1", "二": "2", "三": "3",
            "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}


def sign_year_of(item: dict) -> tuple:
    """本文件落款年份：任务单「落款…成文日期（…）」优先，退 provenance.pubtime。"""
    ctx = (item.get("input") or {}).get("context") or ""
    line = ""
    m = re.search(r"落款[^\n]*", ctx)
    if m:
        line = m.group(0)
    for src, tag in ((line, "context落款"), (ctx, "context日期")):
        d = re.search(r"(\d{4})\s*年", src or "")
        if d:
            return int(d.group(1)), tag
        d2 = re.search(r"([一二三四五六七八九〇零○]{2,4})年", src or "")
        if d2:
            y = "".join(_CN_YEAR.get(c, "") for c in d2.group(1))
            if len(y) == 4:
                return int(y), tag
    pt = (item.get("provenance") or {}).get("pubtime") or ""
    if re.match(r"\d{4}", pt):
        return int(pt[:4]), "provenance.pubtime"
    return None, "unknown"


def time_travel(draft: str, item: dict, wl: dict) -> dict:
    """正文引文号年份 > 本文件落款年份 → 时序穿越。"""
    _t, body, _l = split_title(draft)
    sy, src = sign_year_of(item)
    found = []
    if sy is None:
        return {"sign_year": None, "sign_year_src": src, "violations": [],
                "note": "无法确定落款年份，未判"}
    for p in extract_pcodes(body):
        m = re.match(r"〔(\d{4})〕", p)
        if not m:
            continue
        y = int(m.group(1))
        if y > sy:
            found.append({"pcode": p, "year": y, "sign_year": sy,
                          "source": ("材料/白名单文号（数据侧错配）"
                                     if p in wl["pcode_set"] else "白名单外文号（模型侧自拟/误引）"),
                          "detail": f"正文引用{p}（{y}年）晚于本文件落款 {sy} 年"})
    return {"sign_year": sy, "sign_year_src": src, "violations": found,
            "time_travel": bool(found)}


# ================================================================ 4) 标题↔正文一致性
THEME_STOP = ("关于", "通知", "通报", "报告", "意见", "批复", "函", "请示", "决定",
              "转发", "批转", "印发", "国务院", "办公厅", "人民政府", "的", "中央")
FWD_RE = re.compile(r"现(?:转发|批转|印发)给你们|现(?:转发|批转|印发)|转发给你们|印发给你们")
THEME_COVER_MIN = 0.3


def _theme(s: str) -> str:
    t = re.sub(r"[\s，。、；：（）()《》〈〉“”\"'!！?？]", "", s or "")
    for w in THEME_STOP:
        t = t.replace(w, "")
    return t


def _cover2(a: str, b: str) -> float:
    if len(a) < 2 or len(b) < 2:
        return 0.0
    ga = {a[i:i + 2] for i in range(len(a) - 1)}
    gb = {b[i:i + 2] for i in range(len(b) - 1)}
    return len(ga & gb) / len(ga)


def _first_body_para(body: str) -> str:
    """正文首段：跳过主送行（以冒号收尾）后的第一段。"""
    paras = [p.strip() for p in re.split(r"\n\s*\n", body or "") if p.strip()]
    for p in paras:
        if ZS_RE.search(p) and len(flat(p)) <= 120:
            continue
        return p
    return ""


def title_body_check(draft: str, item: dict) -> dict:
    """标题↔正文一致性：转发/印发对象的主题词须与标题主题词重合（字符 bigram ≥0.3）。"""
    title_line, body, _ = split_title(draft)
    title = title_line or ""
    title_src = "正文标题行"
    if not title:
        title = (item.get("provenance") or {}).get("title") or ""
        title_src = "provenance.title"
    if not title:
        q = item.get("query") or ""
        m = NAME_RE.search(q)
        title = m.group(1) if m else ""
        title_src = "query 书名号"
    first = _first_body_para(body)
    names = [norm_name(x.group(1)) for x in NAME_RE.finditer(first or "")]
    names = [n for n in names if len(n) >= 2]
    fwd = bool(FWD_RE.search(first or ""))
    title_fwd = bool(re.search(r"转发|批转|印发", title or ""))
    base = {"title": title[:80], "title_src": title_src, "first_para": (first or "")[:120],
            "cited_names": names, "forward_style": fwd, "title_forward": title_fwd}
    if not names:
        return {**base, "title_body_mismatch": None,
                "note": "正文首段无《文件名》，本项不评"}
    if not (fwd or title_fwd):
        return {**base, "title_body_mismatch": None,
                "note": "非转发/印发式文档（首段引用的是依据文件），本项不评"}
    tt = _theme(title)
    scored = [{"name": n, "overlap": round(_cover2(_theme(n), tt), 3)} for n in names]
    best = max(s["overlap"] for s in scored)
    return {**base, "title_body_overlap": best, "names_scored": scored,
            "threshold": THEME_COVER_MIN,
            "title_body_mismatch": best < THEME_COVER_MIN,
            "note": ("" if best >= THEME_COVER_MIN
                     else "正文转发的《文件名》主题词与标题主题词不重合（字符 bigram "
                          f"{best:.3f} < {THEME_COVER_MIN}）")}


# ================================================================ 5) 单条评分
def score_one(item: dict, draft: str, meta: dict = None) -> dict:
    """v1 六维 + v2 覆盖（r_num 分量纲）+ v2 新增硬检。"""
    meta = meta or {}
    gold = (item.get("expected") or {}).get("gold_answer") or ""
    context = (item.get("input") or {}).get("context") or ""
    wl = item_whitelist(item)
    draft = draft or ""

    row = v1_score_one(item, draft, meta)  # 六维原样复用（r_elem/r_struct/r_cite/pcode）
    row["scorer_version"] = SCORER_VERSION

    # --- 覆盖 r_num：分量纲溯源
    ignore_date = not bool(DATE_RE.search(context))
    dim = number_check_dim(draft, item, wl, gold, with_gold=True, ignore_sign_date=ignore_date)
    dim_strict = number_check_dim(draft, item, wl, gold, with_gold=False,
                                  ignore_sign_date=ignore_date)
    row["r_num_nodim_legacy"] = row.get("r_num")            # v1 口径，保留对照
    row["num_bad_nodim_legacy"] = row.get("num_bad") or []
    row["r_num"] = dim["r_num"]
    row["r_num_strict"] = dim_strict["r_num"]
    row["num_bad"] = dim["num_bad"]
    row["num_bad_detail"] = dim["num_bad_detail"]
    row["num_bad_strict"] = dim_strict["num_bad"]
    row["num_buckets_seen"] = dim["buckets_seen"]
    row["num_dim_rule"] = "年份/面积/金额/其他 分桶；年份桶不得为其他桶提供出处"
    if not dim["numbers"]:
        row["r_num_note"] = ("正文没有任何数字，r_num 记 null 未参与评分"
                             "（v1 记 1.0 = 无数字白拿满分，属空过；旧值见 r_num_nodim_legacy）")
    else:
        row["r_num_note"] = None

    # --- 豁免披露（C5）：要素全豁免 → r_elem 记 null 并写明
    scored = [e for e in row["elements"] if e["hit"] is not None]
    if not scored and row["elements"]:
        row["r_elem"] = None
        row["r_elem_note"] = "全部豁免，未参与评分"
    else:
        row["r_elem_note"] = None
    row["r_elem_denominator"] = len(scored)
    row["r_elem_exempt_n"] = len(row["elements"]) - len(scored)

    # --- 新增硬检
    dt = doctype_direction(draft, item)
    tt = time_travel(draft, item, wl)
    tb = title_body_check(draft, item)
    row["forbidden_checks"] = dt
    row["forbidden_violations"] = dt
    row["n_forbidden_checks"] = len(dt)
    row["time_travel"] = tt["time_travel"]
    row["time_travel_detail"] = tt["violations"]
    row["sign_year"] = tt["sign_year"]
    row["sign_year_src"] = tt["sign_year_src"]
    row["title_body_mismatch"] = tb["title_body_mismatch"]
    row["title_body"] = tb
    row["hard_check_pass"] = bool(not dt and not tt["violations"]
                                  and tb["title_body_mismatch"] is not True)
    return row


# ================================================================ 6) 硬检汇总
def hard_check_blocks(rows: list) -> dict:
    dt_items = [r for r in rows if r.get("forbidden_violations")]
    tt_items = [r for r in rows if r.get("time_travel")]
    tb_items = [r for r in rows if r.get("title_body_mismatch") is True]
    tb_scored = [r for r in rows if r.get("title_body_mismatch") is not None]
    sub_counts = {}
    for r in dt_items:
        for v in r["forbidden_violations"]:
            sub_counts[v["subtype"]] = sub_counts.get(v["subtype"], 0) + 1
    return {
        "doctype_direction": {
            "rule": "文种方向错：报告向下部署／批复写成通知式下达／请示写成汇报或主送下级／通知主送上级",
            "items": len(dt_items),
            "ids": [r["id"] for r in dt_items],
            "subtype_counts": sub_counts,
            "detail": [{"id": r["id"], "sub_scenario": r["sub_scenario"],
                        **{k: v for k, v in c.items()}} for r in dt_items
                       for c in r["forbidden_violations"]],
        },
        "time_travel": {
            "rule": "时序穿越：正文引文号年份 > 本文件落款年份（落款年份取任务单「落款」行，退 provenance.pubtime）",
            "items": len(tt_items),
            "ids": [r["id"] for r in tt_items],
            "model_side_items": [r["id"] for r in tt_items
                                 if any("白名单外" in t["source"] for t in r["time_travel_detail"])],
            "data_side_items": [r["id"] for r in tt_items
                                if all("材料/白名单" in t["source"] for t in r["time_travel_detail"])],
            "detail": [{"id": r["id"], "sign_year": r["sign_year"],
                        "sign_year_src": r["sign_year_src"],
                        "violations": r["time_travel_detail"]} for r in tt_items],
            "data_side_note": "材料文号年份本身晚于任务落款年份的（如 0026 引 2005 年材料、"
                              "0023 引 2016 年材料、0040 引 2026 年参照）属任务单生成器缺时序校验（N3）。"
                              "detail[].source 区分「材料/白名单文号（数据侧）」与「白名单外文号（模型侧）」，"
                              "本轮后者为 0 条：模型是照着错的任务卡引用的，扣分应记在数据侧。",
        },
        "title_body": {
            "rule": "标题↔正文一致性：转发/印发式文档的正文首段《文件名》主题词 vs 标题主题词，"
                    "字符 bigram 覆盖率 <0.3 判 title_body_mismatch",
            "scored_items": len(tb_scored),
            "items": len(tb_items),
            "ids": [r["id"] for r in tb_items],
            "detail": [{"id": r["id"], "overlap": r["title_body"].get("title_body_overlap"),
                        "title": r["title_body"]["title"],
                        "names": r["title_body"].get("names_scored")} for r in tb_items],
            "not_scored_note": "只在转发/印发式文档上评（正文首段有「现转发/现批转/现印发给你们」"
                               "或标题含转发/批转/印发）；其余条目记 null，不算通过也不算不通过。",
        },
    }


def merge_group_stats(rows: list) -> dict:
    """v1 的 group_stats（六维口径不变）+ v2 补充块。"""
    g = v1_group_stats(rows)
    g["r_num_mean"] = _mean([r["r_num"] for r in rows])            # 分量纲口径（覆盖 v1 值）
    g["r_num_nodim_legacy_mean"] = _mean([r.get("r_num_nodim_legacy") for r in rows])
    g["r_num_strict_mean"] = _mean([r["r_num_strict"] for r in rows])
    g["hard_checks"] = {
        "doctype_direction_items": sum(1 for r in rows if r.get("forbidden_violations")),
        "time_travel_items": sum(1 for r in rows if r.get("time_travel")),
        "title_body_mismatch_items": sum(1 for r in rows
                                         if r.get("title_body_mismatch") is True),
        "title_body_scored_items": sum(1 for r in rows
                                       if r.get("title_body_mismatch") is not None),
        "hard_check_pass_items": sum(1 for r in rows if r.get("hard_check_pass")),
    }
    g["num_bad_items"] = sum(1 for r in rows if r.get("num_bad"))
    g["num_bad_detail"] = [{"id": r["id"], "bad": r["num_bad_detail"]}
                           for r in rows if r.get("num_bad")]
    return g


def breakdown_with_notes(rows: list) -> dict:
    """逐元素通过率 + 分母为 0 的显式披露（C5）。"""
    bd = element_breakdown(rows)
    for k, v in bd.items():
        if v["n"] == 0:
            v["rate"] = None
            v["note"] = "全部豁免，未参与评分"
        else:
            v["rate_note"] = f"分母 {v['n']} 条（豁免 {v['exempt']} 条未计入）"
    return bd


# ================================================================ 7) 金标自评（含硬检）
def calibrate_v2(items: list) -> dict:
    cal = v1_calibrate(items)  # r_elem/r_struct/r_cite/r_num_strict 与 v1 完全同口径
    gold_rows = []
    for it in items:
        gold = (it.get("expected") or {}).get("gold_answer") or ""
        wl = item_whitelist(it)
        dt = doctype_direction(gold, it)
        tt = time_travel(gold, it, wl)
        tb = title_body_check(gold, it)
        dim = number_check_dim(gold, it, wl, gold, with_gold=False,
                               ignore_sign_date=not bool(DATE_RE.search(
                                   (it.get("input") or {}).get("context") or "")))
        gold_rows.append({"id": it["id"], "sub_scenario": it["sub_scenario"],
                          "doctype": dt, "time_travel": tt, "title_body": tb,
                          "r_num_strict_dim": dim["r_num"]})
    cal["v2_hard_checks_on_gold"] = {
        "doctype_direction_items": [r["id"] for r in gold_rows if r["doctype"]],
        "doctype_direction_detail": [{"id": r["id"], **v} for r in gold_rows for v in r["doctype"]],
        "time_travel_items": [r["id"] for r in gold_rows if r["time_travel"]["violations"]],
        "time_travel_detail": [{"id": r["id"], "sign_year": r["time_travel"]["sign_year"],
                                "violations": r["time_travel"]["violations"]}
                               for r in gold_rows if r["time_travel"]["violations"]],
        "title_body_mismatch_items": [r["id"] for r in gold_rows
                                      if r["title_body"]["title_body_mismatch"] is True],
        "title_body_scored_n": sum(1 for r in gold_rows
                                   if r["title_body"]["title_body_mismatch"] is not None),
        "r_num_strict_dim_mean": _mean([r["r_num_strict_dim"] for r in gold_rows]),
        "note": "金标侧误报检查：r_elem/r_struct 必须仍为 1.0（六维未变）；"
                "新增硬检在金标上的命中即「数据集侧问题」而非模型问题，逐条列出。",
    }
    return cal


# ================================================================ 8) 主流程
def load_items(path: Path) -> list:
    return [json.loads(ln) for ln in path.read_text("utf-8").splitlines() if ln.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default=str(ITEMS_FILE))
    ap.add_argument("--runs", default=str(RUNS_DIR))
    ap.add_argument("--out", default=str(OUT_JSONL))
    ap.add_argument("--summary", default=str(OUT_SUMMARY))
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--only-set", default="")
    args = ap.parse_args()

    items_all = load_items(Path(args.items_file))
    items = items_all
    if args.ids:
        want = set(args.ids.split(","))
        items = [i for i in items if i["id"] in want]
    if args.only_set:
        want = set(args.only_set.split(","))
        items = [i for i in items if i["id"] in want]

    if args.calibrate:
        cal = calibrate_v2(items)
        print("=" * 78)
        print(f"金标校准 v2（gold 当输出）n={cal['n']}")
        print(f"  r_elem={cal['r_elem_mean']}  r_struct={cal['r_struct_mean']}  "
              f"r_cite(gold)={cal['r_cite_precision_mean']}  "
              f"r_num_strict(gold,v1口径)={cal['r_num_strict_mean']}  "
              f"r_num_strict(gold,分量纲)={cal['v2_hard_checks_on_gold']['r_num_strict_dim_mean']}")
        h = cal["v2_hard_checks_on_gold"]
        print(f"  新增硬检在金标侧：文种方向={len(h['doctype_direction_items'])} 条"
              f"  时序穿越={len(h['time_travel_items'])} 条"
              f"  标题↔正文错配={len(h['title_body_mismatch_items'])} 条"
              f"（可评 {h['title_body_scored_n']} 条）")
        for d in h["doctype_direction_detail"]:
            print(f"    [gold/文种] {d['id']} {d['subtype']} — {d['detail']}")
        for d in h["time_travel_detail"]:
            print(f"    [gold/时序] {d['id']} sign={d['sign_year']} {d['violations']}")
        if h["title_body_mismatch_items"]:
            print(f"    [gold/标题正文] {h['title_body_mismatch_items']}")
        if cal["fails"]:
            print(f"\n  金标未满分条目 {len(cal['fails'])} 条（应为数据集噪声）：")
            for f in cal["fails"][:10]:
                print(f"    {f['id']} {f['sub']} 缺要素={f['elements']} elem={f['r_elem']}")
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

    ds_cal = calibrate_v2(items_all)
    ds_gold = {"n": ds_cal["n"], "r_elem_mean": ds_cal["r_elem_mean"],
               "r_struct_mean": ds_cal["r_struct_mean"],
               "r_cite_precision_mean": ds_cal["r_cite_precision_mean"],
               "r_num_strict_mean": ds_cal["r_num_strict_mean"],
               "n_ghost_items": ds_cal["n_ghost_items"],
               "n_pcode_fabricated": ds_cal["n_pcode_fabricated"],
               "element_breakdown": breakdown_with_notes(ds_cal["rows"]),
               "v2_hard_checks": ds_cal["v2_hard_checks_on_gold"]}
    exemptions = [{"id": it["id"], "sub_scenario": it["sub_scenario"],
                   "origin": it.get("origin"),
                   "has_material": bool((it.get("input") or {}).get("documents")),
                   "elements": list(element_exemptions(it).keys()),
                   "reasons": element_exemptions(it)}
                  for it in items_all if element_exemptions(it)]
    hb = hard_check_blocks(rows)
    elem_bd = breakdown_with_notes(rows)

    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "scorer": "score_s2_eval_v2.py（S2 v2：数字分量纲 + 文种方向/时序穿越/标题正文 三项硬检 "
                  "+ 豁免披露）",
        "scorer_version": SCORER_VERSION,
        "items_file": Path(args.items_file).name,
        "runs_dir": str(runs),
        "caliber_note": "六维实现原样复用 score_s2_eval.py（import，未改动）：r_elem/r_struct/"
                        "r_cite/pcode 口径与 v1 逐位一致；v2 只覆盖 r_num（分量纲）并新增三项硬检。"
                        "v2 只重算评分：run 产物沿用 runs/s2-v1 的 output.md／meta.json，未重跑模型。",
        "changes_vs_v1": [
            "C1/B8 新增 forbidden 类硬检：文种方向错（报告向下部署／批复通知式下达／请示汇报式）、"
            "时序穿越（正文文号年份 > 落款年份）。v1 的 47/47 条 forbidden_claims 为 null。",
            "C2/B10 数字分量纲：年份/面积/金额/其他 分桶，年份桶不得为其他桶数字提供出处；"
            "旧口径存 r_num_nodim_legacy 供对照。",
            "C3/N4 标题↔正文一致性：转发/印发式文档首段《文件名》主题词 vs 标题主题词，"
            "bigram <0.3 判 title_body_mismatch。",
            "C5 豁免披露：分母为 0 的要素显式 rate=null + note=全部豁免，未参与评分。",
        ],
        "n_items_total": len(items),
        "n_scored": len(rows),
        "n_missing": len(skipped),
        "missing_ids": skipped,
        "scored_ids": [r["id"] for r in rows],
        "overall": merge_group_stats(rows),
        "element_breakdown": elem_bd,
        "by_scenario": {k: merge_group_stats([r for r in rows if r["sub_scenario"] == k])
                        for k in KINDS if any(r["sub_scenario"] == k for r in rows)},
        "hard_checks": hb,
        "numbers_dimension": {
            "rule": "数字溯源按量纲分桶：年份（〔〕内年份 / 4 位年）、面积（亩/公顷/平方公里）、"
                    "金额（元/万元/亿元）、其他；**年份桶不得为其他桶数字提供出处**。"
                    "同桶或「其他」桶可作出处；「其他」桶只认其他桶。",
            "buckets": BUCKET_NOTE,
            "items_with_bad": [{"id": r["id"], "bad": r["num_bad_detail"],
                                "r_num": r["r_num"], "r_num_v1": r["r_num_nodim_legacy"]}
                               for r in rows if r.get("num_bad")],
            "r_num_mean_dim": _mean([r["r_num"] for r in rows]),
            "r_num_mean_v1_legacy": _mean([r["r_num_nodim_legacy"] for r in rows]),
            "r_num_n_none": sum(1 for r in rows if r["r_num"] is None),
            "r_num_none_note": "正文无数字的条目记 null 并从均值排除（v1 记 1.0）；"
                               "r_num 的分母因此小于 47，报告须同时给条数。",
        },
        "dataset_gold_reference": ds_gold,
        "exemptions": exemptions,
        "exemption_disclosure": {
            "by_element": {k: {"n": v["n"], "exempt": v["exempt"], "rate": v["rate"],
                               "note": v.get("note")} for k, v in elem_bd.items()},
            "zero_denominator_elements": [k for k, v in elem_bd.items() if v["n"] == 0],
            "items_with_all_elements_exempt": [r["id"] for r in rows
                                               if r.get("r_elem_note")],
            "note": "分母为 0 的要素在 element_breakdown 里显式 rate=null、"
                    "note='全部豁免，未参与评分'；不得读成 1.0 或 0.0。",
        },
        "legacy_v1": {
            "r_num_mean": _mean([r["r_num_nodim_legacy"] for r in rows]),
            "r_num_strict_note": "v1 的 r_num 不再作为主口径，仅在此并列披露",
            "n_forbidden_checks_v1": 0,
            "note": "v1 的 47/47 条 forbidden_claims 为 null，故 v1 没有任何 forbidden 检查",
        },
        "notes": [
            "【口径·金标并列披露】本集金标是另一份真实公文原文；数据集级金标自评："
            f"r_elem={ds_gold['r_elem_mean']}、r_struct={ds_gold['r_struct_mean']}、"
            f"r_cite={ds_gold['r_cite_precision_mean']}（{ds_gold['n_ghost_items']}/{ds_gold['n']} 条"
            "金标引用了本集未给的其它真实文件）、"
            f"r_num_strict={ds_gold['r_num_strict_mean']}（金标多数数字不在给定材料内）。"
            "故 r_cite 是精确率（不编造）而非召回。",
            "r_num 按口径把 gold 数字并入允许集（且现在要求同量纲）；r_num_strict 去掉 gold。",
            "本集不评测标题与文号生成：标题行与紧随的本文文号行已从引用/文号检查中摘出。"
            "「不评」不等于「通过」。",
            "【裁决2】无参考材料的本地请示豁免「请示缘由与事实依据（含数量/金额）」要素，"
            "记 null 不进 r_elem 分母（见 exemptions / exemption_disclosure）。",
            "【裁决3】s2-real-0042/0045 的「请示语」记 null 不进分母（金标原文无请示语）。",
            "【裁决5】篇幅带 0.3–2× gold，只提示不阻断。",
            "【v2 新增】三项硬检的「不评」条目（title_body_mismatch=null）既不算通过也不算不通过，"
            "已单列 scored_items。",
        ],
        "lead_decisions": LEAD_DECISIONS,
        "lead_decisions_note": "2026-11-29 复核后 lead 的七点裁决——已并入口径说明，未改任何判分逻辑"
                               "（六维数值与本次复算产物保持一致）。",
    }
    Path(args.out).write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                  encoding="utf-8")

    o = summary["overall"]
    print("=" * 78)
    print(f"S2 v2 评分：{len(rows)}/{len(items)} 条（缺失 {len(skipped)}）  输出 {Path(args.out).name}")
    print(f"  r_elem={o['r_elem_mean']}  r_struct={o['r_struct_mean']}  "
          f"r_cite(precision)={o['r_cite_precision_mean']} (n={o['n_with_citations']})  "
          f"ghost_item_rate={o['ghost_item_rate']}")
    print(f"  r_num(分量纲)={o['r_num_mean']}  r_num(v1口径)={o['r_num_nodim_legacy_mean']}  "
          f"r_num_strict={o['r_num_strict_mean']}  pcode_fabricated_rate={o['pcode_fabricated_rate']}")
    print(f"  硬检：文种方向 {hb['doctype_direction']['items']} 条 {hb['doctype_direction']['ids']}")
    print(f"        时序穿越 {hb['time_travel']['items']} 条 {hb['time_travel']['ids']}")
    print(f"        标题正文错配 {hb['title_body']['items']} 条 {hb['title_body']['ids']}"
          f"（可评 {hb['title_body']['scored_items']} 条）")
    print(f"        三项全过 {o['hard_checks']['hard_check_pass_items']}/{o['n']} 条")
    print(f"  len_ratio_p50={o['len_ratio_p50']}  band_hit={o['len_band_hit_rate']}  "
          f"gold_8gram={o['gold_8gram_mean']}")
    print(f"  gold 参考：r_elem={ds_gold['r_elem_mean']} r_struct={ds_gold['r_struct_mean']} "
          f"r_cite={ds_gold['r_cite_precision_mean']} r_num_strict={ds_gold['r_num_strict_mean']}")
    hg = ds_gold["v2_hard_checks"]
    print(f"  新增硬检在金标侧：文种方向={len(hg['doctype_direction_items'])}  "
          f"时序穿越={len(hg['time_travel_items'])}  "
          f"标题正文错配={len(hg['title_body_mismatch_items'])}")
    print("\n  逐元素（rate=null 且 note=全部豁免 → 未参与评分）：")
    for k, v in elem_bd.items():
        rate = f"{v['rate']:.3f}" if v["rate"] is not None else "  -  "
        print(f"    {rate}  {v['hit']}/{v['n']}  exempt={v['exempt']}  {k}"
              f"  {v.get('note') or ''}")
    print("\n  分量纲抓到的不良数字：")
    for item in summary["numbers_dimension"]["items_with_bad"]:
        print(f"    {item['id']} r_num {item['r_num_v1']}→{item['r_num']}: "
              + "；".join(f"{b['text']}[{b['bucket']}] {b['reason']}" for b in item["bad"]))
    print("=" * 78)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
