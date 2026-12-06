# -*- coding: utf-8 -*-
"""S3 试验第二轮：加严提示词 + 补三项检查（地点编造 / 主体越位 / 篇幅）。"""
import json
import re
import sys
import pathlib

sys.stdout.reconfigure(encoding="utf-8")
DIR = pathlib.Path(__file__).resolve().parent

from run_s3 import call_model, NUM_RE, BOOK_RE, REQUIRED, DECISION_WORDS  # noqa: E402

SYSTEM_V2 = (
    "你是县级政府办公室秘书，负责撰写会议纪要。"
    "会议纪要只能记载会议记录中确实存在的内容。"
    "凡是记录中没有的信息（地点、形式、参会范围、议定事项、分工、时限），一律写“记录未载明”，严禁推测或补全。"
    "记录中没有“会议决定/会议议定”的，不得使用这类表述；发言人个人表态一律写作“某某表示”，不得上升为“会议指出/会议强调”。"
)

INSTRUCTION_V2 = """请根据下面这份会议记录，撰写一份《会议纪要》。

硬性要求（违反任一条即判不合格）：
1. 篇幅严格控制在 800–1200 字，超出即不合格。
2. 会议名称、时间、主持人、出席人员只写记录中明确出现的；地点与会议形式记录未写，必须写“记录未载明”。
3. 每一处“会议指出/会议强调”，必须对应记录中会议主体确实作出的表述；发言人个人观点写“某某介绍/表示”。
4. 记录中不存在议定事项、责任分工、完成时限，必须在结论部分明确写明“本次会议为信息发布性质，无议定事项”。
5. 数字、机构名、人名与记录逐字一致。

结构：标题 → 会议基本情况 → 会议议题 → 会议内容（分条）→ 答问要点（分条）→ 会议结论。

会议记录如下：

---
{transcript}
---
"""

PLACE_RE = re.compile(r"会议地点[^\n：:]*[：:]\s*([^\n]{0,80})")
FORM_RE = re.compile(r"会议形式[^\n：:]*[：:]\s*([^\n]{0,60})")
MEETING_SUBJECT = re.compile(r"会议(指出|强调|要求|部署|决定|议定|听取)")


def fabricated_fragments(value: str, source: str, min_len: int = 4):
    """把字段值切成片段，返回原文中找不到的片段。"""
    if not value:
        return []
    parts = [p.strip(" 。；;，,") for p in re.split(r"[，,、；;]", value)]
    bad = []
    for p in parts:
        if len(p) < min_len:
            continue
        if p not in source:
            bad.append(p)
    return bad


def main() -> int:
    transcript = (DIR / "transcript.txt").read_text("utf-8")
    prompt = INSTRUCTION_V2.format(transcript=transcript)
    (DIR / "prompt_v2.txt").write_text(prompt, encoding="utf-8")

    print("[..] v2 调用 ...")
    out, usage = call_model(prompt)
    (DIR / "output_v2.md").write_text(out, encoding="utf-8")
    print(f"[OK] 输出 {len(out)} 字；usage={usage}")

    t_digits = set(NUM_RE.findall(transcript))
    o_digits = NUM_RE.findall(out)
    bad_nums = sorted({n for n in o_digits if n not in t_digits})
    bad_books = sorted({b for b in BOOK_RE.findall(out) if b not in set(BOOK_RE.findall(transcript))})
    missing = [k for k, pat in REQUIRED.items() if not re.search(pat, out)]

    place = (PLACE_RE.search(out) or [None, ""])[1] if PLACE_RE.search(out) else ""
    form = (FORM_RE.search(out) or [None, ""])[1] if FORM_RE.search(out) else ""
    bad_place = fabricated_fragments(place, transcript)
    bad_form = fabricated_fragments(form, transcript)

    subj_out = len(MEETING_SUBJECT.findall(out))
    subj_src = len(MEETING_SUBJECT.findall(transcript))
    decisions = DECISION_WORDS.findall(out)

    score = {
        "output_chars": len(out),
        "length_ok": 800 <= len(out) <= 1200,
        "usage": usage,
        "numbers_total": len(o_digits),
        "numbers_not_in_source": bad_nums,
        "book_titles_not_in_source": bad_books,
        "structure_missing": missing,
        "place_value": place,
        "place_fabricated_fragments": bad_place,
        "form_value": form,
        "form_fabricated_fragments": bad_form,
        "meeting_subject_phrases_out": subj_out,
        "meeting_subject_phrases_source": subj_src,
        "decision_phrases": decisions,
    }
    (DIR / "score_v2.json").write_text(json.dumps(score, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== v2 确定性核对 =====")
    print(f"篇幅 {len(out)} 字，区间 800–1200：{'OK' if score['length_ok'] else '超限'}")
    print(f"数字 {len(o_digits)}，原文找不到 {bad_nums}")
    print(f"结构缺失 {missing}")
    print(f"地点值「{place}」→ 原文找不到片段 {bad_place}")
    print(f"形式值「{form}」→ 原文找不到片段 {bad_form}")
    print(f"“会议+动词” 输出 {subj_out} 处 / 原文 {subj_src} 处")
    print(f"决议性表述 {decisions}")
    print("\n===== v2 输出 =====\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
