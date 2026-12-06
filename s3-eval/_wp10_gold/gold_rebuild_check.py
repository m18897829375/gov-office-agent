# -*- coding: utf-8 -*-
"""一键复核：v2 金标里每条 quote 是否在指定文件里按空白归一化逐字命中。

只读：eval-100-set-v2.jsonl + corpus.jsonl + s1b-corpus-additions.jsonl + fetched/*.txt

输出（最后三行固定格式，便于 grep）：
    rebuilt_ok=<命中数>/<rebuilt 条数>
    needs_corpus=<条数>  (抽查其 snippet 是否在抓取缓存页面里命中)
    unanswerable=<条数>
 exit 0 当且仅当 rebuilt 档 100% 命中、且 needs_corpus 档的 snippet 也全部命中抓取缓存。
"""
import json
import re
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent
S3 = DIR.parent
V2 = DIR / "eval-100-set-v2.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
S1B_ADD = S3 / "_wp3_e194" / "index" / "s1b-corpus-additions.jsonl"
FETCHED = DIR / "fetched"

WS = re.compile(r"[\s\u00a0\u3000\u200b\ufeff]+")


def flat(s: str) -> str:
    return WS.sub("", s or "")


def load_jsonl(p: Path):
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


def corpus_texts():
    t = {}
    for d in load_jsonl(CORPUS):
        t[d["doc_id"]] = d["text"]
    if S1B_ADD.exists():
        for d in load_jsonl(S1B_ADD):
            ev = (d.get("evidence") or "")
            t.setdefault(d["doc_id"], (d.get("article") or "") + " " + ev)
    return t


def main() -> int:
    if not V2.exists():
        print("missing eval-100-set-v2.jsonl", file=sys.stderr)
        return 2
    items = load_jsonl(V2)
    ctext = corpus_texts()

    rebuilt = needs = unans = 0
    bad = []
    checked = 0
    for it in items:
        for i, c in enumerate(it.get("required_citations_v2") or [], 1):
            tier = c.get("tier")
            quote = flat(c.get("quote") or "")
            mf = (c.get("match") or {}).get("file") or ""
            if tier == "rebuilt":
                rebuilt += 1
                did = c.get("doc_id")
                if not did or did not in ctext:
                    bad.append((it["id"], i, "rebuilt 但 doc_id 不在语料", did))
                    continue
                if not quote:
                    bad.append((it["id"], i, "rebuilt 但 quote 为空", did))
                    continue
                checked += 1
                if quote not in flat(ctext[did]):
                    bad.append((it["id"], i, "quote 未在文件里逐字命中", did))
            elif tier == "needs_corpus_add":
                needs += 1
                if not quote:
                    bad.append((it["id"], i, "needs_corpus_add 但 snippet 为空", mf))
                    continue
                p = Path(mf) if mf else None
                if p is None or not p.exists():
                    bad.append((it["id"], i, "needs_corpus_add 缺抓取缓存", mf))
                    continue
                checked += 1
                did = c.get("doc_id")
                if did and did in ctext:  # s1b 索引条目：按入库文本核
                    if quote not in flat(ctext[did]):
                        bad.append((it["id"], i, "snippet 未在 s1b 条目里命中", did))
                    continue
                # 官方页：从 html 重新抽文本再核（独立于构建时的 .txt）
                if p.suffix.lower() in (".html", ".htm"):
                    try:
                        sys.path.insert(0, str(S3 / "_cache" / "s1kb"))
                        from kbtext import lines_of  # noqa: PLC0415
                        src = "\n".join(lines_of(p.read_text("utf-8", errors="ignore")))
                    except Exception:  # noqa: BLE001
                        src = p.read_text("utf-8", errors="ignore")
                else:
                    src = p.read_text("utf-8", errors="ignore")
                if quote not in flat(src):
                    bad.append((it["id"], i, "snippet 未在抓取缓存里命中", mf))
            else:
                unans += 1

    print(f"items={len(items)} cites={rebuilt + needs + unans} verified={checked}")
    for b in bad[:40]:
        print("  FAIL", b)
    ok_rebuilt = rebuilt - len([b for b in bad if "rebuilt" in b[2]])
    print(f"rebuilt_ok={ok_rebuilt}/{rebuilt}")
    print(f"needs_corpus={needs}")
    print(f"unanswerable={unans}")
    ok = (len(bad) == 0)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
