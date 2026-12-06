# -*- coding: utf-8 -*-
"""S4 主集独立验收：实时重抓（不复用缓存）+ 逐字命中 + 字段合规。

与 s4_collect.py 的区别：本脚本**不读缓存**，每条都重新 HTTP 请求，用来证明
「URL 实际打开过 200」且「金标能在该页 HTML 里逐字找到」。
"""
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
SET = DIR / "s4-eval-set-v1.jsonl"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "zh-CN,zh;q=0.9"}


def to_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style|noscript).*?</\1>", "", raw)
    t = re.sub(r"(?is)<!--.*?-->", "", t)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|td|section|article)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ").replace("\u3000", "　")
    return "\n".join(ln.strip() for ln in t.splitlines() if ln.strip())


def main() -> int:
    rows = [json.loads(ln) for ln in SET.read_text("utf-8").splitlines() if ln.strip()]
    print(f"共 {len(rows)} 条，URL {len({r['provenance']['url'] for r in rows})} 个")

    urls = []
    for r in rows:
        u = r["provenance"]["url"]
        if u not in urls:
            urls.append(u)

    pages, fails = {}, []
    for u in urls:
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=45) as resp:
                raw = resp.read()
                code = resp.status
            if code != 200:
                fails.append((u, f"HTTP {code}"))
                continue
            pages[u] = to_text(raw.decode("utf-8", "ignore"))
            print(f"  HTTP {code} 正文{len(pages[u])}字 {u[:70]}")
        except Exception as exc:  # noqa: BLE001
            fails.append((u, repr(exc)))
            print(f"  ERR {u[:70]} {exc!r}")
        time.sleep(0.6)

    ok = {"url": 0, "input": 0, "gold": 0, "field": 0}
    bad = []
    for r in rows:
        u = r["provenance"]["url"]
        t = pages.get(u)
        if not t:
            bad.append((r["id"], "页面不可用"))
            continue
        ok["url"] += 1
        e = r["expected"]
        checks = {
            "input": r["input"]["documents"][0]["text"] in t,
            "gold": all(e[k] in t for k in ("gold_answer", "gold_correct", "gold_wrong")),
            "field": (r["scenario"] == "proofread"
                      and r["real_level"] in ("L0", "L1")
                      and r["input"]["documents"][0]["source"] == "real_public"
                      and r["provenance"].get("url", "").startswith("http")),
        }
        for k, v in checks.items():
            if v:
                ok[k] += 1
            else:
                bad.append((r["id"], k))
    n = len(rows)
    print("\n验收结果：")
    for k in ("url", "input", "gold", "field"):
        print(f"  {k:6s} {ok[k]}/{n} = {ok[k] / n * 100:.1f}%")
    print(f"  real_level: {sorted({r['real_level'] for r in rows})}")
    print(f"  来源: {sorted({r['input']['documents'][0]['source'] for r in rows})}")
    print(f"  URL 失败: {len(fails)}")
    for u, why in fails:
        print("   ", u, why)
    print(f"  条目失败: {len(bad)}")
    for b in bad:
        print("   ", b)
    return 0 if not fails and not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
