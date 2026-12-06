# -*- coding: utf-8 -*-
"""S5 字段抽取评测 —— agent 运行器（公文元数据抽取员形态）。

工具回路：read_material（必须首调）→ submit_extraction（JSON 结构化结果，字段=required_fields）。

与 run_s2_eval.py 同源同义的机制（全部保留）：
  M1 调用签名去重（同参重复调用按缓存返回 + 警告）
  M2 强制交付（预算耗尽时用最后一次可解析结果 / 正文 JSON 兜底成稿）
  M4 前置门（未 read_material 不允许 submit_extraction）
  M9 run_class 五级分类（ok / loop_exhausted / parse_fail / gate_violation / truncation_loop）
  截断降级重试（finish_reason=length → 放大 max_tokens → 追加压缩指令 → salvage）
  recover_tool_call（tool_call 被渲染成文本时的恢复）
  幂等参数（已有非空 output.json 默认跳过，--overwrite 重跑）
  严格单实例（runs/s5-v1/.lock，2 小时内视为占用）

口径同源：submit_extraction 的参数解析 / 字段整理 import 自 `score_s5_eval`
（coerce_extraction / parse_json_obj / FIELDS），保证「提交口径 == 评分口径」。
提示词只给原文，不给 title 元数据（doc.title 常等于金标标题，会泄漏答案）。

产物：runs/s5-v1/<id>/{trajectory.json, output.json, meta.json}
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(DIR))

from score_s5_eval import (  # noqa: E402
    FIELDS, coerce_extraction, is_null, parse_json_obj,
)

ENDPOINT = "http://127.0.0.1:6017/v1/chat/completions"
MODEL = "moe-a3b"
OUT_ROOT = DIR / "runs" / "s5-v1"

# ---------------------------------------------------------------- 提示词
SYSTEM = """你是政务办公的公文元数据抽取员。任务：从一份公文原文中逐字抽取登记台账所需的要素字段。

工作方式（必须遵守）：
1. 第一步必须调用 read_material 取回公文原文。不要凭空作答，未读原文不得提交。
2. 逐字从原文抽取字段值：只抄原文中真实出现的字，不改写、不补全、不推断、不翻译。
3. 找不到某字段时，该字段填 null（JSON null），并在 notes 里说明为什么找不到；绝不编造。
4. 抽取完成后调用 submit_extraction 提交严格 JSON 对象，键名必须与任务给出的字段名完全一致。

字段口径：
- 标题：公文标题全称，逐字照录（含标题内的《》和括号），不要在外面再包一层书名号。
- 发文字号：版头/标题下方的发文字号，如「国办发〔2026〕29号」，照录含六角括号〔〕；
  不要填网页「发布日期」「索引号」，也不要把正文里引用的其他文件文号当本文文号。
- 发文机关：发文单位全称，如「国务院」「国务院办公厅」，取自版头「发文机关」或文末落款署名。
- 成文日期：文末落款日期，统一写成 YYYY-MM-DD（如 2026年10月13日 → 2026-10-13）；
  不要用网页「发布日期」（二者常常不同）。
- 主送机关：标题与发文字号之后、顶格书写、以「：」结尾的那一行主送单位，照录分隔符
  （可能是多个单位，用「、」「，」分隔）。批复/通知/意见/函/请示/复函都有这一行；
  只有通篇确实不存在这一行时才填 null（典型是条例/规定/办法等法规，它们直接列条文）。

硬性约束：
- 原文开头可能带网页元数据块（重复的发文字号、发布日期、索引号、主题分类），
  这些是页面元数据，不是正文；字段值以正文版头与落款为准。
- 原文尾部可能带「解读」「相关链接」等网页导航文字，不要从中抽字段。
- 不输出解释性文字、不要 markdown 代码块；提交结果是一个 JSON 对象。
- 不确定的字段填 null，不要猜。"""

TASK_TMPL = """请从下面这份公文原文中抽取要素字段，输出严格 JSON：
{fields}

规则：
1. 每个字段都先在原文中定位到出处再填；逐字照录，不改写、不补全。
2. 「主送机关」是标题与发文字号之后、顶格、以「：」结尾的那一行（可含多个单位）；
   只要原文里有这一行就必须照录，不得以「该类文种通常无主送机关」为由填 null。
3. 只有通篇确实不存在该字段时才填 null（如条例/规定类法规没有主送机关），
   并在 notes 里写下核对结论；不得推测编造。
4. 先调用 read_material 取回原文，再调用 submit_extraction 提交。"""

TOOLS_HEAD = [{
    "type": "function",
    "function": {
        "name": "read_material",
        "description": "取回待抽取的公文原文全文。必须第一步调用。",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}]

DEDUP_WARN = "（警告：与第{step}步调用完全相同，请勿重复调用；若无新内容请直接 submit_extraction 提交）"
GATE_ERR = "错误：未调用 read_material 取回公文原文，禁止提交。请先调用 read_material。"
SCHEMA_ERR = ("错误：submit_extraction 需要一个 JSON 对象，键为 {0}；"
              "值必须是原文中逐字出现的字符串，找不到的字段填 null。请按 schema 重新提交。")
SALVAGE_MIN = 20   # 兜底 JSON 的最小长度
MAX_DOC_CHARS = 24000


def submit_tools(fields) -> list:
    props = {f: {"type": "string",
                 "description": "{0}。原文没有该字段时填 null。".format(
                     {
                         "标题": "公文标题全称，逐字照录",
                         "发文字号": "发文字号，如 国办发〔2026〕29号",
                         "发文机关": "发文单位全称，如 国务院、国务院办公厅",
                         "成文日期": "落款成文日期，格式 YYYY-MM-DD",
                         "主送机关": "主送单位串；无主送机关时填 null",
                     }.get(f, "字段值"))}
             for f in fields}
    props["notes"] = {"type": "string",
                      "description": "可选：对填 null 的字段说明原文为何没有该字段"}
    return TOOLS_HEAD + [{
        "type": "function",
        "function": {
            "name": "submit_extraction",
            "description": "提交字段抽取结果（严格 JSON 对象）。调用后任务结束。",
            "parameters": {
                "type": "object",
                "properties": props,
                "required": list(fields),
            },
        },
    }]


# ---------------------------------------------------------------- 材料块
def material_block(item: dict) -> str:
    docs = (item.get("input") or {}).get("documents") or []
    texts = []
    for d in docs:
        t = (d.get("text") or "")
        if len(t) > MAX_DOC_CHARS:
            t = t[:MAX_DOC_CHARS] + "\n……（原文过长，以下省略）"
        texts.append(t)
    body = "\n\n".join(texts) if texts else "（本次任务没有提供公文原文）"
    ctx = (item.get("input") or {}).get("context") or ""
    return ("【公文原文】（共 {0} 字）\n{1}\n\n【业务场景】\n{2}".format(
        sum(len(t) for t in texts), body, ctx or "（无）"))


# ---------------------------------------------------------------- 网络 / 恢复
def post(payload: dict, timeout: int = 300) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def recover_tool_call(text: str):
    """从纯文本里恢复被误渲染的 tool_call（run_s2_eval 同款）。"""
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


def salvage_extraction(candidates: list):
    """从残稿/正文里捞一个可解析的抽取结果。返回 (fields, notes) 或 (None, '')。"""
    for text in candidates:
        if not text:
            continue
        obj = parse_json_obj(re.sub(r"<tool_call>.*", "", text, flags=re.S))
        if not obj:
            continue
        fields, notes, ok = coerce_extraction(obj)
        if ok:
            return fields, notes
    return None, ""


# ---------------------------------------------------------------- 主回路
def run_item(item: dict, max_steps: int = 6) -> dict:
    ctx = (item.get("input") or {}).get("context") or ""
    req = [f for f in (item["expected"].get("required_fields") or list(FIELDS))
           if f in FIELDS] or list(FIELDS)
    tools = submit_tools(req)
    task = TASK_TMPL.format(fields=json.dumps({f: "" for f in req}, ensure_ascii=False))

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "{0}\n\n【业务场景】\n{1}".format(
            task, ctx or "（无）")},
    ]
    traj, steps = [], 0
    final_fields, notes = None, ""
    # M1 / M2 / M4 / M9 状态
    seen_calls, dedup_hits = {}, 0
    read_ok = False
    gate_blocked_count = 0
    schema_rejected = 0
    submitted = False
    force_delivered = False
    inline_final = False
    recovered_calls = 0
    any_valid_call = False
    # 截断状态
    truncation_steps = 0
    degraded = False
    salvage_candidates = []
    max_tokens = 1200

    while steps < max_steps:
        steps += 1
        payload = {
            "model": MODEL,
            "messages": messages,
            "tools": tools,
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
            "content": content[:600],
            "tool_calls": [{"name": c["function"]["name"],
                            "args": c["function"]["arguments"][:400]} for c in calls],
            "finish_reason": finish,
        })

        # ---------- 截断检测 + 降级重试 ----------
        if finish == "length":
            truncation_steps += 1
            traj[-1]["truncated_step"] = True
            if content.strip():
                salvage_candidates.insert(0, content)
            if truncation_steps == 1:
                max_tokens = 3000
                messages.append({"role": "user", "content":
                                 "上次输出被截断。抽取结果只有 5 个字段，"
                                 "请直接调用 submit_extraction，不要再复述原文。"})
            elif truncation_steps == 2:
                messages.append({"role": "user", "content":
                                 "仍然过长。只提交 JSON：五个字段各一行，长标题可照录，不要解释。"})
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
                                       "arguments": json.dumps(rec["args"],
                                                               ensure_ascii=False)}}]
                messages.append({"role": "assistant", "content": ""})
            else:
                obj = parse_json_obj(text)
                fields, nt, ok = coerce_extraction(obj) if obj else ({}, "", False)
                if ok:
                    # 模型把结果直接写在 content 里：按终稿收（M4 状态另行记录）
                    final_fields, notes = fields, nt
                    inline_final = True
                    traj.append({"step": steps, "inline_final": True,
                                 "fields": list(fields)})
                    break
                traj.append({"step": steps, "note": "无效输出，重试", "content": text[:120]})
                messages.append({"role": "user", "content":
                                 "不要输出解释文字。请调用 read_material 取原文，"
                                 "或直接调用 submit_extraction 提交 JSON。"})
                continue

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

            # M1 签名去重（submit_extraction 豁免）
            if name != "submit_extraction" and sig in seen_calls:
                first_step, cached = seen_calls[sig]
                dedup_hits += 1
                traj.append({"step": steps, "tool": name,
                             "dedup_hit": True, "same_as_step": first_step})
                messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                 "name": name,
                                 "content": cached + DEDUP_WARN.format(step=first_step)})
                continue

            if name == "read_material":
                result = material_block(item)
                read_ok = True
            elif name == "submit_extraction":
                # M4 前置门：未读过原文禁止提交
                if not read_ok:
                    gate_blocked_count += 1
                    traj.append({"step": steps, "tool": name, "gate_blocked": True})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name, "content": GATE_ERR})
                    continue
                if isinstance(args, str):
                    args = parse_json_obj(args) or {}
                fields, nt, ok = coerce_extraction(args)
                if not ok:
                    schema_rejected += 1
                    traj.append({"step": steps, "tool": name, "schema_rejected": True,
                                 "args": json.dumps(args, ensure_ascii=False)[:300]})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                                     "name": name,
                                     "content": SCHEMA_ERR.format("、".join(req))})
                    continue
                final_fields, notes = fields, nt
                submitted = True
                done = True
                traj.append({"step": steps, "tool": name, "submitted": True,
                             "fields": {k: v for k, v in fields.items()},
                             "null_fields": [k for k, v in fields.items() if v is None]})
                result = "已提交。"
            else:
                result = "未知工具 {0}".format(name)
            seen_calls.setdefault(sig, (steps, result))
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                             "name": name, "content": result})
        if done:
            break

    # ---------- M2 预算耗尽兜底链 ----------
    if not submitted and not final_fields:
        fields, nt = salvage_extraction(salvage_candidates)
        if fields:
            final_fields, notes = fields, nt
            degraded = True
            traj.append({"step": "forced", "action": "salvage",
                         "reason": "budget_exhausted_no_submit", "fields": list(fields)})
    elif inline_final:
        pass

    # ---------- M9 分类（与 run_s2_eval 同序同义）----------
    if truncation_steps >= 2 and not submitted:
        run_class = "truncation_loop"
    elif not submitted and not final_fields:
        run_class = "loop_exhausted" if any_valid_call else "parse_fail"
    elif force_delivered or degraded:
        run_class = "loop_exhausted"
    elif inline_final and not read_ok:
        run_class = "gate_violation"
    elif not submitted and gate_blocked_count > 0:
        run_class = "gate_violation"
    else:
        run_class = "ok"

    json_parse_ok = bool(final_fields)
    fields_out = {f: (final_fields or {}).get(f) for f in req}
    return {
        "id": item["id"],
        "fields": fields_out,
        "notes": notes,
        "json_parse_ok": json_parse_ok,
        "trajectory": traj,
        "steps": steps,
        "run_class": run_class,
        "dedup_hits": dedup_hits,
        "gate_blocked_count": gate_blocked_count,
        "schema_rejected": schema_rejected,
        "submitted": submitted,
        "inline_final": inline_final,
        "force_delivered": force_delivered,
        "recovered_calls": recovered_calls,
        "truncation_steps": truncation_steps,
        "degraded": degraded,
        "read_material_ok": read_ok,
        "doc_chars": sum(len((d.get("text") or ""))
                         for d in (item.get("input") or {}).get("documents") or []),
        "delivery": ("submitted" if submitted else "inline" if inline_final
                     else "salvaged" if degraded else "none"),
    }


# ---------------------------------------------------------------- 选取 / 单实例
def pick_items(items: list, args) -> list:
    """--ids 定向；--limit 按「主送为空 / 主送非空」分层轮转取样。

    分层目的：S5 有 8 条条例/规定的主送机关金标为空（null 正确率考点），
    默认按文件顺序取 2 条会全落在 null 样本上，覆盖不到「填值」路径。
    """
    if args.ids:
        want = {x.strip() for x in args.ids.split(",") if x.strip()}
        return [i for i in items if i["id"] in want]
    if not args.limit:
        return items
    buckets, order = {"主送为空": [], "主送有值": []}, ["主送为空", "主送有值"]
    for it in items:
        gold = json.loads(it["expected"]["gold_answer"])
        buckets["主送为空" if is_null(gold.get("主送机关")) else "主送有值"].append(it)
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


def acquire_lock(out_root: Path):
    """严格单实例：2 小时内的 .lock 视为有实例在跑。返回 (lock_path, ok)。"""
    out_root.mkdir(parents=True, exist_ok=True)
    lock = out_root / ".lock"
    if lock.exists():
        try:
            age = time.time() - lock.stat().st_mtime
        except OSError:
            age = 0
        if age < 7200:
            return lock, False
    lock.write_text(json.dumps({"pid": os.getpid(), "at": time.time()}), encoding="utf-8")
    return lock, True


# ---------------------------------------------------------------- CLI
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default="s5-eval-set-v1.jsonl")
    ap.add_argument("--out-root", default=str(OUT_ROOT))
    ap.add_argument("--max-steps", type=int, default=6)
    ap.add_argument("--overwrite", action="store_true",
                    help="重跑已有非空产物的条目（默认跳过，幂等）")
    args = ap.parse_args()

    src = Path(args.items_file)
    if not src.is_absolute():
        src = DIR / src
    all_items = [json.loads(ln) for ln in src.read_text("utf-8").splitlines() if ln.strip()]
    items = pick_items(all_items, args)
    out_root = Path(args.out_root)

    lock, ok = acquire_lock(out_root)
    if not ok:
        print("拒绝启动：{0} 存在且 2 小时内被写入，已有实例在跑。"
              "确认无实例后可删除该文件再试。".format(lock))
        return 2

    print("开始 S5 字段抽取评测：{0} 条（全量 {1} 条）→ {2}".format(
        len(items), len(all_items), out_root))
    try:
        done = skipped = 0
        for n, item in enumerate(items, 1):
            d = out_root / item["id"]
            out_file = d / "output.json"
            if (not args.overwrite and out_file.exists()
                    and out_file.read_text("utf-8").strip()):
                skipped += 1
                done += 1
                print("[{0}/{1}] {2}  跳过（已有产物，--overwrite 可重跑）".format(
                    n, len(items), item["id"]))
                continue
            t0 = time.time()
            try:
                res = run_item(item, max_steps=args.max_steps)
            except Exception as exc:  # noqa: BLE001
                print("[{0}/{1}] {2} 异常 {3!r}".format(n, len(items), item["id"], exc))
                continue
            d.mkdir(parents=True, exist_ok=True)
            (d / "trajectory.json").write_text(
                json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            (d / "output.json").write_text(json.dumps({
                "id": res["id"],
                "fields": res["fields"],
                "notes": res["notes"],
                "json_parse_ok": res["json_parse_ok"],
                "run_class": res["run_class"],
                "delivery": res["delivery"],
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            meta = {
                "id": item["id"],
                "difficulty": item.get("difficulty"),
                "run_class": res["run_class"],
                "delivery": res["delivery"],
                "json_parse_ok": res["json_parse_ok"],
                "steps": res["steps"],
                "elapsed_s": round(time.time() - t0, 1),
                "doc_chars": res["doc_chars"],
                "read_material_ok": res["read_material_ok"],
                "dedup_hits": res["dedup_hits"],
                "gate_blocked_count": res["gate_blocked_count"],
                "schema_rejected": res["schema_rejected"],
                "recovered_calls": res["recovered_calls"],
                "truncation_steps": res["truncation_steps"],
                "degraded": res["degraded"],
                "submitted": res["submitted"],
                "inline_final": res["inline_final"],
                "provenance": item.get("provenance", {}),
            }
            (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
            if res["json_parse_ok"]:
                done += 1
            print("[{0}/{1}] {2} {3} steps={4} {5}s run_class={6}{7}{8}{9} "
                  "null={10} fields={11}".format(
                      n, len(items), item["id"], item.get("difficulty"),
                      res["steps"], meta["elapsed_s"], res["run_class"],
                      " degraded" if res["degraded"] else "",
                      " trunc={0}".format(res["truncation_steps"]) if res["truncation_steps"] else "",
                      " gate={0}".format(res["gate_blocked_count"]) if res["gate_blocked_count"] else "",
                      [k for k, v in res["fields"].items() if v is None] or "-",
                      json.dumps(res["fields"], ensure_ascii=False)[:160]))
        print("\n完成 {0}/{1}（跳过 {2}），产物在 {3}".format(done, len(items), skipped, out_root))
    finally:
        try:
            lock.unlink()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
