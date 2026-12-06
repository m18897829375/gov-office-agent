# -*- coding: utf-8 -*-
"""S3 真实评测集的 agent 运行器。

agent 形态：真工具调用回路
  read_material -> 起草 -> check_draft（自检，最多 2 次）-> submit_minutes
引擎：本地 vLLM `moe-a3b`（OpenAI 兼容 + hermes 工具解析）

产物：runs/agent-s3-v1/<id>/{trajectory.json, output.md, meta.json}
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
OUT_ROOT = DIR / "runs" / "agent-s3-v1"

SYSTEM = """你是区政府办公室秘书，负责把部门上会汇报材料整理成区政府常务会议纪要的「议定事项」部分。

工作方式（必须遵守）：
1. 先调用 read_material 取回会议材料，不要凭空作答。
2. 起草后调用 check_draft 自检；若自检有问题，修正后再次 check_draft（最多 2 次）。
3. 定稿时调用 submit_minutes 提交最终文本。

写作要求：
- 开头写「会议确定，原则同意汇报内容。」（若材料属于学法/传达类，改写为「会议要求」，不要硬套"同意"）。
- 接着写责任单位与落实要求，再分条写会议要求（一要…二要…三要… 或 1. 2. 3.）。
- 只用材料中出现的事实、单位名、数字、时限；材料没有的一律不写，不得编造。
- 语体为公文纪要体，不要 markdown 标题、不要项目符号、不要解释性文字。
- 篇幅 300–700 字。"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_material",
            "description": "取回本次会议的部门上会汇报材料全文。必须第一步调用。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_draft",
            "description": "对草稿做确定性自检，返回长度、是否含结论句、是否出现材料里没有的单位名等问题。",
            "parameters": {
                "type": "object",
                "properties": {"draft": {"type": "string", "description": "待检查的纪要草稿"}},
                "required": ["draft"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_minutes",
            "description": "提交最终纪要文本，调用后任务结束。",
            "parameters": {
                "type": "object",
                "properties": {"minutes": {"type": "string", "description": "最终纪要全文"}},
                "required": ["minutes"],
            },
        },
    },
]

ORG_RE = re.compile(r"[\u4e00-\u9fa5]{1,6}(?:局|委员会|办公室|中心|大队|院|部)")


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


def lint(draft: str, material: str) -> str:
    """确定性自检，返回给模型看的诊断文本。"""
    issues = []
    n = len(draft)
    if n < 250:
        issues.append(f"篇幅过短（{n} 字），应 300–700 字")
    if n > 900:
        issues.append(f"篇幅过长（{n} 字），应 300–700 字")
    if not re.search(r"会议(确定|原则同意|要求|指出)", draft):
        issues.append("缺少结论句（应以「会议确定，原则同意…」或「会议要求…」开头）")
    if not re.search(r"(一要|一是|1[.、])", draft):
        issues.append("缺少分条要求（一要/二是/1. 这类并列条目）")
    if "会议决定" in draft and "经研究决定" not in draft:
        issues.append("出现了材料未载明的「会议决定」，请改为「会议确定」")
    units = set(ORG_RE.findall(draft))
    ghost = [u for u in units if u not in material]
    if ghost:
        issues.append("以下单位名在材料中不存在，疑似编造：" + "、".join(ghost[:8]))
    if "```" in draft or draft.strip().startswith("#"):
        issues.append("不要使用 markdown 代码围栏或标题")
    return "通过" if not issues else "；".join(issues)


def run_item(item: dict, max_steps: int = 8) -> dict:
    material = item["input"]["documents"][0]["text"]
    title = item["input"]["documents"][0]["title"]
    query = item["query"]

    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"会议材料标题：{title}\n任务：{query}"},
    ]
    traj, final, steps = [], "", 0
    checks = 0

    while steps < max_steps:
        steps += 1
        payload = {
            "model": MODEL,
            "messages": messages,
            "tools": TOOLS,
            "tool_choice": "auto",
            "temperature": 0,
            "max_tokens": 1600,
        }
        try:
            resp = post(payload)
        except Exception as exc:  # noqa: BLE001
            traj.append({"step": steps, "error": repr(exc)})
            break
        msg = resp["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        traj.append({
            "step": steps,
            "content": (msg.get("content") or "")[:400],
            "tool_calls": [{"name": c["function"]["name"],
                            "args": c["function"]["arguments"][:300]} for c in calls],
            "finish_reason": resp["choices"][0].get("finish_reason"),
        })

        if not calls:
            text = (msg.get("content") or "").strip()
            # hermes 解析器偶尔失效，把 tool_call 原样吐在 content 里，这里做恢复
            rec = recover_tool_call(text)
            if rec:
                traj.append({"step": steps, "recovered_tool_call": rec["name"]})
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
                break

        messages.append(msg)
        done = False
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            if name == "read_material":
                result = material
            elif name == "check_draft":
                checks += 1
                result = lint(args.get("draft", ""), material)
            elif name == "submit_minutes":
                final = (args.get("minutes") or "").strip()
                result = "已提交"
                done = True
            else:
                result = f"未知工具 {name}"
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""),
                             "name": name, "content": result})
        if done:
            break

    return {"id": item["id"], "steps": steps, "checks": checks,
            "final": final, "trajectory": traj, "material_chars": len(material)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--ids", default="")
    ap.add_argument("--items-file", default="s3-eval-set-v1.jsonl")
    ap.add_argument("--origin", default="")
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

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    print(f"开始 agent 评测：{len(items)} 条")
    ok = 0
    for n, item in enumerate(items, 1):
        t0 = time.time()
        try:
            res = run_item(item)
        except Exception as exc:  # noqa: BLE001
            print(f"[{n}/{len(items)}] {item['id']} 异常 {exc!r}")
            continue
        d = OUT_ROOT / item["id"]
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
        }
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        if res["final"]:
            ok += 1
        print(f"[{n}/{len(items)}] {item['id']}  steps={res['steps']} checks={res['checks']} "
              f"chars={len(res['final'])} {meta['elapsed_s']}s")
    print(f"\n完成 {ok}/{len(items)}，产物在 {OUT_ROOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
