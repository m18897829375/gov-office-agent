# -*- coding: utf-8 -*-
"""从中国政府网公开的《国务院政策例行吹风会文字实录》构建 S3 输入。

数据 100% 真实：公开页面、公开发布、原文照录，不改写内容。
"""
import html
import re
import pathlib
import sys

sys.stdout.reconfigure(encoding="utf-8")

DIR = pathlib.Path(__file__).resolve().parent
RAW = DIR / "raw.html"
OUT = DIR / "transcript.txt"

SPEAKER_RE = re.compile(r"^\[\s*([^\]]{2,40})\s*\]\s*(.*)$", re.S)
TS_RE = re.compile(r"\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s*$")


def main() -> int:
    raw = RAW.read_text("utf-8", errors="ignore")
    raw = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    raw = re.sub(r"(?i)</li\s*>|<br\s*/?>|</p\s*>", "\n", raw)
    text = re.sub(r"(?s)<[^>]+>", "", raw)
    text = html.unescape(text)

    turns = []
    for line in text.splitlines():
        line = line.strip().replace("\u00a0", " ")
        if not line.startswith("["):
            continue
        m = SPEAKER_RE.match(line)
        if not m:
            continue
        speaker, body = m.group(1).strip(), m.group(2).strip()
        ts = TS_RE.search(body)
        time = ts.group(1) if ts else ""
        if ts:
            body = body[: ts.start()].strip()
        if len(body) < 10:
            continue
        turns.append({"speaker": speaker, "time": time, "text": body})

    if len(turns) < 10:
        print(f"[FAIL] 只解析到 {len(turns)} 条发言，页面结构可能变了")
        return 1

    lines = []
    for t in turns:
        lines.append(f"【{t['speaker']}】（{t['time']}）\n{t['text']}\n")
    body = "\n".join(lines)
    header = (
        "# 会议记录（真实公开材料）\n"
        "# 来源：中国政府网《国务院政策例行吹风会（2022年9月5日）文字实录》\n"
        "# URL：https://www.gov.cn/xinwen/2022zccfh/25/wzsl.htm\n"
        "# 说明：原文照录，仅做分段；时间戳保留，供核对\n\n"
    )
    OUT.write_text(header + body, encoding="utf-8")

    chars = sum(len(t["text"]) for t in turns)
    speakers = sorted({t["speaker"] for t in turns})
    print(f"[OK] 发言 {len(turns)} 条，发言人 {len(speakers)} 位，正文 {chars} 字")
    print(f"[OK] 写入 {OUT}")
    for s in speakers:
        print(f"  - {s}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
