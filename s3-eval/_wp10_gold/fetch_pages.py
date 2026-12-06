# -*- coding: utf-8 -*-
"""抓取「不在语料里」的官方页，落 _wp10_gold/fetched/（html + 纯文本）。

只抓 eval-100 里已记录的 answer_url（官方站），限速交给 s1_util（>=0.6s/站）。
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "_cache" / "s1kb"))

import s1_util  # noqa: E402
from kbtext import lines_of  # noqa: E402
import goldlib as G  # noqa: E402

OUT = Path(__file__).resolve().parent / "fetched"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> int:
    items = G.load_items()
    docs = G.load_corpus()
    urls = {d["source_url"] for d in docs.values()}
    todo, seen = [], set()
    for it in items:
        u = it["provenance"].get("answer_url", "")
        if u and u not in urls and u not in seen:
            seen.add(u)
            todo.append((it["id"], u))
    print(f"todo={len(todo)}", flush=True)
    ok = fail = 0
    log = []
    for i, (iid, url) in enumerate(todo, 1):
        p_html = OUT / f"{iid}.html"
        p_txt = OUT / f"{iid}.txt"
        try:
            raw, st = s1_util.fetch(url)
            p_html.write_text(raw, encoding="utf-8")
            txt = "\n".join(lines_of(raw))
            p_txt.write_text(txt, encoding="utf-8")
            ok += 1
            log.append({"id": iid, "url": url, "status": st, "chars": len(txt), "ok": True})
            print(f"[{i}/{len(todo)}] {iid} {st} chars={len(txt)}", flush=True)
        except Exception as e:  # noqa: BLE001
            fail += 1
            log.append({"id": iid, "url": url, "status": None, "error": repr(e), "ok": False})
            print(f"[{i}/{len(todo)}] {iid} FAIL {e!r}", flush=True)
    (OUT / "_fetch_log.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"ok={ok} fail={fail}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
