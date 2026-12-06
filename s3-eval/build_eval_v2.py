# -*- coding: utf-8 -*-
"""合并岱岳区（网页议题解读）+ 德城区（docx 原件）成对数据，生成 S3 评测集 v2。"""
import hashlib
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent

ORG_LINE = re.compile(r"^[\u4e00-\u9fa5（）()]{2,20}(?:局|委员会|办公室|中心|大队|院|部)$")
SIGNER = re.compile(r"签发人[：:]\s*(.+)")


def parse_docx_header(text: str) -> dict:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    info = {"material_no": "", "signer": "", "doc_title": "", "org": ""}
    if not lines:
        return info
    if "常务会议材料" in lines[0]:
        info["material_no"] = lines[0]
        lines = lines[1:]
    if lines and SIGNER.search(lines[0]):
        info["signer"] = SIGNER.search(lines[0]).group(1).strip()
        lines = lines[1:]
    title_parts = []
    for i, ln in enumerate(lines):
        if ORG_LINE.match(ln) and len(ln) <= 20:
            info["org"] = ln
            info["doc_title"] = "".join(title_parts)
            break
        if ln.startswith(("一、", "二、", "为", "根据", "现将", "为了")) or len(ln) > 60:
            info["doc_title"] = "".join(title_parts)
            break
        title_parts.append(ln)
    return info


items = []

# --- 岱岳区：网页「议题解读」 ---
for line in (DIR / "s3-eval-set-v1.jsonl").read_text("utf-8").splitlines():
    if not line.strip():
        continue
    it = json.loads(line)
    it["input"]["material_kind"] = "web_interpretation"
    it["origin"] = "daiyue"
    items.append(it)

n_dy = len(items)

# --- 德城区：docx 原件，按 gold 去重取最长材料 ---
rows = [json.loads(l) for l in (DIR / "pairs-decheng.jsonl").read_text("utf-8").splitlines() if l.strip()]
by_gold = {}
for r in rows:
    key = hashlib.md5(r["gold_text"].encode()).hexdigest()
    if key not in by_gold or len(r["input_text"]) > len(by_gold[key]["input_text"]):
        by_gold[key] = r
print(f"德城：{len(rows)} 条材料 → 去重后 {len(by_gold)} 个议题")

for i, r in enumerate(sorted(by_gold.values(), key=lambda x: (x["meeting_date"], x["pair_id"]), reverse=True), 1):
    hdr = parse_docx_header(r["input_text"])
    items.append({
        "id": f"s3-dc-{i:04d}",
        "scenario": "minutes",
        "sub_scenario": "常务会议议题纪要（公文原件输入）",
        "difficulty": "easy" if len(r["input_text"]) < 1200 else ("medium" if len(r["input_text"]) < 3000 else "hard"),
        "risk": "low",
        "input": {
            "documents": [{
                "doc_id": r["pair_id"],
                "title": hdr["doc_title"] or r["input_title"],
                "text": r["input_text"],
                "source": "real_public",
            }],
            "context": f"区政府常务会议材料原件（.docx），签发人：{hdr['signer'] or '未标注'}；汇报单位：{hdr['org'] or '未标注'}；{r['meeting_no']}",
            "material_kind": "docx_original",
            "header": hdr,
            "raw_chars": len(r["input_text"]),
        },
        "query": "根据下面这份上会汇报材料原件，起草该议题在区政府常务会议上的议定事项（纪要正文）。"
                 "要求：以「会议确定/会议原则同意」或「会议由…传达…经研究决定」起笔，写明牵头单位与责任人，再分条写会议要求；只使用材料中的事实。",
        "expected": {
            "output_type": "text",
            "gold_answer": r["gold_text"],
            "required_elements": ["会议结论（确定/原则同意/经研究决定）", "牵头单位与责任人", "分条要求"],
        },
        "real_level": "L0",
        "provenance": {
            "district": r["district"],
            "meeting_no": r["meeting_no"],
            "meeting_date": r["meeting_date"],
            "materials_in_topic": r["materials_in_topic"],
            "match_score": None,
            "meeting_url": r["meeting_url"],
            "input_url": r["input_url"],
        },
        "split": "test",
        "origin": "decheng",
    })

for i, it in enumerate(items, 1):
    it["seq"] = i

out = DIR / "s3-eval-set-v2.jsonl"
out.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in items) + "\n", encoding="utf-8")

import collections
print(f"\n合计 {len(items)} 条（岱岳 {n_dy} + 德城 {len(items)-n_dy}）")
print("来源:", dict(collections.Counter(x["origin"] for x in items)))
print("形态:", dict(collections.Counter(x["input"]["material_kind"] for x in items)))
print("难度:", dict(collections.Counter(x["difficulty"] for x in items)))
print("带签发人:", sum(1 for x in items if x["input"].get("header", {}).get("signer")))
print("带汇报单位:", sum(1 for x in items if x["input"].get("header", {}).get("org")))
print(f"写入 {out}")
