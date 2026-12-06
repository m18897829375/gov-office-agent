# -*- coding: utf-8 -*-
"""把岱岳区成对数据整理成 S3 评测集 v1（20 条）+ 质量报告。"""
import json
import re
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
rows = [json.loads(l) for l in (DIR / "pairs.jsonl").read_text("utf-8").splitlines() if l.strip()]


def topic_kind(title: str) -> str:
    if "领学" in title or "学习" in title:
        return "领学"
    if "传达" in title:
        return "传达"
    if "起草情况" in title or "审议稿" in title or "讨论稿" in title:
        return "审议文件"
    if "汇报" in title:
        return "工作汇报"
    return "其他"


def difficulty(n: int) -> str:
    return "easy" if n < 1500 else ("medium" if n < 3500 else "hard")


# ---------- 统计 ----------
gaps = [r["date_gap_days"] for r in rows if r.get("date_gap_days") is not None]
def share(cond):
    return sum(1 for g in gaps if cond(g))

stats = {
    "pairs": len(rows),
    "meetings": len({r["meeting_no"] + r["meeting_date"] for r in rows}),
    "date_gap_n": len(gaps),
    "date_gap_le1": share(lambda g: abs(g) <= 1),
    "date_gap_le7": share(lambda g: abs(g) <= 7),
    "date_gap_gt7": share(lambda g: abs(g) > 7),
    "date_gap_missing": len(rows) - len(gaps),
    "input_chars_median": int(statistics.median(r["input_text"] and len(r["input_text"]) for r in rows)),
    "gold_chars_median": int(statistics.median(len(r["gold_text"]) for r in rows)),
    "gold_has_decision": sum(1 for r in rows if re.search(r"会议(确定|原则同意|同意)", r["gold_text"])),
    "score_median": round(statistics.median(r["match_score"] for r in rows), 3),
    "kinds": {},
}
for r in rows:
    k = topic_kind(r["topic_title"])
    stats["kinds"][k] = stats["kinds"].get(k, 0) + 1

# ---------- 选 20 条 ----------
clean = [r for r in rows if r.get("date_gap_days") is not None and abs(r["date_gap_days"]) <= 7]
clean.sort(key=lambda r: (-r["match_score"], r["meeting_date"]))
picked, seen_meet = [], {}
for r in clean:
    key = r["meeting_no"] + r["meeting_date"]
    if seen_meet.get(key, 0) >= 2:      # 同一场会最多取 2 条，避免同源偏重
        continue
    seen_meet[key] = seen_meet.get(key, 0) + 1
    picked.append(r)
    if len(picked) >= 20:
        break

REQ = ["会议确定（或会议原则同意）", "责任单位/牵头单位", "具体工作要求的并列条目"]

NAV_PAT = re.compile(r"(法定主动公开内容|>\s*[^<>\n]{2,20}\s*>|^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(:\d{2})?$|^岱岳区人民政府$|^议题解读$|扫码使用手机|打印本页|关闭本页)")
IDX_PAT = re.compile(r"^\d{9,20}/\d{4}-\d{4,6}$")


def clean_input(text: str, title: str) -> str:
    """去掉面包屑、索引号、发布时间、页脚等模板噪声。"""
    lines = [ln for ln in text.splitlines() if not NAV_PAT.search(ln)]
    # 开头可能残留：索引号 → 重复标题（1~2 次）→ 正文
    while lines:
        head = lines[0].strip()
        if IDX_PAT.match(head) or head == title.strip():
            lines.pop(0)
            continue
        if head.startswith("关于") and head.endswith("的议题解读") and len(head) < 70:
            lines.pop(0)
            continue
        if "议题解读" in head and ("人民政府" in head or len(head) < 80):
            lines.pop(0)
            continue
        break
    return "\n".join(lines).strip()


out = []
for i, r in enumerate(picked, 1):
    body = clean_input(r["input_text"], r["input_title"])
    out.append({
        "id": f"s3-real-{i:04d}",
        "scenario": "minutes",
        "sub_scenario": "常务会议议题纪要",
        "difficulty": difficulty(len(r["input_text"])),
        "risk": "low",
        "input": {
            "documents": [{
                "doc_id": r["pair_id"],
                "title": r["input_title"],
                "text": body,
                "source": "real_public",
            }],
            "context": f"区政府常务会议材料，汇报单位：{r['input_org'] or '未标注'}；会议编号：{r['meeting_no']}",
            "raw_chars": len(r["input_text"]),
        },
        "query": "根据下面这份上会汇报材料，起草该议题提交区政府常务会议审议后的会议纪要（议定事项部分）。"
                 "要求：先写“会议确定”的结论，再分条写会议要求；只使用材料中的事实，不得编造未出现的单位、数字和时限。",
        "expected": {
            "output_type": "text",
            "gold_answer": r["gold_text"],
            "required_elements": REQ,
        },
        "real_level": "L0",
        "provenance": {
            "district": r["district"],
            "meeting_no": r["meeting_no"],
            "meeting_date": r["meeting_date"],
            "input_date": r["input_date"],
            "date_gap_days": r["date_gap_days"],
            "match_score": r["match_score"],
            "meeting_url": r["meeting_url"],
            "input_url": r["input_url"],
        },
        "split": "test" if i % 3 == 0 else ("dev" if i % 3 == 1 else "test"),
    })

(DIR / "s3-eval-set-v1.jsonl").write_text(
    "\n".join(json.dumps(o, ensure_ascii=False) for o in out) + "\n", encoding="utf-8")
(DIR / "s3-eval-stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

print(json.dumps(stats, ensure_ascii=False, indent=2))
print(f"\n可选（日期差 ≤7 天）{len(clean)} 条，取样 {len(out)} 条")
print(f"{'id':<14}{'场次':<26}{'难度':<8}{'输入':>6}{'金标':>6}  议题")
for o in out:
    p = o["provenance"]
    print(f"{o['id']:<14}{p['meeting_no'][:24]:<26}{o['difficulty']:<8}"
          f"{len(o['input']['documents'][0]['text']):>6}{len(o['expected']['gold_answer']):>6}  "
          f"{o['sub_scenario']} | {o['input']['documents'][0]['title'][:34]}")
print(f"\n写入 {DIR / 's3-eval-set-v1.jsonl'}")
