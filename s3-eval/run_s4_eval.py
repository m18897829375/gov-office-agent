# -*- coding: utf-8 -*-
"""S4「公文审校」评测集 agent 运行器（agent 形态：政府机关公文审校员）。

与 run_s1_eval.py / run_agent_eval_v4.py 对齐的回路机制（不 import 其内部函数，避免动上游产物口径）：
  M1  工具调用签名去重（submit_review 豁免）—— 同一 (name,args) 重复调用只回放缓存 + 警告；
  M2  强制交付兜底链 —— 预算耗尽时依次：最后一次 check_review 草稿 > 截断残稿按句边界 salvage；
  M4  工具前置门 —— 未调用 read_material 就 submit_review 一律拒收（gate_violation 计数）；
  M9  run_class 五级分类 —— ok / truncation_loop / loop_exhausted / parse_fail / gate_violation；
  W2  截断降级重试 —— finish_reason=length 时 max_tokens 1600 → 4096 并追加压缩指令，
      第 2 次追加骨架指令，第 3 次起不再放大预算；截断的 tool_call 不执行，正文进 salvage 候选；
  recover_tool_call —— 从纯文本里恢复被误渲染的 {"name":..,"arguments":..} / <tool_call>；
  幂等 —— --limit / --ids / --overwrite（默认跳过已有非空 output.md）。

S4 与 S1/S3 的差异（本 runner 专属）：
  * 工具回路：read_material（返回待审文档 + 通报题名 + 送审背景）→ check_review(草稿)（确定性 lint）
    → submit_review(审校意见)；
  * lint 三查（任务书要求）：① 是否列成错误清单；② 每条是否含「原文→纠正」对；③ 是否遗漏
    error_type 覆盖（清单里每条都要有类型标签，且材料里被点名的「将 A 误写为 B」必须各有对应条目）；
    另加一条反臆造：条目里的「原文」必须是材料中的连续子串（找不到就提示疑似改编/臆造）；
  * lint 的判据全部**只从材料文本推导**（材料里的正误对照句），不读取 expected / gold_* ——
    金标对 agent 全程不可见；
  * 交付物是逐条审校意见（纯文本，非 markdown 表格），格式固定为
    「N. 位置：… ｜ 原文：… ｜ 纠正：… ｜ 类型：… ｜ 依据：…」+「结论：共发现 N 处差错。」，
    无差错时只写「结论：未发现差错。」——固定字段是为了让 score_s4_eval.py 的评分保持确定性。

产物：runs/s4-v1/<id>/{trajectory.json, output.md, meta.json}
用法：
  python run_s4_eval.py --limit 2          # 冒烟（文件顺序前 2 条）
  python run_s4_eval.py                    # 全量（已有产物默认跳过）
  python run_s4_eval.py --ids s4-real-0018 # 指定条目
  python run_s4_eval.py --overwrite        # 重跑全部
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
ENDPOINT = "http://127.0.0.1:6017/v1/chat/completions"
MODEL = "moe-a3b"
OUT_ROOT = DIR / "runs" / "s4-v1"
ITEMS_FILE = "s4-eval-set-v1.jsonl"

# ---------------------------------------------------------------- 提示词
SYSTEM = """你是政府机关的公文审校员，负责按《党政机关公文处理工作条例》与 GB/T 9704-2012《党政机关公文格式》审校送审材料。

工作流程（必须遵守）：
1. 先调用 read_material 取回待审材料、通报题名与送审背景；拿到材料之前不要动笔审校。
2. 只依据 read_material 返回的材料和公文规范找错。材料里没有的错处一律不得臆造；不确定的不要列。
3. 起草审校意见后调用 check_review 自检（是否列成清单 / 每条是否含「原文→纠正」对 / 是否标注差错类型 / 原文是否照录材料），按问题清单修正，最多 2 次。
4. 定稿时调用 submit_review 提交审校意见，调用后任务结束。

怎么判错（只判材料里实际存在的）：
- 错别字：同音字（截止/截至、督查/督察、自愿者/志愿者）、形近字（杜会/社会、贯切/贯彻、报账局/保障局）；
- 漏字、多字或重复（财财政拨款）、语义重复（原因是由于）；
- 标点符号误用：并列成分用顿号（「总体规划、分批建包、逐年实施」）；发文字号年份用六角括号〔〕不用方头括号[]；
- 数据表述错误：数量级/金额写错（5万元写成50000万元）；
- 政治性表述错误：固定提法与规范表述（「庆祝中国共产党建党」不写「纪念中国共产党建党」；「中华优秀传统文化」不缩写为「中华传统文化」）；
- 文种误用：请求指示、批准用「请示」；汇报工作、反映情况、答复询问用「报告」，报告中不得夹带请示事项。向上级请求审批事项却用「报告」，即为文种误用，纠正为「请示」。
- 材料若本身就是上级的差错通报：通报里「将 A 误写/写成/表述为 B」的对照就是被点名的那个问题，按通报口径把它列成清单条目（原文＝B，纠正＝A），不要反过来把通报本身当成有错。
- 材料只给了出错原文、没给正确写法的（如「文件第 7 页：『……』」），要依据公文规范自行判断错在哪、应改成什么。

交付格式（必须严格照此逐条列，便于复核）：
差错清单：
1. 位置：<出错的句子或关键片段> ｜ 原文：<错误写法，逐字照录材料> ｜ 纠正：<可直接替换的正确写法> ｜ 类型：<差错类型> ｜ 依据：<规范条款或判断理由>
2. ...
结论：共发现 N 处差错。
（确实没有差错时，正文只写一行：结论：未发现差错。）

其他要求：
- 「原文」必须逐字照录材料中出现的写法，不得改写、不得自己补字；
- 「纠正」要给出可直接替换的正确写法，不能只写「应修改」「表述不当」；
- 「类型」用规范词：错别字（同音字）/ 错别字（形近字）/ 漏字 / 多字/重复 / 语义重复 / 标点符号误用 / 数据表述错误 / 政治性表述错误 / 文种误用；
- 「依据」写规范名称或一句话理由（如「GB/T 9704-2012：发文字号年份用六角括号」）；
- 纯文本输出，不要 markdown 表格、不要代码块；逐条之间一行一条，不要合并成一段。"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_material",
            "description": "取回本条待审材料：待审文档正文 + 通报题名 + 送审背景。必须第一步调用。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_review",
            "description": "对审校意见草稿做确定性自检：是否列成错误清单 / 每条是否含「原文→纠正」对 / "
                           "是否标注差错类型 / 原文是否逐字来自材料 / 是否遗漏材料点名的错处 / 结论数量是否一致。"
                           "返回问题清单与提示，或「通过」。最多 2 次。",
            "parameters": {
                "type": "object",
                "properties": {"draft": {"type": "string", "description": "待检查的审校意见草稿"}},
                "required": ["draft"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_review",
            "description": "提交最终审校意见（纯文本，逐条列）。调用后任务结束。",
            "parameters": {
                "type": "object",
                "properties": {"review": {"type": "string", "description": "最终审校意见"}},
                "required": ["review"],
            },
        },
    },
]

DEDUP_WARN = "（警告：与第{step}步调用完全相同，请勿重复调用；若无新内容请直接 submit_review 提交）"
GATE_ERR = "错误：未调用 read_material 取回材料，禁止提交。请先调用 read_material。"
CHECK_LIMIT = 2
CHECK_LIMIT_MSG = ("自检次数已达上限（2 次），不再接受 check_review。"
                   "请根据此前的问题清单直接修正并 submit_review。")
SCHEMA_ERR = ('错误：submit_review 需要 {"review": "审校意见正文"} 形式的非空纯文本，'
              "请按 schema 重新提交。")

# ---------------------------------------------------------------- 文本口径
PUNCT = re.compile(r"[\s，。、；：（）()《》〈〉‘’“”\"'!！?？,.．;:~～\-—_]+")
QUOTE_FRAG = re.compile(r"[『「“\"]([^』」”\"]{2,60})[』」”\"]")
NOTFOUND_RE = re.compile(r"未发现(?:差错|错误|问题|明显差错|不规范|不妥)")
# 材料里的「将 A 误写/写成/表述为 B」——correct=A，wrong=B（教学/通报口径：正→误）
PAIR_PATS = [
    # 0) 双侧带引号、前面没有「将」（如「“脱贫攻坚”误写为“脱贫攻”；」）
    re.compile(r"[“\"]([^”\"]{2,60})[”\"]\s*(?:错误表述为|错误写成|误写成|误写为|写成|写为|表述为)\s*"
               r"[“\"]([^”\"]{1,60})[”\"]"),
    # 1) 「将“A”误写/写成/表述为“B”」
    re.compile(r"将\s*[“\"]([^”\"]{2,60})[”\"]\s*(?:错误表述为|错误写成|误写成|误写为|写成|写为|表述为)\s*"
               r"[“\"]([^”\"]{1,60})[”\"]"),
    # 2) 正确侧带引号、错误侧带引号（写法变体）
    re.compile(r"将\s*[“\"]([^”\"]{2,60})[”\"]\s*(?:写成|写为|误写成|误写为)\s*[“\"]([^”\"]{1,60})[”\"]"),
    # 3) 双侧裸写（如「中将政府误写为镇府。」）
    re.compile(r"将\s*([^\s，。、；：“”\"《》]{2,40}?)\s*(?:错误表述为|误写成|误写为|写成|写为)\s*"
               r"([^\s，。、；：”\"《》。！？]{1,40})"),
]

# 条目字段（顺序敏感：长的放前面）
FIELD_PAT = re.compile(
    r"(错误位置|位置|原文|错处|错误写法|纠正|正确写法|应改为|差错类型|类型|依据|理由)\s*[:：]\s*")
FIELD_CANON = {
    "错误位置": "loc", "位置": "loc",
    "原文": "wrong", "错处": "wrong", "错误写法": "wrong",
    "纠正": "correct", "正确写法": "correct", "应改为": "correct",
    "差错类型": "etype", "类型": "etype",
    "依据": "basis", "理由": "basis",
}
ALL_LABELS = "错误位置|位置|原文|错处|错误写法|纠正|正确写法|应改为|差错类型|类型|依据|理由"
ENTRY_HEAD = re.compile(r"^\s*(?:\d{1,2}\s*[.、)）]|[（(]\d{1,2}[)）]|[-*•]\s*|第\s*\d+\s*[条处])")
STOP_HEAD = re.compile(r"^\s*(?:结论|综上|说明|备注|补充)")


def flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def norm(s: str) -> str:
    return PUNCT.sub("", s or "")


def material_pairs(doc_text: str) -> list:
    """从材料文本抽「正→误」对照（只用于 lint；不做任何 expected 读取）。"""
    pairs, spans = [], []
    for pat in PAIR_PATS:
        for m in pat.finditer(doc_text or ""):
            a, b = m.start(), m.end()
            if any(a < y and x < b for x, y in spans):
                continue
            spans.append((a, b))
            correct, wrong = m.group(1).strip(), m.group(2).strip()
            if correct and wrong and (correct, wrong) not in pairs:
                pairs.append((correct, wrong))
    return pairs


def grab(text: str, names: tuple) -> str:
    """取字段值：从 label: 起，到下一个 label: / ｜ / 行尾 为止。"""
    pat = (r"(?:" + "|".join(names) + r")\s*[:：]\s*(.*?)"
           r"(?=\s*(?:" + ALL_LABELS + r")\s*[:：]|\s*[｜|]|\s*$)")
    m = re.search(pat, text or "", re.S)
    return (m.group(1).strip() if m else "")


def split_entries(text: str) -> list:
    """把审校意见切成条目：编号/符号开头，或含「原文…纠正」；续行并入上一条。"""
    entries, cur = [], None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if STOP_HEAD.match(line) and "原文" not in line and "纠正" not in line:
            if cur:
                entries.append(cur)
            cur = None
            continue
        new = bool(ENTRY_HEAD.match(line)) or (
            ("原文" in line and ("纠正" in line or "应改为" in line)) and cur is None)
        if new:
            if cur:
                entries.append(cur)
            cur = line
        elif cur is not None:
            cur = cur + " " + line
    if cur:
        entries.append(cur)
    out = []
    for e in entries:
        if not FIELD_PAT.search(e):
            continue  # 抬头/结论行
        out.append({
            "text": e,
            "loc": grab(e, ("错误位置", "位置", "错处")),
            "wrong": grab(e, ("原文", "错误写法")),
            "correct": grab(e, ("纠正", "正确写法", "应改为")),
            "etype": grab(e, ("差错类型", "类型")),
            "basis": grab(e, ("依据", "理由")),
        })
    return out


def build_material(item: dict) -> tuple:
    """read_material 的返回文本（金标不可见）。"""
    docs = item["input"].get("documents") or []
    ctx = item["input"].get("context") or ""
    notice = item["input"].get("notice") or ""
    parts = ["【待审材料】"]
    if notice:
        parts.append("通报题名：" + notice)
    for d in docs:
        title = d.get("title") or d.get("doc_id") or "（无标题）"
        parts.append(f"材料标题：《{title}》")
        parts.append(d.get("text") or "")
    parts.append("【送审背景】" + (ctx or "（无）"))
    parts.append("【审校提示】材料可能含上级差错通报的原文转述；也可能只有出错原文、没有正确写法。"
                 "只判材料里实际存在的差错；没有差错时写「结论：未发现差错」。")
    text = "\n\n".join(parts)
    return text, sum(len(d.get("text") or "") for d in docs)


def lint_review(draft: str, item: dict) -> str:
    """确定性 lint（只依据材料）：① 是否列成清单 ② 每条是否有「原文→纠正」对
    ③ 是否标注类型/遗漏材料点名的错处 ④ 原文是否照录材料。"""
    doc_text = "\n".join((d.get("text") or "") for d in (item["input"].get("documents") or []))
    material = norm((item["input"].get("notice") or "") + doc_text
                    + (item["input"].get("context") or ""))
    pairs = material_pairs(doc_text)
    entries = split_entries(draft)
    notfound = bool(NOTFOUND_RE.search(draft or "")) and not entries

    problems, tips = [], []
    if not entries and not notfound:
        problems.append("没有列成差错清单：请按「1. 位置：… ｜ 原文：… ｜ 纠正：… ｜ 类型：… ｜ 依据：…」"
                        "逐条列出；确实无差错时写「结论：未发现差错。」")

    for i, e in enumerate(entries, 1):
        w, c, t, b = e["wrong"], e["correct"], e["etype"], e["basis"]
        if not w or not c:
            problems.append(f"第 {i} 条没有成对的「原文→纠正」（原文=「{w or '空'}」，"
                            f"纠正=「{c or '空'}」）：每条都要写明错误写法与正确写法。")
        if not t:
            problems.append(f"第 {i} 条没有标注差错类型（类型：错别字/漏字/多字重复/语义重复/"
                            f"标点符号误用/数据表述错误/政治性表述错误/文种误用）。")
        if not b:
            tips.append(f"第 {i} 条没有写依据（规范条款或一句理由），建议补上。")
        if w and len(norm(w)) >= 4 and norm(w) not in material:
            frags = [q for q in QUOTE_FRAG.findall(e["text"]) if len(norm(q)) >= 3]
            if not any(norm(q) in material for q in frags):
                problems.append(f"第 {i} 条的原文「{w}」在材料里找不到（疑似改写或臆造）："
                                f"请逐字照录材料中出现的错误写法，或删掉该条。")
        elif w and len(norm(w)) >= 4 and flat(w) not in flat(doc_text):
            tips.append(f"第 {i} 条的原文「{w}」与材料在标点/引号上不完全一致；"
                        f"标点类差错本身就是靠标点判定的，建议逐字照录（含标点）。")

    if pairs:
        for correct, wrong in pairs:
            hit = any(norm(wrong) in norm(e["text"]) and norm(correct) in norm(e["text"])
                      for e in entries)
            if not hit:
                problems.append(f"材料点名了「{wrong}」应作「{correct}」，清单里没有这一条"
                                f"（或原文与纠正没有同时给出），请补上。")
        if notfound:
            tips.append("材料里出现了上级通报点名的错处，若确认存在请按清单逐条列出。")

    m = re.search(r"共\s*(\d+)\s*处", draft or "")
    if m and entries and int(m.group(1)) != len(entries):
        tips.append(f"结论写「共 {m.group(1)} 处」，但清单列了 {len(entries)} 条，请对齐。")
    if re.search(r"(?m)^\s*\|.*\|\s*$|```", draft or ""):
        tips.append("出现 markdown 表格/代码块，请改为一行一条的纯文本。")

    if not problems:
        head = "通过"
        return head if not tips else head + "\n\n提示：\n" + "\n".join(
            f"{i}. {t}" for i, t in enumerate(tips, 1))
    out = ["问题：\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(problems, 1))]
    if tips:
        out.append("提示：\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(tips, 1)))
    return "\n\n".join(out)


# ---------------------------------------------------------------- 网络 / 恢复
def post(payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def recover_tool_call(text: str):
    """从纯文本里恢复被误渲染的 tool_call（与 v4 同规则）。"""
    if not text:
        return None
    m = re.search(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", text, re.S)
    blob = m.group(1) if m else None
    if blob is None:
        m2 = re.search(r'\{\s*"name"\s*:\s*"(\w+)"\s*,\s*"arguments"\s*:\s*(\{.*\})\s*\}',
                       text, re.S)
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
        text = re.sub(r"<tool_call>.*", "", text, flags=re.S).strip()
        cut = max(text.rfind("。"), text.rfind("；"))
        if cut > 0:
            return text[: cut + 1].strip()
    return ""


def clean_review(raw) -> str:
    """提交件清洗：去代码围栏、去「审校意见：」前缀、压掉多余空行。"""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    s = re.sub(r"```[a-zA-Z]*", "", s).strip("`").strip()
    s = re.sub(r"^(?:审校意见|审校结果|审校结论|review|answer)\s*[:：]\s*", "", s, flags=re.I)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# ---------------------------------------------------------------- 主回路
def run_item(item: dict, max_steps: int = 8) -> dict:
    material_text, doc_chars = build_material(item)
    query = item["query"]
    notice = item["input"].get("notice") or ""

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content":
            f"送审件题名：{notice}\n审校要求：{query}\n\n"
            f"请先调用 read_material 取回待审材料，再逐条审校。"},
    ]
    traj, final, steps = [], "", 0
    checks = 0
    # --- 状态 ---
    seen_calls = {}
    dedup_hits = 0
    read_ok = False
    gate_blocked_count = 0
    last_draft = ""
    submitted = False
    force_delivered = False
    final_source = "none"
    recovered_calls = 0
    any_valid_call = False
    truncation_steps = 0
    degraded = False
    salvage_candidates = []
    lint_passed = None
    lint_last = ""
    claimed_notfound = False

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

        # ---------- 截断检测 + 降级重试 ----------
        if finish == "length":
            truncation_steps += 1
            traj[-1]["truncated_step"] = True
            if content.strip():
                salvage_candidates.insert(0, content)
            if truncation_steps == 1:
                max_tokens = 4096
                messages.append({"role": "user", "content":
                                 "上次输出被截断。请压缩：只保留差错清单条目（每条一行）与结论行，"
                                 "依据压到 20 字以内。"})
            elif truncation_steps == 2:
                messages.append({"role": "user", "content":
                                 "只写要点：每条只留「原文→纠正→类型」，结论一行。"})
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
            elif "<tool_call" in text or len(text) < 40:
                traj.append({"step": steps, "note": "无效输出，重试", "content": text[:120]})
                messages.append({"role": "user", "content": "不要输出工具调用文本，请直接调用工具。"})
                continue
            else:
                final = clean_review(text)
                final_source = "plain_text"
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
            if not isinstance(args, dict):
                args = {}
            sig = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))

            # M1 调用签名去重（submit_review 豁免）
            if name != "submit_review" and sig in seen_calls:
                first_step, cached = seen_calls[sig]
                dedup_hits += 1
                result = cached + DEDUP_WARN.format(step=first_step)
                traj.append({"step": steps, "tool": name,
                             "dedup_hit": True, "same_as_step": first_step})
                if name == "check_review":
                    checks += 1
                    d = clean_review(args.get("draft", ""))
                    if d:
                        last_draft = d
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "name": name, "content": result})
                continue

            if name == "read_material":
                result = material_text
                read_ok = True
            elif name == "check_review":
                checks += 1
                draft = args.get("draft", "")
                if not isinstance(draft, str):
                    draft = json.dumps(draft, ensure_ascii=False)
                if len(flat(draft)) >= 20:
                    last_draft = clean_review(draft)
                if checks > CHECK_LIMIT:
                    result = CHECK_LIMIT_MSG
                else:
                    result = lint_review(draft, item)
                    lint_last = result
                    lint_passed = result.startswith("通过")
            elif name == "submit_review":
                # M4 前置门：未读过材料禁止提交
                if not read_ok:
                    gate_blocked_count += 1
                    traj.append({"step": steps, "tool": name, "gate_blocked": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": GATE_ERR})
                    continue
                review = clean_review(args.get("review", ""))
                if not review:
                    traj.append({"step": steps, "tool": name, "schema_rejected": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": SCHEMA_ERR})
                    continue
                final = review
                final_source = "submit_review"
                submitted = True
                done = True
                result = "已提交"
            else:
                result = f"未知工具 {name}"
            seen_calls.setdefault(sig, (steps, result))
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                             "name": name, "content": result})
        if done:
            break

    # ---------- M2 预算耗尽兜底链 ----------
    if not submitted and not final:
        if last_draft.strip():
            final = last_draft
            force_delivered = True
            final_source = "last_check_review"
            traj.append({"step": "forced", "action": "submit_review",
                         "reason": "budget_exhausted"})
        else:
            salvaged = salvage_text(salvage_candidates)
            if salvaged:
                final = clean_review(salvaged)
                degraded = True
                final_source = "salvage"
                traj.append({"step": "forced", "action": "salvage",
                             "reason": "budget_exhausted_no_draft",
                             "salvaged_chars": len(salvaged)})

    claimed_notfound = bool(NOTFOUND_RE.search(final or "")) and not split_entries(final)

    # ---------- 分类：truncation_loop > loop_exhausted > parse_fail > gate_violation > ok ----------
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
            "final": final, "trajectory": traj,
            "material_chars": doc_chars,
            "run_class": run_class, "dedup_hits": dedup_hits,
            "gate_blocked_count": gate_blocked_count,
            "force_delivered": force_delivered,
            "recovered_calls": recovered_calls,
            "submitted": submitted,
            "final_source": final_source,
            "truncation_steps": truncation_steps,
            "degraded": degraded,
            # S4 专属
            "eval_mode": item.get("eval_mode"),
            "sub_scenario": item.get("sub_scenario", ""),
            "lint_passed": lint_passed,
            "lint_last": lint_last[:800],
            "claimed_notfound": claimed_notfound,
            "n_entries": len(split_entries(final))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default=ITEMS_FILE)
    ap.add_argument("--overwrite", action="store_true",
                    help="重跑已有非空产物的条目（默认跳过）")
    args = ap.parse_args()

    src = DIR / args.items_file
    items = [json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip()]
    if args.ids:
        want = set(args.ids.split(","))
        items = [i for i in items if i["id"] in want]
    if args.limit:
        items = items[: args.limit]

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    print(f"开始 S4 agent 评测：{len(items)} 条（out={OUT_ROOT}）")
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
            res = run_item(item)
        except Exception as exc:  # noqa: BLE001
            print(f"[{n}/{len(items)}] {item['id']} 异常 {exc!r}")
            continue
        d.mkdir(parents=True, exist_ok=True)
        (d / "trajectory.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "output.md").write_text(res["final"], encoding="utf-8")
        meta = {
            "id": item["id"],
            "steps": res["steps"],
            "checks": res["checks"],
            "final_chars": len(res["final"]),
            "material_chars": res["material_chars"],
            "elapsed_s": round(time.time() - t0, 1),
            "eval_mode": item.get("eval_mode"),
            "sub_scenario": res["sub_scenario"],
            "difficulty": item.get("difficulty"),
            "origin": item.get("origin"),
            "provenance": item.get("provenance", {}),
            "run_class": res["run_class"],
            "dedup_hits": res["dedup_hits"],
            "gate_blocked_count": res["gate_blocked_count"],
            "force_delivered": res["force_delivered"],
            "recovered_calls": res["recovered_calls"],
            "truncation_steps": res["truncation_steps"],
            "degraded": res["degraded"],
            "submitted": res["submitted"],
            "final_source": res["final_source"],
            "lint_passed": res["lint_passed"],
            "lint_last": res["lint_last"],
            "claimed_notfound": res["claimed_notfound"],
            "n_entries": res["n_entries"],
        }
        (d / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        if res["final"]:
            ok += 1
        print(f"[{n}/{len(items)}] {item['id']}  steps={res['steps']} checks={res['checks']} "
              f"chars={len(res['final'])} entries={res['n_entries']} {meta['elapsed_s']}s "
              f"run_class={res['run_class']} mode={res['eval_mode']} "
              f"sub={res['sub_scenario']}"
              f"{' NOTFOUND' if res['claimed_notfound'] else ''}"
              f"{' force' if res['force_delivered'] else ''}"
              f"{' degraded' if res['degraded'] else ''}"
              f"{' trunc=' + str(res['truncation_steps']) if res['truncation_steps'] else ''}"
              f"{' lint=' + ('pass' if res['lint_passed'] else 'issues') if res['lint_passed'] is not None else ''}"
              f"{' gate=' + str(res['gate_blocked_count']) if res['gate_blocked_count'] else ''}")
    print(f"\n完成 {ok}/{len(items)}（跳过 {skipped}），产物在 {OUT_ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# NOTE（口径取舍，留给 lead 裁决）：
#   d1 lint 的「遗漏清单项」查的是**材料文本里出现的正误对照**（PAIR_PATS 三式），
#      不读 expected；对 17 条 guided（输入自带「将 A 误写为 B」）能点到具体条目，
#      对 4 条 blind（只有出错原文、无正确写法）不生成 checklist，只做结构/类型/反臆造检查。
#   d2 反臆造判据是「条目里的原文（≥4 字）必须是材料连续子串」，短原文（如文种「报告」2 字）不做此判，
#      改由评分器的「公文标题全称命中」补足（见 S4-REPORT §8.7）。
#   d3 「未发现差错」不作为 lint 问题：无差错样本本集为 0 条，agent 说未发现时 lint 只加提示。
