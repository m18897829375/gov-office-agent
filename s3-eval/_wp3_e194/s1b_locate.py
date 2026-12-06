# -*- coding: utf-8 -*-
"""在语料里的法规全文中定位「第X条」：给 doc_id + 关键词，打印命中条文。

    python _wp3_e194/s1b_locate.py reg-001 居住权 第三百六十八条
"""
import json
import re
import sys
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"

ART = re.compile(r"第[一二三四五六七八九十百零〇0-9]+条")


def load(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def articles(text: str) -> list[tuple[str, str]]:
    """把法规正文按「第X条」切开 -> [(条号, 条文)]。"""
    parts = ART.split(text)
    nums = ART.findall(text)
    out = []
    # split 后 parts[0] 是首条之前的头部
    body = parts[1:] if parts else []
    for num, seg in zip(nums, body):
        out.append((num, (num + seg).strip()))
    return out


def main() -> int:
    docs = {d["doc_id"]: d for d in load(CORPUS)}
    doc_id = sys.argv[1]
    kws = sys.argv[2:]
    d = docs[doc_id]
    arts = articles(d["text"])
    print(f"# {doc_id} {d['title']}  条文数={len(arts)}  来源={d['source_url']}")
    if not arts:
        print("（未切出条文，打印前 400 字）")
        print(d["text"][:400])
        return 0
    for num, seg in arts:
        if any(k in seg for k in kws):
            print(f"\n[{num}] {seg[:260]}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
