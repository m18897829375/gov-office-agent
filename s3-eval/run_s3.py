# -*- coding: utf-8 -*-
"""S3 第一次真实数据试验：真实会议实录 -> 会议纪要，并做确定性核对。

输入：transcript.txt（中国政府网公开文字实录，100% 真实）
输出：output.md（模型生成）+ score.json（确定性核对结果）
"""
import json
import re
import sys
import pathlib
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

DIR = pathlib.Path(__file__).resolve().parent
ENDPOINT = "http://127.0.0.1:6017/v1/chat/completions"
MODEL = "moe-a3b"

SYSTEM = (
    "你是县级政府办公室秘书，负责撰写会议纪要。"
    "严格依据给定的会议记录撰写，不得添加记录中没有的事实、数字、单位、人名或文号。"
    "如果记录中不存在议定事项、责任分工或完成时限，必须如实说明“无”，不得编造。"
)

INSTRUCTION = """请根据下面这份会议记录，撰写一份《会议纪要》。

写作要求：
1. 结构：标题 → 会议基本情况（会议名称、时间、地点/形式、主持人、出席人员）→ 会议议题 → 会议内容（分条）→ 答问要点（分条）→ 会议结论。
2. 只写记录中确实存在的信息；记录中没有的要素，写“记录未载明”，不要推测。
3. 数字、机构名、人名、文件名称必须与记录完全一致，不得改写或换算。
4. 语体使用纪要惯用语（会议听取、会议指出、会议强调）。
5. 篇幅 800–1200 字。

会议记录如下：

---
{transcript}
---
"""


def call_model(prompt: str, max_tokens: int = 3000) -> str:
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "top_p": 1,
        "max_tokens": max_tokens,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        ENDPOINT, data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.load(r)
    return resp["choices"][0]["message"]["content"], resp.get("usage", {})


NUM_RE = re.compile(r"\d+(?:\.\d+)?")
BOOK_RE = re.compile(r"《([^》]{2,40})》")

REQUIRED = {
    "日期 2022年9月5日": r"2022\s*年\s*9\s*月\s*5\s*日",
    "主办/主持方（国务院新闻办）": r"国务院新闻办|新闻办公室",
    "主持人 寿小丽": r"寿小丽",
    "出席人 刘国强": r"刘国强",
    "出席人 杨荫凯": r"杨荫凯",
    "出席人 欧文汉": r"欧文汉",
    "出席人 李飞": r"李飞",
    "议题（稳经济/接续政策）": r"稳经济|接续政策",
    "无议定事项声明": r"无议定事项|没有议定事项|无.*分工|未涉及.*议定|不属于.*议定",
}

DECISION_WORDS = re.compile(r"会议决定|会议议定|责成|限期完成|务必于|责任分工|牵头单位|完成时限")


def main() -> int:
    transcript = (DIR / "transcript.txt").read_text("utf-8")
    prompt = INSTRUCTION.format(transcript=transcript)
    (DIR / "prompt.txt").write_text(prompt, encoding="utf-8")

    print("[..] 调用 moe-a3b 生成纪要 ...")
    out, usage = call_model(prompt)
    (DIR / "output.md").write_text(out, encoding="utf-8")
    print(f"[OK] 输出 {len(out)} 字；usage={usage}")

    t_digits = set(NUM_RE.findall(transcript))
    o_digits = NUM_RE.findall(out)
    bad_nums = sorted({n for n in o_digits if n not in t_digits})

    t_books = set(BOOK_RE.findall(transcript))
    o_books = BOOK_RE.findall(out)
    bad_books = sorted({b for b in o_books if b not in t_books})

    missing = [k for k, pat in REQUIRED.items() if not re.search(pat, out)]
    decisions = DECISION_WORDS.findall(out)

    score = {
        "output_chars": len(out),
        "usage": usage,
        "numbers_total": len(o_digits),
        "numbers_not_in_source": bad_nums,
        "book_titles_total": len(o_books),
        "book_titles_not_in_source": bad_books,
        "structure_missing": missing,
        "decision_phrases": decisions,
    }
    (DIR / "score.json").write_text(
        json.dumps(score, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("\n===== 确定性核对 =====")
    print(f"数字 {len(o_digits)} 个，原文找不到 {len(bad_nums)} 个: {bad_nums}")
    print(f"《》文件名 {len(o_books)} 个，原文找不到 {len(bad_books)} 个: {bad_books}")
    print(f"结构缺失 {len(missing)} 项: {missing}")
    print(f"决议性表述（编造风险）{len(decisions)} 处: {decisions}")
    print("\n===== 模型输出 =====\n")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
