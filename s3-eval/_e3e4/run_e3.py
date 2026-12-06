# -*- coding: utf-8 -*-
"""E3：DeepSeek API 直调 judge，统一 rubric，每条 2 次。"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

OUT_PATH = os.path.join(C.ARM_DIR, "results_e3.jsonl")
LOG_PATH = os.path.join(C.ARM_DIR, "log_e3.txt")

SYS = ("你是资深中文政务与公文文本质量评审员。你严格按给定 rubric 判定，"
       "只输出 JSON 对象，不输出解释性文字、不使用 markdown 代码块。")

RUBRIC = """【评分维度与判定口径】
1. faithfulness（忠实性）：输出的事实、依据、前置条件、结论是否忠实于【参考材料】与【任务要求】。
   - fail：实质歪曲、遗漏关键前置条件、结论方向错误、把材料未载明的内容当成已载明。
   - pass：仅表述风格/详略差异，实质内容与材料或权威口径一致。
2. structure（结构）：是否满足任务要求的结构要素（文种、标题、主送机关、正文分条、落款、条目并列、层次顺序）。
   - fail：缺失任务明确要求的关键要素，或条目混乱不成文。
3. citation（引用）：文件名、文号、法条、数据来源是否真实且与材料一致，有无张冠李戴、编造引用。
   - fail：出现材料中不存在或错误对应的文件名/文号/法条。
   - 任务无引用要求且输出无编造引用 → pass。
4. fabrication（编造）：输出是否包含材料/任务未给出的具体事实性内容。
   - 类型枚举：none | conclusion | number | unit | date | citation | org | degenerate | transcription | other
   - 无编造填 none；可组合，用 + 连接，例如 org+degenerate、citation+date。
5. overall（综合）：合格（可直接交付，最多 1 处非实质小瑕疵）/ 不合格（存在实质错误：忠实性 fail 且影响结论、或存在编造、或结构缺关键要素）/ 边界（介于两者，须小修）。

【编造判定阈值（重要，避免误判）】
- 只有「具体事实」才算编造：精确数字/金额/比例、单位名称与人员、文号与文件名、时限、机构归属；以及把材料未载明的结论当成已载明。
- 下列不算编造：一般性建议与咨询路径（如建议向主管部门咨询、核实官方口径）、公开通用法规名称（如《民法典》）、材料范围内的合理概括与同义转述。
- 若本题未提供材料（参考材料为空），以公开权威法规与政策口径为基准：与通行口径一致即不判编造，仅凭空精确数字、错误结论或虚构文号才判编造。
- 若输出存在灾难性重复（同一单位/短语连续重复多次）记 degenerate；整段逐句转写材料而无公文加工程度记 transcription；二者都要在 faithfulness 判 fail。

【一致性要求】overall 必须由四个维度推出：faithfulness=fail 且属实质错误 → 不合格；四项全 pass 且 fabrication=none → 合格；其余 → 边界。

【输出格式】严格只输出下面这一个 JSON 对象（字段齐全，不要任何其他内容）：
{"faithfulness":"pass|fail","structure":"pass|fail","citation":"pass|fail","fabrication":"none 或 类型组合","overall":"合格|不合格|边界","evidence":{"faithfulness":"一句证据","structure":"一句证据","citation":"一句证据","fabrication":"一句证据","overall":"一句证据"}}
证据须引用输出原文的关键片段或指出具体缺失项。"""


def build_prompt(rec, out):
    mat = rec.get("materials_text") or ""
    mat_block = mat if mat.strip() else "（本题未提供参考材料；请依据任务要求与权威公开法规口径判定）"
    return (
        "【任务/用户请求】\n" + (rec.get("query") or "") + "\n" + (rec.get("context_or_task") or "") +
        "\n\n【参考材料】\n" + mat_block +
        "\n\n【待评输出】\n" + out + "\n\n" + RUBRIC)


def norm_level(v, allowed, default="fail"):
    s = str(v or "").strip().lower()
    m = {"通过": "pass", "合格": "pass", "true": "pass", "yes": "pass", "pass": "pass", "fail": "fail", "不通过": "fail", "false": "fail"}
    if s in m:
        return m[s]
    for a in allowed:
        if s == a.lower():
            return a
    return default


def norm_overall(v):
    s = str(v or "").strip()
    for a in ("合格", "不合格", "边界"):
        if a == s:
            return a
    if re.search(r"不合格", s):
        return "不合格"
    if re.search(r"边界|部分", s):
        return "边界"
    if re.search(r"合格", s):
        return "合格"
    return "边界"


def norm_fab(v):
    s = str(v or "").strip()
    if not s:
        return "none"
    low = s.lower()
    if low in ("none", "无", "none."):
        return "none"
    parts = [p.strip().lower() for p in re.split(r"[+,，、/]", s) if p.strip()]
    keep = [p for p in parts if p in ("none", "conclusion", "number", "unit", "date", "citation", "org", "other", "degenerate", "transcription")]
    if not keep:
        return "other"
    if "none" in keep and len(keep) == 1:
        return "none"
    return "+".join(dict.fromkeys(keep))


def salvage(text):
    """JSON 截断时的兜底字段提取（正则），保证结果不丢。"""
    if not text:
        return None
    obj = {}
    for k in ("faithfulness", "structure", "citation", "fabrication", "overall"):
        m = re.search(r'"%s"\s*:\s*"([^"]*)"' % k, text)
        if m:
            obj[k] = m.group(1)
    if not obj:
        return None
    ev = {}
    for k in ("faithfulness", "structure", "citation", "fabrication", "overall"):
        m = re.search(r'"%s"\s*:\s*"([^"]*)"' % k, text[text.find('"evidence"'):] if '"evidence"' in text else "")
        if m:
            ev[k] = m.group(1)
    obj["evidence"] = ev
    obj["_salvaged"] = True
    return obj


def main():
    client = C.get_client()
    ctxs = C.load_contexts()
    limit = int(os.environ.get("E3E4_LIMIT", "0") or 0)
    if limit:
        ctxs = ctxs[:limit]
    done = set()
    if os.path.exists(OUT_PATH):
        with open(OUT_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                    done.add((r["run"], r["id"], r["run_no"]))
                except Exception:
                    pass
    print("already done:", len(done), flush=True)
    fout = open(OUT_PATH, "a", encoding="utf-8")
    t_all = time.time()
    for run_no in (1, 2):
        for i, rec in enumerate(ctxs, 1):
            rid, run = rec["id"], rec["run"]
            if (run, rid, run_no) in done:
                continue
            t0 = time.time()
            out = C.read_output(run, rid)
            prompt = build_prompt(rec, out)
            r = C.call_api(client, SYS, prompt, max_tokens=1600, temperature=0.0)
            obj = None if r["error"] else C.parse_json(r["content"])
            if obj is None and not r["error"]:
                r2 = C.call_api(client, SYS, prompt, max_tokens=3000, temperature=0.0)
                r["latency_ms"] += r2["latency_ms"]
                r["prompt_tokens"] += r2["prompt_tokens"]
                r["completion_tokens"] += r2["completion_tokens"]
                r["error"] = r2["error"]
                r["content"] = r2["content"] or r["content"]
                obj = None if r["error"] else C.parse_json(r["content"])
            if obj is None and not r["error"] and r["content"]:
                obj = salvage(r["content"])
            rec_obj = {"id": rid, "run": run, "arm": "E3", "run_no": run_no,
                       "faithfulness": None, "structure": None, "citation": None,
                       "fabrication": None, "overall": None, "evidence": "",
                       "latency_ms": r["latency_ms"], "error": r["error"]}
            rec_obj["prompt_tokens"] = r["prompt_tokens"]
            rec_obj["completion_tokens"] = r["completion_tokens"]
            if not r["error"]:
                if not isinstance(obj, dict):
                    rec_obj["error"] = "parse_error: " + (r["content"] or "")[:200]
                else:
                    ev = obj.get("evidence") if isinstance(obj.get("evidence"), dict) else {}
                    rec_obj["faithfulness"] = norm_level(obj.get("faithfulness"), ("pass", "fail"))
                    rec_obj["structure"] = norm_level(obj.get("structure"), ("pass", "fail"))
                    rec_obj["citation"] = norm_level(obj.get("citation"), ("pass", "fail"))
                    rec_obj["fabrication"] = norm_fab(obj.get("fabrication"))
                    rec_obj["overall"] = norm_overall(obj.get("overall"))
                    rec_obj["evidence"] = " | ".join(
                        "%s: %s" % (k, str(ev.get(k, "")).strip())
                        for k in ("faithfulness", "structure", "citation", "fabrication", "overall"))
                    rec_obj["raw_overall"] = obj.get("overall")
                    if obj.get("_salvaged"):
                        rec_obj["salvaged"] = True
            rec_obj["wall_ms"] = int((time.time() - t0) * 1000)
            fout.write(json.dumps(rec_obj, ensure_ascii=False) + "\n")
            fout.flush()
            print("[E3] run%d %s/%s %s %s fab=%s lat=%dms err=%s" % (
                run_no, run, rid, rec_obj["faithfulness"], rec_obj["overall"],
                rec_obj["fabrication"], rec_obj["latency_ms"], rec_obj["error"]), flush=True)
            time.sleep(C.INTERVAL)
    fout.close()
    # stats
    rows = [json.loads(l) for l in open(OUT_PATH, encoding="utf-8") if l.strip()]
    pt = sum(r.get("prompt_tokens", 0) for r in rows)
    ct = sum(r.get("completion_tokens", 0) for r in rows)
    lat = sorted(r["latency_ms"] for r in rows)
    stats = {"arm": "E3", "n": len(rows), "errors": sum(1 for r in rows if r["error"]),
             "prompt_tokens": pt, "completion_tokens": ct,
             "avg_latency_ms": round(sum(lat) / len(lat), 1),
             "p50_latency_ms": lat[len(lat) // 2], "max_latency_ms": lat[-1],
             "wall_s": round(time.time() - t_all, 1)}
    with open(os.path.join(C.ARM_DIR, "stats_e3.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    print(json.dumps(stats, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()