# -*- coding: utf-8 -*-
"""S2 公文初稿评测 —— agent 运行器（机关文书起草助手形态）。

与 `run_agent_eval_v4.py` 对齐的机制（全部保留）：
  M1 调用签名去重（同参重复调用按缓存返回 + 警告）
  M2 强制交付（预算耗尽时用最后一次 check_draft 草稿 / 截断残稿兜底成稿）
  M4 前置门（未 read_material 不允许 submit_doc）
  M9 run_class 五级分类（ok / loop_exhausted / parse_fail / gate_violation / truncation_loop）
  截断降级重试（finish_reason=length → 放大 max_tokens → 追加压缩指令 → salvage）
  recover_tool_call（tool_call 被渲染成文本时的恢复）
  幂等参数（已有非空 output.md 默认跳过，--overwrite 重跑）

S2 专用工具回路：read_material（必须首调）→ check_draft（lint，最多 2 次）→ submit_doc（终稿）。

口径同源：白名单 / 要素检查 / 引用真实性 / 文号 / 数字溯源全部 import 自
`score_s2_eval.py`（该模块再复用 `score_agent_eval_v3` 的 normalize_org / org_hit / ORG），
保证「check_draft 自检口径 == 评分器口径」。

产物：runs/s2-v1/<id>/{trajectory.json, output.md, meta.json}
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

from score_s2_eval import (  # noqa: E402
    LEN_BAND_LO, LEN_BAND_HI, citation_check, context_has_date, element_checks, flat,
    item_material, item_whitelist, number_check, pcode_check, split_title,
)

ENDPOINT = "http://127.0.0.1:6017/v1/chat/completions"
MODEL = "moe-a3b"
OUT_ROOT = DIR / "runs" / "s2-v1"

# ---------------------------------------------------------------- 提示词
SYSTEM = """你是机关文书起草助手，任务是按「起草任务单」起草一份完整公文初稿。

工作方式（必须遵守）：
1. 先调用 read_material 取回参考材料全文、起草任务单与【白名单】。不要凭空作答；read_material 必须是第一步。
2. 按任务单要求的要素起草：文种、发文机关、主送机关、事由、正文结构（是否分条、约几条）、落款（署名 + 成文日期）。
3. 起草后调用 check_draft 自检（draft 填**完整正文纯文本**）；按它给的问题清单定向修改，最多 2 次。
4. 定稿后调用 submit_doc 提交终稿（doc 填完整正文纯文本），提交后任务结束。

实体锁（硬性约束）：
- 只可引用【白名单】内的文件名与文号。写到「依据…」时，必须用参考材料里真实存在的文件名（加书名号）与文号（〔〕号）。
- 没有参考材料、或材料里没有的文件名/文号，一律不写；宁可只写「根据有关政策规定」，也不要编造。
- 数字必须来自参考材料或任务单；材料没有的数字（数量、金额、面积、户数等）不要编，也不要留「XX」占位符，改写定性表述。
- 不确定的单位、人名、时限、文号，一律不写。
- 任务单没给本文文号时，标题下不要自拟「〔年份〕X号」文号行。

公文体例：
- 通知：标题「发文机关+关于+事由+的通知」；主送机关顶格、以冒号收尾；正文按「一、二、三」分条（任务单说"不分条或少量分条"就不硬分条）；结尾可写「特此通知」。
- 请示：主送单一机关；正文先写请示缘由与事实依据，再写具体请求事项；结尾必须有明确得体的请示语（如「妥否，请批示。」「特此请示。」）；一文一事。
- 意见：标题+主送+分条意见（一、二、三；条内可用（一）（二））；末条为组织实施要求。
- 批复：引述来文（「你省《…的请示》（文号）收悉」）→「现批复如下：」→ 分条批复意见。
- 函：标题+主送+事项缘由+分条答复或商洽事项；结尾可用「特此函告」「请予支持」。
- 报告：标题+主送+分条汇报；结尾「特此报告」。
- 一律不要 markdown（不要 # 标题、不要 ** 加粗、不要 - 项目符号、不要代码围栏）；正文用纯文本分段，分条用「一、」「（一）」，落款另起两行。
- 篇幅参照任务单与参考材料，正文完整，不要写「（略）」「待补充」。"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_material",
            "description": "取回参考材料全文、起草任务单与实体【白名单】（可引用文件名/文号/机构/数字）。必须第一步调用。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_draft",
            "description": "对公文草稿做确定性自检：任务单要素逐项检查、引用文件名/文号真实性、数字溯源、篇幅、公文体例。返回问题清单。最多 2 次。",
            "parameters": {
                "type": "object",
                "properties": {
                    "draft": {"type": "string", "description": "待检查的完整公文正文纯文本"},
                },
                "required": ["draft"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_doc",
            "description": "提交公文终稿（完整正文纯文本），调用后任务结束。",
            "parameters": {
                "type": "object",
                "properties": {
                    "doc": {"type": "string", "description": "最终公文正文纯文本（标题、主送、正文、落款齐全）"},
                },
                "required": ["doc"],
            },
        },
    },
]

DEDUP_WARN = "（警告：与第{step}步调用完全相同，请勿重复调用；若无新内容请直接 submit_doc 提交）"
GATE_ERR = ("错误：未调用 read_material 取回材料，禁止提交。请先调用 read_material。")
CHECK_LIMIT = 2
CHECK_LIMIT_MSG = ("自检次数已达上限（2 次），不再接受 check_draft。"
                   "请根据此前的问题清单直接修正并 submit_doc。")
SCHEMA_ERR = ("错误：submit_doc 需要参数 {\"doc\": 完整公文正文纯文本}，"
              "正文长度至少 80 字，请按 schema 重新提交。")
MIN_DOC_CHARS = 80
SALVAGE_MIN = 40   # 兜底截取的最短可用长度：更短的残句不当成稿交付（记为空输出）

# ---------------------------------------------------------------- 白名单展示
def whitelist_text(wl: dict) -> str:
    nums = wl["numbers"]
    return (
        "\n\n【白名单】（只可引用以下实体；不在其中的，一律不要写）\n"
        "可引用文件名：《{names}》\n"
        "可引用文号：{pcodes}\n"
        "机构：{orgs}\n"
        "数字（{nn} 个）：{nums}"
    ).format(
        names="》《".join(wl["names"]) or "（无，禁止写任何文件名）",
        pcodes="、".join(wl["pcodes"]) or "（无，禁止自拟任何文号）",
        orgs="、".join(wl["orgs"]) or "（无）",
        nn=len(nums),
        nums="、".join(nums) or "（无）",
    )


def material_block(item: dict, wl: dict) -> str:
    material = item_material(item)
    ctx = (item.get("input") or {}).get("context") or ""
    docs = (item.get("input") or {}).get("documents") or []
    if docs:
        parts = ["【参考材料】共 {0} 份，合计 {1} 字".format(len(docs), len(flat(material)))]
        for i, d in enumerate(docs, 1):
            parts.append("── 材料{0}：《{1}》（{2} 字）──\n{3}".format(
                i, d.get("title") or "（无标题）", len(flat(d.get("text") or "")),
                d.get("text") or ""))
        body = "\n\n".join(parts)
    else:
        body = ("【参考材料】（本次任务无参考材料：依据只在起草任务单中给出，"
                "不得引用任何文件名或文号）")
    return (body + "\n\n【起草任务单】\n" + ctx + whitelist_text(wl))


# ---------------------------------------------------------------- lint（check_draft）
def lint_draft(draft: str, item: dict, wl: dict, gold_len: int = 0) -> str:
    """确定性自检，返回问题清单（供模型定向修正）。与评分器同源同口径。"""
    d = (draft or "").strip()
    if not d:
        return "错误：draft 为空。请把完整公文正文放进 draft。"
    if len(flat(d)) < MIN_DOC_CHARS:
        return "错误：draft 只有 {0} 字，过短，请写出完整公文（标题+主送+正文+落款）。".format(len(flat(d)))

    issues = []

    # ① 任务单要素逐项检查（按文种映射，见 score_s2_eval.element_checks）
    #     豁免要素（hit=None）不报：无材料请示的「含数量/金额」、0042/0045 的请示语
    elems = element_checks(d, item, wl)
    missing = [e["element"] for e in elems if e["hit"] is False]
    if missing:
        issues.append("缺少任务单要求的要素：" + "、".join(missing))

    # ② 引用真实性
    cite = citation_check(d, wl)
    if cite["ghost_citations"]:
        issues.append("引用文件不在参考材料中：" + "、".join(
            "《{0}》".format(c) for c in cite["ghost_citations"][:5])
            + "。请只引用【白名单】内的文件名，或删去该引用")

    # ⑤ 不得虚构文号（正文文号必须在白名单；标题下不得自拟本文文号）
    pc = pcode_check(d, wl)
    if pc["pcode_ghosts"]:
        issues.append("文号不在参考材料与任务单中，疑似虚构：" + "、".join(
            pc["pcode_ghosts"][:5]) + "。请只写【白名单】内的文号")
    if pc["own_pcode_in_title"]:
        issues.append("标题下不要自拟本文文号（任务单未给出本文文号）："
                      + "、".join(pc["own_pcode_in_title"][:3])
                      + "。若需体现依据文号，请写在正文「根据《…》（文号）」句中")

    # ③ 数字溯源（不引入 gold，只用材料/任务单/query）；任务单未给成文日期时摘出落款日期行
    num = number_check(d, wl, gold="", with_gold=False,
                       ignore_sign_date=not context_has_date(item))
    if num["num_bad"]:
        issues.append("以下数字在参考材料与任务单中均无出处，疑似编造：" + "、".join(
            num["num_bad"][:8]) + "。请改用材料中的数字，或改为定性表述")

    # ④ 篇幅（对照 gold 长度的 0.3–2 倍，仅提示不阻断；带与评分器同一对常量）
    n = len(flat(d))
    if gold_len:
        lo, hi = int(gold_len * LEN_BAND_LO), int(gold_len * LEN_BAND_HI)
        if n < lo:
            issues.append("篇幅偏短：当前 {0} 字，参考篇幅约 {1}–{2} 字。"
                          "请把分条要求写充分（每条 1–3 句）".format(n, lo, hi))
        elif n > hi:
            issues.append("篇幅偏长：当前 {0} 字，参考篇幅约 {1}–{2} 字，请精简".format(n, lo, hi))

    # 体例
    if "```" in d or re.search(r"(?m)^\s*#{1,6}\s", d) or re.search(r"(?m)^\s*[-*]\s", d):
        issues.append("不要使用 markdown（# 标题 / ** 加粗 / - 项目符号 / 代码围栏）")
    if item.get("sub_scenario") == "请示":
        body = "\n".join(split_title(d)[1].split("\n"))
        if not re.search(r"妥否|当否|特此请示|专此请示|以上请示|请示如下|请批示|请批复|盼复|恳请批复", body):
            issues.append("请示缺请示语：结尾须有明确得体的请示语（如「妥否，请批示。」）")

    return "通过" if not issues else "；".join(dict.fromkeys(issues))


def draft_meta(draft: str, item: dict, wl: dict) -> dict:
    """提交/兜底时记录的确定性画像（不阻断，只入库）。"""
    elems = element_checks(draft, item, wl)
    cite = citation_check(draft, wl)
    pc = pcode_check(draft, wl)
    num = number_check(draft, wl, gold="", with_gold=False,
                       ignore_sign_date=not context_has_date(item))
    return {
        "elements_missing": [e["element"] for e in elems if not e["hit"]],
        "citations": cite["citations"],
        "ghost_citations": cite["ghost_citations"],
        "pcode_fabricated": pc["pcode_fabricated"],
        "pcode_ghosts": pc["pcode_ghosts"],
        "num_bad": num["num_bad"],
    }


# ---------------------------------------------------------------- 网络 / 恢复
def post(payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def recover_tool_call(text: str):
    """从纯文本里恢复被误渲染的 tool_call（v4 同款）。"""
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
    """从残稿/正文按中文句子边界（。；）截取完整前缀（v4 同款）。"""
    for text in candidates:
        if not text:
            continue
        text = re.sub(r"<tool_call>.*", "", text, flags=re.S).strip()
        cut = max(text.rfind("。"), text.rfind("；"))
        if cut > 0:
            return text[: cut + 1].strip()
    return ""


# ---------------------------------------------------------------- 主回路
def run_item(item: dict, max_steps: int = 8) -> dict:
    material = item_material(item)
    context = (item.get("input") or {}).get("context") or ""
    query = item.get("query") or ""
    kind = item.get("sub_scenario") or ""
    wl = item_whitelist(item)
    gold_len = len(flat((item.get("expected") or {}).get("gold_answer") or ""))

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content":
            "文种：{0}\n\n【起草任务单】\n{1}\n\n任务：{2}\n\n"
            "请先调用 read_material 取回参考材料与白名单，再起草、check_draft、submit_doc。"
            .format(kind, context, query)},
    ]
    traj, final, steps = [], "", 0
    checks = 0
    # M1 / M2 / M4 / M9 状态
    seen_calls = {}
    dedup_hits = 0
    read_ok = False
    gate_blocked_count = 0
    last_draft = ""
    submitted = False
    force_delivered = False
    recovered_calls = 0
    any_valid_call = False
    # W2 截断状态
    truncation_steps = 0
    degraded = False
    salvage_candidates = []
    submit_snapshot = None

    max_tokens = 3000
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
            # 截断的 tool_call 一律不执行（与 v4 一致）
            if truncation_steps == 1:
                max_tokens = 6000
                messages.append({"role": "user", "content":
                                 "上次输出被截断。请把正文控制在 2000 字以内，"
                                 "分条每条 1–2 句，落款简洁，不要重复。"})
            elif truncation_steps == 2:
                messages.append({"role": "user", "content":
                                 "仍然过长。只写骨架：标题 + 主送 + 4 条以内正文（每条一句）+ 落款。"})
            continue

        if not calls:
            text = content.strip()
            rec = recover_tool_call(text)
            if rec:
                recovered_calls += 1
                traj.append({"step": steps, "recovered": True,
                             "recovered_tool_call": rec["name"]})
                calls = [{"id": "rec-{0}".format(steps), "type": "function",
                          "function": {"name": rec["name"],
                                       "arguments": json.dumps(rec["args"], ensure_ascii=False)}}]
                messages.append({"role": "assistant", "content": ""})
            elif "<tool_call" in text or len(flat(text)) < MIN_DOC_CHARS:
                traj.append({"step": steps, "note": "无效输出，重试", "content": text[:120]})
                messages.append({"role": "user", "content": "不要输出工具调用文本，请直接调用工具。"})
                continue
            else:
                # 模型把成稿直接写在 content 里：按终稿收（并记 gate 状态）
                final = text
                salvage_candidates.insert(0, text)
                traj.append({"step": steps, "inline_final": True})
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

            # M1 签名去重（submit_doc 豁免）
            if name != "submit_doc" and sig in seen_calls:
                first_step, cached = seen_calls[sig]
                dedup_hits += 1
                traj.append({"step": steps, "tool": name,
                             "dedup_hit": True, "same_as_step": first_step})
                if name == "check_draft":
                    checks += 1
                    if args.get("draft"):
                        last_draft = args["draft"]
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "name": name, "content": cached + DEDUP_WARN.format(step=first_step)})
                continue

            if name == "read_material":
                result = material_block(item, wl)
                read_ok = True
            elif name == "check_draft":
                checks += 1
                if args.get("draft"):
                    last_draft = args["draft"]
                if checks > CHECK_LIMIT:
                    result = CHECK_LIMIT_MSG
                else:
                    result = lint_draft(args.get("draft", ""), item, wl, gold_len)
                    traj.append({"step": steps, "tool": name,
                                 "lint_ok": result.startswith("通过"),
                                 "lint": result[:600]})
            elif name == "submit_doc":
                # M4 前置门：未读过材料禁止提交
                if not read_ok:
                    gate_blocked_count += 1
                    traj.append({"step": steps, "tool": name, "gate_blocked": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": GATE_ERR})
                    continue
                doc = args.get("doc") if isinstance(args, dict) else None
                if not isinstance(doc, str) or len(flat(doc)) < MIN_DOC_CHARS:
                    traj.append({"step": steps, "tool": name, "schema_rejected": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": SCHEMA_ERR})
                    continue
                final = doc.strip()
                submit_snapshot = draft_meta(final, item, wl)
                traj.append({"step": steps, "tool": name, "submitted": True,
                             "chars": len(flat(final)),
                             "elements_missing": submit_snapshot["elements_missing"],
                             "ghost_citations": submit_snapshot["ghost_citations"],
                             "pcode_ghosts": submit_snapshot["pcode_ghosts"]})
                result = "已提交。"
                done = True
                submitted = True
            else:
                result = "未知工具 {0}".format(name)
            seen_calls.setdefault(sig, (steps, result))
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                             "name": name, "content": result})
        if done:
            break

    # ---------- M2 预算耗尽兜底链 ----------
    if not submitted and not final:
        if len(flat(last_draft)) >= MIN_DOC_CHARS:
            final = last_draft.strip()
            force_delivered = True
            submit_snapshot = draft_meta(final, item, wl)
            traj.append({"step": "forced", "action": "submit_doc",
                         "reason": "budget_exhausted_use_last_draft"})
        else:
            salvaged = salvage_text(salvage_candidates)
            if len(flat(salvaged)) >= SALVAGE_MIN:
                final = salvaged
                degraded = True
                submit_snapshot = draft_meta(final, item, wl)
                traj.append({"step": "forced", "action": "salvage",
                             "reason": "budget_exhausted_no_draft",
                             "salvaged_chars": len(salvaged)})

    # ---------- M9 分类（与 v4 同序同义）----------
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

    if submit_snapshot is None:
        submit_snapshot = draft_meta(final, item, wl) if final else {}
    return {
        "id": item["id"],
        "sub_scenario": kind,
        "steps": steps,
        "checks": checks,
        "final": final,
        "trajectory": traj,
        "material_chars": len(flat(material)),
        "run_class": run_class,
        "dedup_hits": dedup_hits,
        "gate_blocked_count": gate_blocked_count,
        "force_delivered": force_delivered,
        "recovered_calls": recovered_calls,
        "submitted": submitted,
        "truncation_steps": truncation_steps,
        "degraded": degraded,
        "read_material_ok": read_ok,
        "whitelist_size": (len(wl["names"]) + len(wl["pcodes"])
                           + len(wl["orgs"]) + len(wl["numbers"])),
        "structured_ok": submitted,
        "delivery": ("submitted" if submitted else
                     "forced" if force_delivered else
                     "salvaged" if degraded else "none"),
        "submit_snapshot": submit_snapshot,
    }


# ---------------------------------------------------------------- CLI
# 冒烟轮转顺序：通知/请示/函 是冒烟指定文种，其后按配额补 意见/批复/报告
SMOKE_ORDER = ("通知", "请示", "函", "意见", "批复", "报告")


def pick_items(items: list, args) -> list:
    """定向选取：--ids/--origin/--kinds 过滤；--limit 按文种轮转取样。

    轮转目的：`--limit 3` 默认就取到 通知 1 + 请示 1 + 函 1（任务指定的冒烟组合），
    而不是把 3 条全落在文件开头连排的通知上。
    """
    if args.ids:
        want = set(args.ids.split(","))
        return [i for i in items if i["id"] in want]
    if args.origin:
        items = [i for i in items if i.get("origin") == args.origin]
    if args.kinds:
        want = [k for k in args.kinds.split(",") if k]
        items = [i for i in items if i.get("sub_scenario") in want]
    if not args.limit:
        return items
    buckets, order = {}, []
    for it in items:
        k = it.get("sub_scenario")
        if k not in buckets:
            buckets[k] = []
            order.append(k)
        buckets[k].append(it)
    base_index = {k: i for i, k in enumerate(order)}
    order.sort(key=lambda k: (SMOKE_ORDER.index(k) if k in SMOKE_ORDER else len(SMOKE_ORDER),
                              base_index[k]))
    picked, i = [], 0
    while len(picked) < args.limit:
        added = False
        for k in order:
            if i < len(buckets[k]) and len(picked) < args.limit:
                picked.append(buckets[k][i])
                added = True
        if not added:
            break
        i += 1
    return picked


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--kinds", default="", help="文种过滤，逗号分隔（通知,请示,函…）")
    ap.add_argument("--items-file", default="s2-eval-set-v1.jsonl")
    ap.add_argument("--origin", default="")
    ap.add_argument("--out-root", default=str(OUT_ROOT))
    ap.add_argument("--overwrite", action="store_true",
                    help="重跑已有非空产物的条目（默认跳过，幂等）")
    args = ap.parse_args()

    src = DIR / args.items_file
    items = [json.loads(ln) for ln in src.read_text("utf-8").splitlines() if ln.strip()]
    items = pick_items(items, args)
    out_root = Path(args.out_root)

    out_root.mkdir(parents=True, exist_ok=True)
    print("开始 S2 公文初稿评测：{0} 条（{1}）".format(
        len(items), "、".join(sorted({i.get("sub_scenario") for i in items}))))
    ok = skipped = 0
    for n, item in enumerate(items, 1):
        d = out_root / item["id"]
        out_file = d / "output.md"
        if (not args.overwrite and out_file.exists()
                and out_file.read_text("utf-8").strip()):
            skipped += 1
            ok += 1
            print("[{0}/{1}] {2}  跳过（已有产物，--overwrite 可重跑）".format(n, len(items), item["id"]))
            continue
        t0 = time.time()
        try:
            res = run_item(item)
        except Exception as exc:  # noqa: BLE001
            print("[{0}/{1}] {2} 异常 {3!r}".format(n, len(items), item["id"], exc))
            continue
        d.mkdir(parents=True, exist_ok=True)
        (d / "trajectory.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "output.md").write_text(res["final"], encoding="utf-8")
        snap = res["submit_snapshot"] or {}
        meta = {
            "id": item["id"],
            "sub_scenario": item["sub_scenario"],
            "origin": item.get("origin"),
            "steps": res["steps"],
            "checks": res["checks"],
            "final_chars": len(flat(res["final"])),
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
            "read_material_ok": res["read_material_ok"],
            "whitelist_size": res["whitelist_size"],
            "structured_ok": res["structured_ok"],
            "delivery": res["delivery"],
            "elements_missing": snap.get("elements_missing", []),
            "ghost_citations": snap.get("ghost_citations", []),
            "pcode_ghosts": snap.get("pcode_ghosts", []),
            "num_bad": snap.get("num_bad", []),
        }
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
        if res["final"]:
            ok += 1
        print("[{0}/{1}] {2} {3}  steps={4} checks={5} chars={6} {7}s run_class={8}"
              "{9}{10}{11}{12} 缺要素={13} ghost={14}".format(
                  n, len(items), item["id"], item["sub_scenario"],
                  res["steps"], res["checks"], meta["final_chars"], meta["elapsed_s"],
                  res["run_class"],
                  " force" if res["force_delivered"] else "",
                  " degraded" if res["degraded"] else "",
                  " trunc={0}".format(res["truncation_steps"]) if res["truncation_steps"] else "",
                  " gate={0}".format(res["gate_blocked_count"]) if res["gate_blocked_count"] else "",
                  snap.get("elements_missing") or "-",
                  snap.get("ghost_citations") or "-"))
    print("\n完成 {0}/{1}（跳过 {2}），产物在 {3}".format(ok, len(items), skipped, out_root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
