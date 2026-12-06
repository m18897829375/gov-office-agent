# -*- coding: utf-8 -*-
"""把报告里的 45 篇清单表替换成从 manifest/corpus-additions 生成的真实表（防手写错）。"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
S3 = HERE.parent
rep = (HERE / "INDEX-EXPAND-REPORT.md").read_text("utf-8")
adds = {
    json.loads(l)["doc_id"]: json.loads(l)
    for l in (HERE / "corpus-additions.jsonl").read_text("utf-8").splitlines()
    if l.strip()
}
man = json.loads((HERE / "additions-manifest.json").read_text("utf-8"))

rows = ["| doc_id | 标题（页面 ArticleTitle/&lt;title&gt;，超 60 字截断） | 类型 | 字数 | 来源 | 依赖 evidence id |",
        "|---|---|---|---|---|---|"]
for d in man["docs"]:
    did = d["doc_id"]
    a = adds[did]
    title = a["title"]
    if len(title) > 60:
        title = title[:60] + "…"
    src = "缓存复用" if a["source"].startswith("fetched-cache") else "**现场抓取**"
    rows.append(
        f"| {did} | {title} | {a['doc_type']} | {a['chars']} | {src} | {', '.join(d['evidence_ids'])} |"
    )
table = "\n".join(rows)

start = rep.index("| doc_id | 标题")
end = rep.index("> 表中 evidence id")
new = rep[:start] + table + "\n\n" + rep[end:]
(HERE / "INDEX-EXPAND-REPORT.md").write_text(new, encoding="utf-8")
print("replaced table rows:", len(rows) - 2)
