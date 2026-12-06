#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 corpus.json 渲染成可入库的 Markdown，并生成 manifest（哈希 + 版本）。

用法:
    python build_kb.py                # 输出到 kb/docs/ 与 kb/manifest.json
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CORPUS = ROOT / "corpus.json"
OUT_DIR = ROOT / "docs"


def cn_num(n: int) -> str:
    digits = "零一二三四五六七八九"
    if n < 10:
        return digits[n]
    if n < 20:
        return "十" + (digits[n % 10] if n % 10 else "")
    if n < 100:
        return digits[n // 10] + "十" + (digits[n % 10] if n % 10 else "")
    raise ValueError(f"article number too large: {n}")


def render(doc: dict) -> str:
    lines = [
        f"# {doc['title']}",
        "",
        f"- 文号：{doc['number']}",
        f"- 发布机关：{doc['issuer']}",
        f"- 成文日期：{doc['date']}",
        f"- 施行日期：{doc['effective']}",
        "",
    ]
    for art in doc["articles"]:
        lines.append(f"## 第{cn_num(art['no'])}条")
        lines.append("")
        lines.append(art["text"])
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {
        "kb_version": corpus["kb_version"],
        "generated_at": corpus["generated_at"],
        "docs": [],
    }
    for doc in corpus["docs"]:
        text = render(doc)
        path = OUT_DIR / f"{doc['doc_id']}.md"
        path.write_text(text, encoding="utf-8")
        manifest["docs"].append(
            {
                "doc_id": doc["doc_id"],
                "number": doc["number"],
                "title": doc["title"],
                "file": f"docs/{path.name}",
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
                "n_articles": len(doc["articles"]),
            }
        )
        print(f"[ok] {path.relative_to(ROOT)}  ({len(doc['articles'])} 条)")
    (ROOT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[ok] manifest.json  kb_version={manifest['kb_version']}")


if __name__ == "__main__":
    main()
