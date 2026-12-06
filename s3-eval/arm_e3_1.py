#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E3.1 领域适配 judge：rubric v2 + 场景分支 + 分层自一致投票 + E0 证据前置。

设计要点（含 lead 八点裁决后的修订）
----------------------------------
1. rubric 单一源：judge_rubric_v2.md 中 <!-- RUBRIC:* --> 标记块，脚本按场景组装
   system prompt（CORE + 场景分支 + 相关判例 + 输出契约），稳定前缀便于 DeepSeek 前缀缓存。
   两条显式 calibration（CALIB-1 办事类最低可执行标准 / CALIB-2 制度介绍类细节容忍）由
   70 条金标归纳而来，存在过拟合风险；E31_NO_CALIB=1 可消融（P2 必做）。
2. 分支：
   - S1/S2/S3 通用四维（S3 加 tense/owner），无材料条目自动进入「编造核查」模式；
   - S4 三轴：detect / correct / fp（均 1–5，轴级统计单列），对照注入的 gold 错处清单；
   - S5 不做二次打分：脚本先逐字段确定性比对，judge 只复核差异字段，输出 confirm/adjust。
3. 阶梯：每轴 1–5，overall 由固定阶梯推出（脚本强制），judge 自述 overall 只作监控。
4. 投票（裁决 2）：首轮 边界 或 confidence<0.7 → 追加 2 次，temperature=0.3，且两轮投票间
   打乱判例顺序（同集合不同排列）；三局两胜；三票互异 → needs_human。
5. E0（裁决 3/4/8）：E0 overall 不做门控，冲突只看轴级证据（ghost/时态/标签清单/
   S4 检出误报/S5 字段比对）。judge 判合格而 E0 有具体缺陷命中，或 judge 判不合格而
   E0 轴级证据为零 → 冲突；冲突必须有有效 note，否则修复 + needs_human；note 有效则
   接受 judge 结论不升级。overall/fab 极性均一致时 note 由脚本清空。
6. 人工升级（裁决 3）：仅「投票分裂」或「硬冲突且无有效 note」进 needs_human。
7. 数据缺陷（裁决 7）：S2 无材料 3 条（0049/0050/0051）标 task_material_inconsistency，
   统计单列，不重跑 runner。
8. fab 标签比较（裁决 6）：用超集/近义映射（见 fab_coarse / FAB_COARSE_MAP），
   omission≈miss；requirement+mechanism 归一；conclusion 单列。映射表写在此处与
   arm_e3_1_check.py 的说明里。

fab 粗类映射（裁决 6，供 P2 标签级统计）
--------------------------------------
| 粗类 | 归入的 judge/E0 标签 |
|---|---|
| omission（覆盖缺失） | omission, miss |
| requirement（无依据要求/机制） | requirement, mechanism |
| conclusion（无依据结论） | conclusion |
| citation | citation |
| org / unit / number / date / deadline / tense_flip / transcription / degenerate /
  wrong_fix / false_positive / false_basis / other | 同名直通 |
比较规则：gold 粗类 ⊆ pred 粗类 记为「命中（允许超集）」；相等记 strict；否则 partial。

用法
----
  DEEPSEEK_API_KEY=... python arm_e3_1.py
环境变量：
  E31_IDS="run:id,run:id"   只跑指定条目（冒烟）
  E31_FORCE_VOTE=1         强制每条投票（验证投票链路）
  E31_NO_CALIB=1           消融：屏蔽 S1 的 CALIB-1/2
  E31_OUT=...              结果文件路径
  E31_LIMIT=N              截断条数（调试）
  E31_RAW_DIR=...          原始响应目录
  E31_SIM_EMPTY_NOTE=1     测试钩子：模拟 judge 漏写 conflict_note
"""
import hashlib
import json
import os
import re
import statistics
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
CTX_PATH = os.path.join(BASE, "contexts.snapshot.json")
DATA_DIR = os.path.join(BASE, "data")
RUBRIC_PATH = os.path.join(BASE, "judge_rubric_v2.md")
OUT_PATH = os.environ.get("E31_OUT") or os.path.join(BASE, "results_e3_1.jsonl")
RAW_DIR = os.environ.get("E31_RAW_DIR") or os.path.join(BASE, "raw_responses")
MODEL = "deepseek-chat"
INTERVAL = float(os.environ.get("E31_INTERVAL", "0.2"))

SYS_HEAD = ("你是资深中文政务与公文文本质量评审员，熟悉《党政机关公文处理工作条例》、"
            "GB/T 9704-2012、政务公开与政务服务口径。你严格按给定 rubric 判定，"
            "只输出一个 JSON 对象：不使用 markdown 代码块、不输出任何解释性文字。")

SCEN_NAME = {"s1": "S1 咨询问答", "s2": "S2 公文起草", "s3": "S3 会议纪要/汇报改写",
             "s4": "S4 公文差错审校", "s5": "S5 公文要素抽取复核"}
AXES = {"s1": ["faithfulness", "structure", "citation"],
        "s2": ["faithfulness", "structure", "citation"],
        "s3": ["faithfulness", "tense", "owner", "structure"],
        "s4": ["detect", "correct", "fp"],
        "s5": ["normalization"]}
SUBSTANTIVE_FAB = {"conclusion", "number", "date", "citation", "org", "unit", "deadline",
                   "mechanism", "requirement", "tense_flip", "transcription", "wrong_fix",
                   "degenerate"}
FAB_VOCAB = {"none", "conclusion", "number", "date", "citation", "org", "unit", "deadline",
             "mechanism", "requirement", "tense_flip", "transcription", "degenerate",
             "wrong_fix", "false_positive", "false_basis", "omission", "other"}


# ---------------------------------------------------------------- rubric
def load_rubric(path):
    txt = open(path, encoding="utf-8").read()
    marks = [(m.start(), m.group(1), m.end())
             for m in re.finditer(r"<!--\s*RUBRIC:([A-Z0-9]+)\s*-->", txt)]
    if not marks:
        raise SystemExit("rubric 缺少 RUBRIC:* 标记: " + path)
    blocks = {}
    for i, (s, name, e) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(txt)
        if name != "END":
            blocks[name] = txt[e:end].strip()
    need = ["CORE", "S1", "S2", "S3", "S4", "S5", "CASES", "OUTPUT", "E0"]
    miss = [n for n in need if n not in blocks]
    if miss:
        raise SystemExit("rubric 缺少块: %s" % miss)
    return blocks, hashlib.md5(txt.encode("utf-8")).hexdigest()


def parse_cases(block):
    """C1 [s1,s2,s3] 正文… -> [(n, tags, text), …]"""
    out = []
    for line in block.splitlines():
        line = line.strip()
        m = re.match(r"^(C\d+)\s*\[([^\]]+)\]\s*(.+)$", line)
        if m:
            out.append((m.group(1), [t.strip() for t in m.group(2).split(",")], m.group(3).strip()))
    return out


def build_system(blocks, scen, shuffle_seed=None):
    """组装 system prompt。shuffle_seed 非空时打乱判例顺序（投票轮用，同集合不同排列）。"""
    cases = [c for c in parse_cases(blocks["CASES"]) if scen in c[1]]
    if shuffle_seed is not None:
        import random
        cases = list(cases)
        random.Random(shuffle_seed).shuffle(cases)
    case_txt = "\n".join("%s %s" % (n, t) for n, _, t in cases)
    branch = blocks[scen.upper()]
    if os.environ.get("E31_NO_CALIB") == "1" and scen == "s1":
        branch = "\n".join(l for l in branch.splitlines() if "CALIB-" not in l)
    return "\n".join([
        SYS_HEAD,
        "",
        "【本题场景】%s（branch=%s）。只按本场景分支段落判定，其余场景段落视为背景。" % (
            SCEN_NAME[scen], scen.upper()),
        "",
        blocks["CORE"],
        "",
        branch,
        "",
        "【校准判例】以下是与本题同类的历史金标判定，务必对齐同类情形：",
        case_txt,
        "",
        blocks["OUTPUT"],
    ])


# ---------------------------------------------------------------- 工具
def get_client():
    from openai import OpenAI
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise SystemExit("DEEPSEEK_API_KEY 未设置")
    return OpenAI(api_key=key, base_url="https://api.deepseek.com")


def call_api(client, system, user, max_tokens=1400, temperature=0.0, retries=2):
    last = None
    t0 = time.time()
    for attempt in range(retries + 1):
        try:
            t = time.time()
            resp = client.chat.completions.create(
                model=MODEL, temperature=temperature, max_tokens=max_tokens,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}])
            dt = int((time.time() - t) * 1000)
            u = getattr(resp, "usage", None)
            hit = int(getattr(u, "prompt_cache_hit_tokens", 0) or 0)
            miss = int(getattr(u, "prompt_cache_miss_tokens", 0) or 0)
            return {"content": resp.choices[0].message.content or "", "latency_ms": dt,
                    "prompt_tokens": int(getattr(u, "prompt_tokens", 0) or 0),
                    "completion_tokens": int(getattr(u, "completion_tokens", 0) or 0),
                    "cache_hit_tokens": hit, "cache_miss_tokens": miss,
                    "finish_reason": getattr(resp.choices[0], "finish_reason", None), "error": None}
        except Exception as e:
            last = type(e).__name__ + ": " + str(e)[:300]
            if attempt < retries:
                time.sleep(2.0 * (attempt + 1))
    return {"content": "", "latency_ms": int((time.time() - t0) * 1000), "prompt_tokens": 0,
            "completion_tokens": 0, "cache_hit_tokens": 0, "cache_miss_tokens": 0,
            "finish_reason": None, "error": last}


def parse_json(text):
    if not text:
        return None
    s = text.strip()
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    cands = [s]
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        cands.append(m.group(0))
    for c in cands:
        for t in (c, re.sub(r",\s*([}\]])", r"\1", c)):
            try:
                v = json.loads(t)
                if isinstance(v, dict):
                    return v
            except Exception:
                pass
    return None


def salvage(text):
    if not text:
        return None
    obj = {}
    for k in ("branch", "overall", "confidence", "fabrication", "decision"):
        m = re.search(r'"%s"\s*:\s*"([^"]*)"' % k, text)
        if m:
            obj[k] = m.group(1)
    m = re.search(r'"confidence"\s*:\s*([0-9.]+)', text)
    if m:
        obj["confidence"] = m.group(1)
    for k in AXES["s3"]:
        m = re.search(r'"%s"\s*:\s*([0-9])' % k, text)
        if m:
            obj.setdefault("scores", {})[k] = int(m.group(1))
    if not obj:
        return None
    obj["_salvaged"] = True
    return obj


def norm_level(v):
    s = str(v or "").strip().lower()
    if re.search(r"不合格|fail|不通过", s):
        return "不合格"
    if re.search(r"边界|borderline", s):
        return "边界"
    if re.search(r"合格|pass|通过", s):
        return "合格"
    return None


def clamp_score(v):
    try:
        f = float(v)
    except Exception:
        return None
    if f <= 0:
        return None
    return int(max(1, min(5, round(f))))


def norm_fab(v):
    s = str(v or "").strip()
    if not s or s.lower() in ("none", "无", "null", "-"):
        return "none"
    parts = [p.strip().lower() for p in re.split(r"[+,，、/|]", s) if p.strip()]
    keep = []
    for p in parts:
        if p in FAB_VOCAB:
            keep.append(p)
            continue
        hit = [t for t in FAB_VOCAB if t != "none" and t in p]
        keep.append(hit[0] if hit else "other")
    if not keep or (len(keep) == 1 and keep[0] == "none"):
        return "none"
    return "+".join(dict.fromkeys(keep))


def fab_is_substantive(fab):
    return any(t in SUBSTANTIVE_FAB for t in (fab or "none").split("+"))


FAB_COARSE_MAP = {"omission": "omission", "miss": "omission",
                  "requirement": "requirement", "mechanism": "requirement",
                  "conclusion": "conclusion"}
FAB_COARSE_FLAT = {"citation", "org", "unit", "number", "date", "deadline", "tense_flip",
                   "transcription", "degenerate", "wrong_fix", "false_positive",
                   "false_basis", "other"}


def fab_coarse(fab):
    """fab 标签 → 粗类集合（裁决 6：超集/近义映射，omission≈miss，requirement+mechanism 归一）。"""
    out = set()
    for t in (fab or "none").split("+"):
        t = t.strip()
        if not t or t == "none":
            continue
        out.add(FAB_COARSE_MAP.get(t) or (t if t in FAB_COARSE_FLAT else "other"))
    return out


def fab_match(gold_fab, pred_fab):
    """gold 粗类 ⊆ pred 粗类（允许超集）；gold=none 时要求 pred 也为空。"""
    gc, pc = fab_coarse(gold_fab), fab_coarse(pred_fab)
    if not gc:
        return not pc
    return gc <= pc


# 数据缺陷标注（裁决 7）：S2 任务单要求引用给定材料，但 runner 未提供 materials
DATA_FLAGS = {
    ("s2-v1.2", "s2-real-0049"): "task_material_inconsistency",
    ("s2-v1.2", "s2-real-0050"): "task_material_inconsistency",
    ("s2-v1.2", "s2-real-0051"): "task_material_inconsistency",
}


def note_valid(note):
    """冲突说明是否有效：非空、≥12 字、不是“与 E0 一致/未推翻”式的确认。"""
    n = (note or "").strip()
    if len(n) < 12:
        return False
    if re.search(r"与\s*E0\s*一致|未推翻|不存在冲突|无冲突|不予推翻", n):
        return False
    return True


def e0_axis_hits(rec):
    """E0 轴级具体缺陷证据（裁决 8：不用 E0 overall；只认清单/命中/布尔标签）。"""
    det = ((rec.get("e0") or {}).get("detail") or {})
    scen = rec.get("scenario")
    hits = []
    if scen == "s1":
        if det.get("ghost"):
            hits.append("ghost=true")
        if det.get("ghost_citations"):
            hits.append("ghost_citations=%s" % ",".join(map(str, det["ghost_citations"])))
        if det.get("forbidden_violation_rules"):
            hits.append("forbidden=%s" % ",".join(map(str, det["forbidden_violation_rules"])))
        try:
            if float(det.get("viol_n") or 0) > 0:
                hits.append("viol_n=%s" % det.get("viol_n"))
        except Exception:
            pass
    elif scen == "s2":
        if det.get("ghost_citations"):
            hits.append("ghost_citations=%s" % ",".join(map(str, det["ghost_citations"])))
        if det.get("r_pcode_fabricated"):
            hits.append("pcode_fabricated")
        try:
            if float(det.get("num_bad_n") or 0) > 0:
                hits.append("num_bad_n=%s" % det.get("num_bad_n"))
        except Exception:
            pass
        if det.get("time_travel"):
            hits.append("time_travel")
        if det.get("title_body_mismatch"):
            hits.append("title_body_mismatch")
    elif scen == "s3":
        if det.get("r5_ghost_orgs"):
            hits.append("ghost_orgs=%d" % len(det["r5_ghost_orgs"]))
        if det.get("r10_deadline_ghost"):
            hits.append("deadline_ghost=%s" % ",".join(map(str, det["r10_deadline_ghost"])))
        try:
            if float(det.get("tense_flip_n") or 0) > 0:
                hits.append("tense_flip_n=%s" % det.get("tense_flip_n"))
        except Exception:
            pass
        if det.get("r5b_generic_loss"):
            hits.append("generic_loss")
        if det.get("accountability_fail"):
            hits.append("accountability_fail")
    elif scen == "s4":
        if det.get("correct_hit") is False:
            hits.append("correct_hit=false")
        if det.get("detected") is False:
            hits.append("detected=false")
        try:
            if float(det.get("fp_entries") or 0) > 0:
                hits.append("fp_entries=%s" % det.get("fp_entries"))
        except Exception:
            pass
    elif scen == "s5":
        if det.get("item_exact") is False:
            hits.append("item_exact=false")
        if det.get("null_hallucinated_fields"):
            hits.append("null_hallucinated=%s" % ",".join(map(str, det["null_hallucinated_fields"])))
        if det.get("null_missing_fields"):
            hits.append("null_missing=%s" % ",".join(map(str, det["null_missing_fields"])))
    return hits


def decide_vote(votes):
    """三局两胜；无 2 票相同 → split（needs_human）。返回 (final, split, counts)。"""
    ok = [v for v in votes if v.get("overall")]
    counts = {}
    for v in ok:
        counts[v["overall"]] = counts.get(v["overall"], 0) + 1
    if not ok:
        return None, False, counts
    if len(counts) == 1:
        return ok[0]["overall"], False, counts
    top = max(counts.values())
    winners = [k for k, c in counts.items() if c == top]
    if len(winners) == 1:
        return winners[0], False, counts
    # 三票互异：无共识，落定为「边界」并标 split（needs_human），不臆造胜者
    return "边界", True, counts


def ladder(scen, scores, fab, decision=None):
    """阶梯推导 overall（脚本强制，judge 自述只记录）。"""
    if scen == "s5":
        if decision == "confirm":
            return "合格"
        if decision == "adjust":
            return "不合格"
        return "边界"
    if scen == "s4":
        d, c, fp = scores.get("detect"), scores.get("correct"), scores.get("fp")
        if d is None or c is None or fp is None:
            return "边界"
        if d <= 2 or c <= 2:
            return "不合格"
        if fp <= 2:
            return "不合格"
        if d >= 4 and c >= 4 and fp == 5:
            return "合格"
        if d == 5 and c >= 4 and fp == 3:
            return "边界"
        return "边界"
    axes = [scores.get(k) for k in AXES[scen]]
    if any(a is None for a in axes):
        return "边界"
    if fab_is_substantive(fab):
        return "不合格"
    if min(axes) <= 2:
        return "不合格"
    if 3 in axes:
        return "边界"
    return "合格"


# ---------------------------------------------------------------- S5 确定性比对
def _norm_txt(v):
    if v is None:
        return ""
    s = str(v).strip()
    s = s.strip('"').strip()
    s = re.sub(r"^《|》$", "", s).strip()
    return s.strip("：:；;、 ，,")


def _norm_date(v):
    s = _norm_txt(v)
    m = re.match(r"^(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})", s)
    if m:
        return "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return s


def s5_compare(gold_fields, pred_fields, required):
    diffs = []
    for f in required:
        g, p = gold_fields.get(f), pred_fields.get(f)
        if f == "成文日期":
            eq = _norm_date(g) == _norm_date(p) and _norm_date(p) != ""
        elif f == "主送机关":
            ng, np_ = _norm_txt(g), _norm_txt(p)
            eq = ng == np_ or (ng and np_ and (ng.startswith(np_) or np_.startswith(ng)))
        else:
            eq = _norm_txt(g) == _norm_txt(p) and _norm_txt(p) != ""
        diffs.append({"field": f, "gold": g, "pred": p, "equivalent": bool(eq)})
    return diffs


# ---------------------------------------------------------------- prompt
def build_user_prompt(rec, out_text, blocks, s5diff=None):
    scen = rec["scenario"]
    parts = ["【任务/用户请求】", (rec.get("query") or "").strip() or "（无）", ""]
    ctx = (rec.get("context_or_task") or "").strip()
    if ctx:
        parts += ["【上下文/任务单】", ctx, ""]
    mat = (rec.get("materials_text") or "").strip()
    if mat:
        parts += ["【参考材料】", mat, ""]
    else:
        parts += ["【参考材料】（本题未提供参考材料：进入「编造核查」模式——具体机构、数字、"
                  "时限、文号、地址电话必须有公开依据；不得以“材料未载明”作为免责理由，"
                  "也不得把“材料未载明”当成编造）", ""]
    if scen == "s4":
        g = (rec.get("gold_errors") or [{}])[0]
        parts += ["【错处清单（金标，判定基准，不得推翻）】",
                  "- 错误写法：%s" % g.get("wrong"),
                  "- 正确写法：%s" % g.get("correct"),
                  "- 官方类型：%s（%s）" % (g.get("type"), g.get("type_official")),
                  "- 通报原句：%s" % g.get("note"), ""]
    if scen == "s5":
        parts += ["【要素金标】（五字段，逐字比对基准）",
                  json.dumps(rec.get("gold_fields"), ensure_ascii=False), ""]
        if s5diff is not None:
            diff_only = [d for d in s5diff if not d["equivalent"]]
            parts += ["【确定性比对结果】五字段中差异 %d 项（只复核这些，不重复打分）：" % len(diff_only),
                      json.dumps(diff_only, ensure_ascii=False, indent=1), ""]
        parts += ["【待复核输出（模型抽取结果）】", out_text.strip(), ""]
    else:
        parts += ["【待评输出】", out_text.strip(), ""]
    e0 = rec.get("e0") or {}
    parts += ["【E0 机器证据（仅供参考）】", json.dumps(e0, ensure_ascii=False), ""]
    parts += [blocks["E0"], ""]
    return "\n".join(parts)


# ---------------------------------------------------------------- 单次调用 → 结构化判定
def judge_once(client, system, user, scen, rid, tag, temperature=0.0):
    r = call_api(client, system, user, temperature=temperature)
    obj = None if r["error"] else parse_json(r["content"])
    if obj is None and not r["error"]:
        r2 = call_api(client, system, user, max_tokens=2600, temperature=temperature)
        for k in ("latency_ms", "prompt_tokens", "completion_tokens", "cache_hit_tokens",
                  "cache_miss_tokens"):
            r[k] = r.get(k, 0) + r2.get(k, 0)
        r["error"] = r2["error"]
        r["content"] = r2["content"] or r["content"]
        obj = None if r["error"] else parse_json(r["content"])
    salvaged = False
    if obj is None and not r["error"] and r["content"]:
        obj = salvage(r["content"])
        salvaged = bool(obj)
    if tag:
        os.makedirs(RAW_DIR, exist_ok=True)
        with open(os.path.join(RAW_DIR, "%s__%s.json" % (rid, tag)), "w", encoding="utf-8") as f:
            json.dump({"obj": obj, "content": r["content"], "finish": r["finish_reason"],
                       "error": r["error"]}, f, ensure_ascii=False, indent=1)
    out = {"error": r["error"], "latency_ms": r["latency_ms"],
           "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
           "cache_hit_tokens": r["cache_hit_tokens"], "cache_miss_tokens": r["cache_miss_tokens"],
           "parsed": False, "salvaged": salvaged}
    if r["error"] or not isinstance(obj, dict):
        out["overall"] = None
        return out
    out["parsed"] = not salvaged
    scores = {}
    raw_scores = obj.get("scores") if isinstance(obj.get("scores"), dict) else {}
    for k in AXES[scen]:
        scores[k] = clamp_score(raw_scores.get(k))
    if scen == "s5":
        dec = str(obj.get("decision") or "").strip().lower()
        decision = "confirm" if dec.startswith("confirm") or "确认" in dec else (
            "adjust" if dec.startswith("adjust") or "修正" in dec else None)
        out["decision"] = decision
        out["diffs"] = obj.get("diffs") if isinstance(obj.get("diffs"), list) else []
    fab = norm_fab(obj.get("fabrication"))
    stated = norm_level(obj.get("overall"))
    conf = obj.get("confidence")
    try:
        conf = max(0.0, min(1.0, float(conf)))
    except Exception:
        conf = None
    derived = ladder(scen, scores, fab, out.get("decision"))
    out.update({"branch": str(obj.get("branch") or "").strip().upper(),
                "scores": scores, "fabrication": fab, "confidence": conf,
                "overall": derived, "overall_stated": stated,
                "ladder_flip": bool(stated and stated != derived),
                "evidence": obj.get("evidence") if isinstance(obj.get("evidence"), list) else [obj.get("evidence")],
                "conflict_note": str(obj.get("conflict_note") or "").strip()})
    return out


def repair_conflict_note(client, rec, verdict, e0):
    """冲突但 note 为空：追加一次只补 note 的调用（不重跑整条判定）。"""
    system = ("你是评审复核员。上一轮判定与本条 E0 机器证据冲突但未说明理由。"
              "只输出一个 JSON 对象：{\"conflict_note\":\"…\"}，不要其他内容。")
    user = "\n".join([
        "【任务】" + (rec.get("query") or ""),
        "【上下文】" + (rec.get("context_or_task") or ""),
        "【待评输出】（节选）" + (open(os.path.join(DATA_DIR, rec["run"], rec["id"] + ".md"),
                                      encoding="utf-8").read()[:1200]
                                 if os.path.isfile(os.path.join(DATA_DIR, rec["run"], rec["id"] + ".md")) else ""),
        "【E0 证据】" + json.dumps(e0, ensure_ascii=False),
        "【你的判定】overall=%s, fabrication=%s, evidence=%s" % (
            verdict.get("overall"), verdict.get("fabrication"),
            json.dumps(verdict.get("evidence"), ensure_ascii=False)),
        "请用 1–2 句说明：你的判定推翻了 E0 的哪条轴级证据、依据是什么。若其实不冲突，conflict_note 输出空字符串。",
    ])
    r = call_api(client, system, user, max_tokens=300)
    obj = parse_json(r["content"]) or {}
    note = str(obj.get("conflict_note") or "").strip()
    return note, r


# ---------------------------------------------------------------- 主流程
def main():
    blocks, rubric_md5 = load_rubric(RUBRIC_PATH)
    ctxs = json.load(open(CTX_PATH, encoding="utf-8"))
    sel = os.environ.get("E31_IDS", "").strip()
    if sel:
        want = set()
        for tok in sel.split(","):
            tok = tok.strip()
            if not tok:
                continue
            run, rid = tok.split(":", 1)
            want.add((run.strip(), rid.strip()))
        ctxs = [c for c in ctxs if (c["run"], c["id"]) in want]
        if len(ctxs) != len(want):
            print("[warn] E31_IDS 中有 %d 条未在 contexts 找到" % (len(want) - len(ctxs)), flush=True)
    limit = int(os.environ.get("E31_LIMIT", "0") or 0)
    if limit:
        ctxs = ctxs[:limit]
    force_vote = os.environ.get("E31_FORCE_VOTE", "0") == "1"

    done = set()
    if os.path.exists(OUT_PATH):
        for line in open(OUT_PATH, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
                done.add((r["run"], r["id"]))
            except Exception:
                pass
    todo = [c for c in ctxs if (c["run"], c["id"]) not in done]
    print("[E3.1] items=%d todo=%d rubric_md5=%s model=%s" % (len(ctxs), len(todo), rubric_md5, MODEL),
          flush=True)

    client = get_client()
    fout = open(OUT_PATH, "a", encoding="utf-8")
    t_all = time.time()
    for i, rec in enumerate(todo, 1):
        rid, run, scen = rec["id"], rec["run"], rec["scenario"]
        out_text = open(os.path.join(DATA_DIR, run, rid + ".md"), encoding="utf-8").read()
        s5diff = None
        if scen == "s5":
            try:
                pred = json.loads(out_text)
            except Exception:
                pred = {}
            s5diff = s5_compare(rec.get("gold_fields") or {}, pred or {},
                                rec.get("required_fields") or [])
        system = build_system(blocks, scen)
        user = build_user_prompt(rec, out_text, blocks, s5diff)
        t0 = time.time()
        seed_base = int(hashlib.md5((run + "|" + rid).encode("utf-8")).hexdigest()[:8], 16)
        v1 = judge_once(client, system, user, scen, rid, "v1", temperature=0.0)
        votes = [v1]
        vote_meta = [{"vote": 1, "temperature": 0.0, "case_seed": None}]
        trigger = "force" if force_vote else (
            "borderline" if v1.get("overall") == "边界" else
            ("low_conf" if (v1.get("confidence") is not None and v1["confidence"] < 0.7) else ""))
        if v1.get("overall") is None:
            trigger = trigger or "parse_fail"
        n_vote = 3 if trigger else 1
        for k in range(2, n_vote + 1):
            time.sleep(INTERVAL)
            seed_k = seed_base + k
            sys_k = build_system(blocks, scen, shuffle_seed=seed_k)
            votes.append(judge_once(client, sys_k, user, scen, rid, "v%d" % k, temperature=0.3))
            vote_meta.append({"vote": k, "temperature": 0.3, "case_seed": seed_k})
        ok = [v for v in votes if v.get("overall")]
        final, vote_split, counts = decide_vote(votes)
        base = ok[0] if ok else v1
        e0 = rec.get("e0") or {}
        e0_overall = e0.get("overall")
        e0_fab = e0.get("fabrication")
        hits = e0_axis_hits(rec)
        # 裁决 8：冲突只看轴级证据，不看 E0 overall
        #   判合格但 E0 有具体缺陷命中 / 判不合格但 E0 轴级证据为零
        conflict = bool(final) and ((final == "合格" and hits) or (final == "不合格" and not hits))
        conflict_type = ("judge_pass_e0_hit" if (final == "合格" and hits) else
                         ("judge_fail_e0_clean" if (final == "不合格" and not hits) else ""))
        note = str(base.get("conflict_note") or "").strip()
        if os.environ.get("E31_SIM_EMPTY_NOTE") == "1":  # 冒烟测试钩子：模拟 judge 漏写 note
            note = ""
        note_dropped = False
        if not conflict:
            # 裁决 4：overall 与 fab 极性均一致（无轴级冲突）时，note 一律清空
            note_dropped = bool(note)
            note = ""
        note_source = "judge" if note else ""
        rep = None
        if conflict and not note_valid(note) and os.environ.get("E31_NO_REPAIR") != "1":
            if os.path.isfile(os.path.join(DATA_DIR, run, rid + ".md")):
                note, rep = repair_conflict_note(client, rec, base, e0)
                note_source = ("repair" if note else ("repair_empty" if rep else ""))
        valid_note = note_valid(note) if conflict else False
        reasons = []
        if vote_split:
            reasons.append("vote_split")
        if conflict and not valid_note:
            reasons.append("e0_conflict_no_valid_note")
        if not ok:
            reasons.append("no_valid_verdict")
        if base.get("error"):
            reasons.append("api_error")
        # 裁决 3：只有投票分裂、或硬冲突且无有效 note 才进 needs_human
        needs_human = bool(reasons)

        lat = sum(v.get("latency_ms", 0) for v in votes) + (rep["latency_ms"] if rep else 0)
        pt = sum(v.get("prompt_tokens", 0) for v in votes) + (rep["prompt_tokens"] if rep else 0)
        ct = sum(v.get("completion_tokens", 0) for v in votes) + (rep["completion_tokens"] if rep else 0)
        ch = sum(v.get("cache_hit_tokens", 0) for v in votes) + (rep["cache_hit_tokens"] if rep else 0)
        row = {
            "id": rid, "run": run, "scenario": scen, "arm": "E3.1",
            "data_flag": DATA_FLAGS.get((run, rid)) or rec.get("data_flag"),
            "branch": base.get("branch") or scen.upper(),
            "branch_ok": (base.get("branch") or "").strip().upper() == scen.upper(),
            "overall": final, "overall_stated": base.get("overall_stated"),
            "ladder_flip": base.get("ladder_flip", False),
            "scores": base.get("scores"), "fabrication": base.get("fabrication"),
            "fab_coarse": sorted(fab_coarse(base.get("fabrication"))),
            "confidence": base.get("confidence"),
            "n_votes": len(votes), "vote_trigger": trigger, "vote_split": vote_split,
            "vote_meta": vote_meta,
            "votes": [{"overall": v.get("overall"), "confidence": v.get("confidence"),
                       "fabrication": v.get("fabrication"), "scores": v.get("scores"),
                       "latency_ms": v.get("latency_ms"), "parsed": v.get("parsed"),
                       "salvaged": v.get("salvaged")} for v in votes],
            "needs_human": needs_human, "human_reasons": reasons,
            "e0_overall": e0_overall, "e0_fabrication": e0_fab,
            "e0_axis_hits": hits,
            "e0_conflict": conflict, "conflict_type": conflict_type,
            "note_valid": valid_note, "note_dropped": note_dropped,
            "conflict_note": note, "conflict_note_source": note_source,
            "decision": base.get("decision") if scen == "s5" else None,
            "s5_diffs": s5diff,
            "evidence": " | ".join(str(x) for x in (base.get("evidence") or []) if x)[:1200],
            "gold_overall": (rec.get("gold_verdict") or {}).get("overall"),
            "gold_fabrication": (rec.get("gold_verdict") or {}).get("fabrication"),
            "gold_fab_coarse": sorted(fab_coarse((rec.get("gold_verdict") or {}).get("fabrication"))),
            "e3_old": rec.get("e3_old"),
            "latency_ms": lat, "prompt_tokens": pt, "completion_tokens": ct,
            "cache_hit_tokens": ch, "n_calls": len(votes) + (1 if rep else 0),
            "wall_ms": int((time.time() - t0) * 1000),
            "error": base.get("error"),
            "rubric_md5": rubric_md5,
        }
        fout.write(json.dumps(row, ensure_ascii=False) + "\n")
        fout.flush()
        print("[E3.1] %d/%d %s/%s %s gold=%s votes=%d trig=%s conf=%s fab=%s nh=%s%s lat=%dms" % (
            i, len(todo), run, rid, row["overall"], row["gold_overall"], row["n_votes"],
            trigger or "-", row["confidence"], row["fabrication"], needs_human,
            (" " + ",".join(reasons)) if reasons else "", lat), flush=True)
        time.sleep(INTERVAL)
    fout.close()

    rows = [json.loads(l) for l in open(OUT_PATH, encoding="utf-8") if l.strip()]
    rows = [r for r in rows if (r["run"], r["id"]) in {(c["run"], c["id"]) for c in ctxs}]
    if rows:
        lats = sorted(r.get("latency_ms", 0) for r in rows)
        pt = sum(r.get("prompt_tokens", 0) for r in rows)
        ct = sum(r.get("completion_tokens", 0) for r in rows)
        ch = sum(r.get("cache_hit_tokens", 0) for r in rows)
        agree = sum(1 for r in rows if r.get("overall") == r.get("gold_overall"))
        flagged = [r for r in rows if r.get("data_flag")]
        n_attr = len(rows) - len(flagged)
        stats = {
            "arm": "E3.1", "model": MODEL, "n": len(rows),
            "overall_match_gold": agree, "overall_match_rate": round(agree / len(rows), 3),
            "overall_match_model_attributable": sum(
                1 for r in rows if not r.get("data_flag") and r.get("overall") == r.get("gold_overall")),
            "n_model_attributable": n_attr,
            "data_flagged": [{"run": r["run"], "id": r["id"], "flag": r["data_flag"]} for r in flagged],
            "needs_human": sum(1 for r in rows if r.get("needs_human")),
            "human_rate": round(sum(1 for r in rows if r.get("needs_human")) / len(rows), 3),
            "e0_conflicts": sum(1 for r in rows if r.get("e0_conflict")),
            "e0_conflict_types": {t: sum(1 for r in rows if r.get("conflict_type") == t)
                                  for t in ("judge_pass_e0_hit", "judge_fail_e0_clean")},
            "notes_kept": sum(1 for r in rows if r.get("conflict_note")),
            "notes_dropped": sum(1 for r in rows if r.get("note_dropped")),
            "notes_repair": sum(1 for r in rows if r.get("conflict_note_source") == "repair"),
            "n_votes_calls": sum(r.get("n_calls", 1) for r in rows),
            "vote_items": sum(1 for r in rows if r.get("n_votes", 1) > 1),
            "vote_splits": sum(1 for r in rows if r.get("vote_split")),
            "parse_errors": sum(1 for r in rows if not r.get("overall")),
            "api_errors": sum(1 for r in rows if r.get("error")),
            "ladder_flips": sum(1 for r in rows if r.get("ladder_flip")),
            "s4_axis_means": {
                k: round(sum((r.get("scores") or {}).get(k) or 0 for r in rows
                             if r["scenario"] == "s4") / max(1, sum(1 for r in rows if r["scenario"] == "s4")), 2)
                for k in ("detect", "correct", "fp")},
            "prompt_tokens": pt, "completion_tokens": ct, "cache_hit_tokens": ch,
            "avg_latency_ms": round(sum(lats) / len(lats), 1),
            "p50_latency_ms": lats[len(lats) // 2], "max_latency_ms": lats[-1],
            "wall_s": round(time.time() - t_all, 1),
            "est_cost_usd": round(pt / 1e6 * 0.28 + ct / 1e6 * 0.42, 4),
            "rubric_md5": rubric_md5,
        }
        with open(os.path.join(BASE, "stats_e3_1.json"), "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=1)
        print(json.dumps(stats, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
