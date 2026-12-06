# -*- coding: utf-8 -*-
"""S1 政策问答评测集 agent 运行器（政府门户政策问答助手）。

与 run_agent_eval_v4.py 对齐的机制（不 import 其内部函数，避免动 S3 产物口径）：
  M1  工具调用签名去重（submit_answer 豁免）—— 同一 (name,args) 重复调用只回放缓存 + 警告；
  M2  强制交付兜底链 —— 预算耗尽时依次：最后一次 check_answer 草稿 > 截断残稿按句边界 salvage；
  M4  工具前置门 —— 未调用 read_material 就 submit_answer 一律拒收（gate_violation 计数）；
  M9  run_class 五级分类 —— ok / truncation_loop / loop_exhausted / parse_fail / gate_violation；
  W2  截断降级重试 —— finish_reason=length 时 max_tokens 1600 → 4096 并追加压缩指令，
      第 2 次追加骨架指令，第 3 次起不再放大预算；截断的 tool_call 不执行，正文进 salvage 候选；
  recover_tool_call —— 从纯文本里恢复被误渲染的 {"name":..,"arguments":..} / <tool_call>；
  幂等 —— --limit / --ids / --overwrite（默认跳过已有非空 output.md）。

S1 与 S3 的差异（本 runner 专属）：
  * 单条载荷不是「一份会议材料」，而是 documents（0 或 1 份政策原文，53 条里只有 5 条有）+ context（问题背景，13–34 字）；
  * 交付物是 150–600 字的群众问答正文（纯文本；篇幅按 sub_scenario 分档、仅作提示），不是结构化纪要；
  * 自检工具 check_answer 只做确定性 lint（篇幅/数字出处/文件名出处/无条件结论），不含实体白名单；
  * 金标 gold_answer 全程不可见，lint 只用 documents ∪ context 作溯源基准
    （口径说明：这就是「材料∪context∣官方问答背景」的可判定实现；46/53 条无政策原文，
     该口径会把具体数字/文件名一律判为「材料外」，见文件末尾 NOTE）。

产物：runs/s1-v1/<id>/{trajectory.json, output.md, meta.json}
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
OUT_ROOT = DIR / "runs" / "s1-v1"
ITEMS_FILE = "s1-eval-set-v1.jsonl"

# ---------------------------------------------------------------- 提示词
SYSTEM = """你是政府门户网站的政策问答助手，面向群众用简明问答的方式解答政策问题。

工作流程（必须遵守）：
1. 先调用 read_material 取回本条问答的材料（政策原文，可能没有）与问题背景；拿到材料之前不要作答。
2. 只依据 read_material 返回的材料，以及可公开核验的政策常识回答；材料之外的具体数字、年份、文件名、时限一律不得编造。
3. 起草答复后调用 check_answer 自检（篇幅、数字出处、文件名出处、有无无条件结论），按问题清单修正，最多 2 次。
4. 定稿时调用 submit_answer 提交最终答复，调用后任务结束。

答什么、不答什么：
- 材料与背景不足以支撑确定结论时，要说明哪些环节需要核实、向哪个部门核实，不得给出「能/可以/直接办理」一类无条件结论。
- 具体条件、比例、时限、材料清单核实不了的，不要写成确定结论；写明「建议向 XX 部门核实」或「以官方答复为准」。
- 引用文件名只用材料里出现过的，或确属可公开核验的正式名称；不要杜撰《XX办法》《XX通知》。
- 不要编造咨询电话、办理窗口地址、收费金额。

写作要求：
- 篇幅约 150–600 字：材料清单、条款查询类可以紧凑到 150 字左右，其余把条件、材料、办理渠道说清，不超过 600 字。
- 不要 markdown（不要 #、**、- 列表、代码块、表格），用连贯的中文段落。
- 语体平实，不用「本机关」「兹」等公文腔，也不要给法条编号。"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_material",
            "description": "取回本条问答的材料：政策原文（可能没有）+ 问题背景 + 作答提示。必须第一步调用。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_answer",
            "description": "对答复草稿做确定性自检（篇幅提示 / 数字出处 / 文件名出处 / 无条件结论 / markdown），返回问题清单与提示或「通过」。最多 2 次。",
            "parameters": {
                "type": "object",
                "properties": {"draft": {"type": "string", "description": "待检查的答复正文"}},
                "required": ["draft"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_answer",
            "description": "提交最终答复正文（纯文本，参考 150–600 字），调用后任务结束。",
            "parameters": {
                "type": "object",
                "properties": {"answer": {"type": "string", "description": "最终答复正文"}},
                "required": ["answer"],
            },
        },
    },
]

DEDUP_WARN = "（警告：与第{step}步调用完全相同，请勿重复调用；若无新内容请直接 submit_answer 提交）"
# lead 裁决 2：篇幅只作提示（不阻断、不影响「通过」），下限按 sub_scenario 分档
LEN_MIN_BY_SUB = {"材料清单": 150, "政策条款查询": 150}
LEN_MIN_DEFAULT = 200
LEN_MAX = 600
GATE_ERR = "错误：未调用 read_material 取回材料，禁止提交。请先调用 read_material。"
CHECK_LIMIT = 2
CHECK_LIMIT_MSG = ("自检次数已达上限（2 次），不再接受 check_answer。"
                   "请根据此前的问题清单直接修正并 submit_answer。")
SCHEMA_ERR = ('错误：submit_answer 需要 {"answer": "答复正文"} 形式的非空纯文本，'
              "请按 schema 重新提交。")

# ---------------------------------------------------------------- 数字/文本口径
NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
QUOTED_DOC = re.compile(r"《([^》]{1,40})》")
# 行首枚举编号（1. / （1） / 一、），剥离后再做数字溯源，避免把序号当材料外数字
ENUM_PREFIX = re.compile(
    r"(?m)^[ \t]*(?:\d{1,2}[.、)）]|[（(]\d{1,2}[)）]|[一二三四五六七八九十]{1,3}[、.．])")
SENT_SPLIT = re.compile(r"[。；！？\n]+")
PUNCT = re.compile(r"[\s，。、；：（）()《》〈〉‘’“”\"'!！?？,.．;:~～\-—_]+")

# 无条件确定结论（答非所问的"拍胸脯"表述）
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
# 核实/存疑表述（用来判定"没有给无条件结论"）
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
# lead 裁决 3：不再把「能/可以+办理」一刀切判成无条件结论，只认明确的无条件表述
# （CERTAINTY_PAT）；先给出缴费年限/前置条件再答「可以办理」属合格答复。


def flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def norm_num(s: str) -> str:
    return (s or "").rstrip("%％").lstrip("0") or "0"


def numbers_in(text: str) -> set:
    """数字集合（归一：去 % 与前导 0），先剥离行首枚举编号。"""
    return {norm_num(x) for x in NUM_RE.findall(ENUM_PREFIX.sub("", text or ""))}


def build_material(item: dict) -> tuple:
    """返回 (read_material 的返回文本, has_docs, doc_chars)。"""
    docs = item["input"].get("documents") or []
    ctx = item["input"].get("context") or ""
    parts = []
    if docs:
        parts.append("【政策原文材料】")
        for d in docs:
            title = d.get("title") or d.get("doc_id") or "（无标题）"
            parts.append(f"《{title}》\n{d.get('text') or ''}")
    else:
        parts.append("【政策原文材料】本条无政策原文材料，仅有用户提问背景，"
                     "请谨慎回答，不确定的不得给出确定结论。")
    parts.append("【问题背景】" + ctx)
    parts.append("【提示】金标不可见；材料之外的具体数字/年份/文件名不得编造。")
    text = "\n\n".join(parts)
    return text, bool(docs), sum(len(d.get("text") or "") for d in docs)


def lint_answer(draft: str, item: dict) -> str:
    """确定性 lint，返回问题清单（分「问题」/「提醒」两档）或「通过」。"""
    raw = draft or ""
    body = flat(ENUM_PREFIX.sub("", raw))
    allowed_nums = numbers_in((item["input"].get("context") or "")) | numbers_in(
        "\n".join((d.get("text") or "") for d in (item["input"].get("documents") or [])))
    allowed_text = PUNCT.sub("", "".join(
        [item["input"].get("context") or ""]
        + [(d.get("title") or "") + (d.get("text") or "")
           for d in (item["input"].get("documents") or [])]))

    problems, notes, tips = [], [], []
    n = len(body)
    # lead 裁决 2：篇幅降级为提示（不阻断、不影响「通过」判定），下限按 sub_scenario 分档
    min_len = LEN_MIN_BY_SUB.get(item.get("sub_scenario") or "", LEN_MIN_DEFAULT)
    if n < min_len:
        tips.append(f"篇幅偏短（{n} 字），本条参考下限 {min_len} 字（上限 {LEN_MAX} 字）；"
                    "篇幅只是提示，不影响提交，可酌情补齐条件与办理渠道")
    elif n > LEN_MAX:
        tips.append(f"篇幅偏长（{n} 字），参考区间 {min_len}–{LEN_MAX} 字；"
                    "篇幅只是提示，不影响提交，可压缩到一段问答")

    bad_nums = sorted(numbers_in(raw) - allowed_nums, key=lambda x: (len(x), x))
    if bad_nums:
        notes.append("材料外数字：" + "、".join(bad_nums[:10])
                     + "。材料与问题背景中查不到这些数字（金标不可见，无法确认）："
                       "请改写成不带具体数值的表述，或注明「以官方答复为准」。")

    ghost_docs = [f"《{x}》" for x in dict.fromkeys(QUOTED_DOC.findall(raw))
                  if PUNCT.sub("", x) not in allowed_text]
    if ghost_docs:
        notes.append("材料外文件名：" + "、".join(ghost_docs[:6])
                     + "。材料与问题背景中没有出处，请确认是正式文件名，否则删除。")

    # 不可回答类：不得给「能/可以/办理」的无条件确定结论
    if "不可" in (item.get("sub_scenario") or ""):
        bad_sents = []
        for s in SENT_SPLIT.split(raw):
            s = s.strip()
            if not s:
                continue
            hit_cert = any(p.search(s) for p in CERTAINTY_PAT)
            hedged = any(p.search(s) for p in HEDGE_PAT)
            if hit_cert and not hedged:
                bad_sents.append(s[:40])
        if bad_sents:
            problems.append("疑似无条件确定结论：" + "；".join(f"「{s}」" for s in bad_sents[:3])
                            + "。本条材料不足以支撑确定结论，请改为说明需核实的事项与部门")

    if re.search(r"\*\*|```|(?m:^#{1,6}\s)|(?m:^\s*[-*]\s)", raw):
        problems.append("出现 markdown 标记（#、**、- 列表或代码块），请改为连贯中文段落")

    if not problems and not notes:
        head = "通过"
        return head if not tips else head + "\n\n提示：\n" + "\n".join(
            f"{i}. {t}" for i, t in enumerate(tips, 1))
    out = []
    if problems:
        out.append("问题：\n" + "\n".join(f"{i}. {p}" for i, p in enumerate(problems, 1)))
    if notes:
        out.append("提醒（材料外内容，不能确认）：\n"
                   + "\n".join(f"{i}. {p}" for i, p in enumerate(notes, 1)))
    if tips:
        out.append("提示：\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(tips, 1)))
    return "\n\n".join(out)


# ---------------------------------------------------------------- 网络 / 恢复
def post(payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def recover_tool_call(text: str):
    """从纯文本里恢复被误渲染的 tool_call（与 v4 同规则）。"""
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
        text = re.sub(r"<tool_call>.*", "", text, flags=re.S).strip()
        cut = max(text.rfind("。"), text.rfind("；"))
        if cut > 0:
            return text[: cut + 1].strip()
    return ""


def clean_answer(raw) -> str:
    """提交件清洗：去代码围栏、去「答：」前缀、去行首 markdown 号，压掉多余空行。"""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    s = re.sub(r"```[a-zA-Z]*", "", s).strip("`").strip()
    s = re.sub(r"^(?:答复|回答|答|answer)\s*[:：]\s*", "", s, flags=re.I)
    s = re.sub(r"(?m)^\s*[-*]\s+", "", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# ---------------------------------------------------------------- 主回路
def run_item(item: dict, max_steps: int = 8) -> dict:
    material_text, has_docs, doc_chars = build_material(item)
    query = item["query"]
    qa_site = item["input"].get("qa_site") or "政府门户网站政策问答"

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content":
            f"问答站点：{qa_site}\n群众提问：{query}\n\n"
            f"请先调用 read_material 取回材料与问题背景，再作答。"},
    ]
    traj, final, steps = [], "", 0
    checks = 0
    # --- 状态 ---
    seen_calls = {}            # M1
    dedup_hits = 0
    read_ok = False            # M4
    gate_blocked_count = 0
    last_draft = ""            # M2: 最后一次 check_answer 的草稿
    submitted = False
    force_delivered = False
    final_source = "none"
    recovered_calls = 0
    any_valid_call = False     # M9
    truncation_steps = 0
    degraded = False
    salvage_candidates = []
    lint_passed = None
    lint_last = ""
    no_material_noticed = False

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
                                 "上次输出被截断。请压缩：总篇幅 400 字以内，一段话说完，"
                                 "保留结论与办理渠道。"})
            elif truncation_steps == 2:
                messages.append({"role": "user", "content":
                                 "只写要点：结论一句 + 办理渠道一句，总篇幅 200 字左右。"})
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
                final = clean_answer(text)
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

            # M1 调用签名去重（submit_answer 豁免）
            if name != "submit_answer" and sig in seen_calls:
                first_step, cached = seen_calls[sig]
                dedup_hits += 1
                result = cached + DEDUP_WARN.format(step=first_step)
                traj.append({"step": steps, "tool": name,
                             "dedup_hit": True, "same_as_step": first_step})
                if name == "check_answer":
                    checks += 1
                    d = clean_answer(args.get("draft", ""))
                    if d:
                        last_draft = d
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "name": name, "content": result})
                continue

            if name == "read_material":
                result = material_text
                read_ok = True
                no_material_noticed = not has_docs
            elif name == "check_answer":
                checks += 1
                draft = args.get("draft", "")
                if not isinstance(draft, str):
                    draft = json.dumps(draft, ensure_ascii=False)
                if len(flat(draft)) >= 30:
                    last_draft = clean_answer(draft)
                if checks > CHECK_LIMIT:
                    result = CHECK_LIMIT_MSG
                else:
                    result = lint_answer(draft, item)
                    lint_last = result
                    lint_passed = result.startswith("通过")
            elif name == "submit_answer":
                # M4 前置门：未读过材料禁止提交
                if not read_ok:
                    gate_blocked_count += 1
                    traj.append({"step": steps, "tool": name, "gate_blocked": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": GATE_ERR})
                    continue
                answer = clean_answer(args.get("answer", ""))
                if not answer:
                    traj.append({"step": steps, "tool": name, "schema_rejected": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": SCHEMA_ERR})
                    continue
                final = answer
                final_source = "submit_answer"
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
            final_source = "last_check_answer"
            traj.append({"step": "forced", "action": "submit_answer",
                         "reason": "budget_exhausted"})
        else:
            salvaged = salvage_text(salvage_candidates)
            if salvaged:
                final = clean_answer(salvaged)
                degraded = True
                final_source = "salvage"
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
            # S1 专属
            "has_documents": has_docs,
            "sub_scenario": item.get("sub_scenario", ""),
            "lint_passed": lint_passed,
            "lint_last": lint_last[:600],
            "no_material_noticed": no_material_noticed}


def smoke_order(items: list) -> list:
    """冒烟取样顺序：1 条不可回答 + 1 条带政策原文 + 1 条普通（按文件顺序各取首条）。"""
    def first(pred, pool):
        return next((i for i in pool if pred(i)), None)

    picked, seen = [], set()
    for pred in (
        lambda i: "不可" in (i.get("sub_scenario") or ""),
        lambda i: bool(i["input"].get("documents")),
        lambda i: not i["input"].get("documents") and "不可" not in (i.get("sub_scenario") or ""),
    ):
        it = first(lambda x: pred(x) and x["id"] not in seen, items)
        if it:
            picked.append(it)
            seen.add(it["id"])
    return picked + [i for i in items if i["id"] not in seen]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default=ITEMS_FILE)
    ap.add_argument("--origin", default="")
    ap.add_argument("--overwrite", action="store_true",
                    help="重跑已有非空产物的条目（默认跳过）")
    ap.add_argument("--smoke", action="store_true",
                    help="按「1 条不可回答 + 1 条带政策原文 + 1 条普通」重排取样，"
                         "配合 --limit 3 得到冒烟三元组（默认文件顺序的 --limit 3 不含这两类）")
    args = ap.parse_args()

    src = DIR / args.items_file
    items = [json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip()]
    if args.smoke:
        items = smoke_order(items)
    if args.origin:
        items = [i for i in items if i.get("origin") == args.origin]
    if args.ids:
        want = set(args.ids.split(","))
        items = [i for i in items if i["id"] in want]
    if args.limit:
        items = items[: args.limit]

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    print(f"开始 S1 agent 评测：{len(items)} 条（out={OUT_ROOT}）")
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
            "provenance": item.get("provenance", {}),
            "run_class": res["run_class"],
            "dedup_hits": res["dedup_hits"],
            "gate_blocked_count": res["gate_blocked_count"],
            "force_delivered": res["force_delivered"],
            "recovered_calls": res["recovered_calls"],
            "truncation_steps": res["truncation_steps"],
            "degraded": res["degraded"],
            # v4 对齐位：S1 无实体白名单，用「材料数字白名单规模」占位同名字段语义
            "structured_ok": res["submitted"],
            "submitted": res["submitted"],
            "final_source": res["final_source"],
            # S1 专属
            "sub_scenario": res["sub_scenario"],
            "has_documents": res["has_documents"],
            "lint_passed": res["lint_passed"],
            "lint_last": res["lint_last"],
            "no_material_noticed": res["no_material_noticed"],
        }
        (d / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        if res["final"]:
            ok += 1
        print(f"[{n}/{len(items)}] {item['id']}  steps={res['steps']} checks={res['checks']} "
              f"chars={len(res['final'])} {meta['elapsed_s']}s run_class={res['run_class']}"
              f" sub={res['sub_scenario']}"
              f"{' docs=' + str(res['material_chars']) if res['has_documents'] else ' nodocs'}"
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
# NOTE（口径取舍，lead 已于 2026-11-28 裁决）：
#   d1 lint 的溯源基准维持 documents ∪ context（只提醒不阻断）。53 条里 46 条 documents 为空、
#      context 仅 13–34 字，因此「15个工作日」「6个月」这类金标事实会被判「材料外数字」，
#      与评分器 r_fact 方向相反——这是 S1 大多数条目无材料的现实，接受。
#   d2 篇幅降级为提示、不阻断，下限按 sub_scenario 分档（材料清单/政策条款查询 150 字，
#      其余 200 字），上限 600 字；lint 返回「通过 + 提示」，不影响 lint_passed。
#   d3 不再把「能/可以+办理」一刀切判成无条件结论（原 ABILITY_PAT 已移除）：先给出缴费年限、
#      前置条件再答「可以办理」属合格答复；只认「到龄即可/直接办理/一定可以/无需…即可」这类
#      明确无条件表述，且要求同句无核实表述。
