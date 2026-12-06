# -*- coding: utf-8 -*-
"""s3a 发布会实录集复核：四字段、名单可溯、transcript 逐字、has_decisions、截断率。"""
import html
import json
import re
import sys
import time
import urllib.request
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
rows = [json.loads(ln) for ln in open("s3a-eval-set-v1.jsonl", encoding="utf-8") if ln.strip()]
F = ["meeting_title", "meeting_time", "attendees", "transcript"]


def norm(s: str) -> str:
    return re.sub(r"\s+", "", html.unescape(str(s or "")))


def page(blob: bytes) -> str:
    # 政府站仍有 GB2312/GBK 页面，须按编码回退解码，否则正文成乱码导致误判
    text = None
    for enc in ("utf-8", "gb18030"):
        try:
            text = blob.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = blob.decode("utf-8", "ignore")
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", text)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    return norm(html.unescape(t))


print(f"== 结构（{len(rows)} 条）==")
print("  has_decisions:", dict(Counter(r["expected"].get("has_decisions") for r in rows)))
print("  transcript_basis:", dict(Counter(r["provenance"].get("transcript_basis") for r in rows)))
print("  站点:", dict(Counter(r["provenance"].get("issuing_org") or r["origin"] for r in rows)))

miss = [k for k in F if any(not (r["input"].get(k)) for r in rows)]
print("  四字段存在空缺:", miss or "无")
print("  meeting_place 非空:", sum(1 for r in rows if r["input"].get("meeting_place")), "/", len(rows))
tl = sorted(len(r["input"]["transcript"]) for r in rows)
print(f"  transcript 字数 min/中位/max: {tl[0]} / {tl[len(tl)//2]} / {tl[-1]}")
print("  疑似截断(>=7900):", sum(1 for x in tl if x >= 7900))
print("  空 decisions / action_items:",
      sum(1 for r in rows if not (r["expected"].get("decisions"))),
      "/", sum(1 for r in rows if not (r["expected"].get("action_items"))))

print("\n== 实时复核（URL / 名单 / 逐字）==")
ok_url = ok_name = ok_txt = 0
fail = []
for n, r in enumerate(rows, 1):
    try:
        with urllib.request.urlopen(urllib.request.Request(r["provenance"]["url"], headers=UA), timeout=45) as resp:
            txt = page(resp.read())
            ok_url += resp.status == 200
    except Exception as exc:  # noqa: BLE001
        fail.append((r["id"], "url", repr(exc)[:36]))
        continue
    names = [a.get("name") for a in (r["input"].get("attendees") or [])]
    bad = [x for x in names if x and norm(x) not in txt]
    if not bad:
        ok_name += 1
    else:
        fail.append((r["id"], "name", bad[:3]))
    tr = norm(r["input"]["transcript"])
    # 去掉【姓名】标记后比对
    stripped = re.sub(r"【[^】]{1,20}】", "", tr)
    if tr in txt or stripped in txt:
        ok_txt += 1
    else:
        fail.append((r["id"], "transcript", "非页面子串"))
    time.sleep(0.15)
    if n % 10 == 0:
        print(f"      {n}/{len(rows)} ...")

print(f"  URL 200: {ok_url}/{len(rows)}")
print(f"  姓名可溯: {ok_name}/{len(rows)}")
print(f"  transcript 逐字(去【】标记后): {ok_txt}/{len(rows)}")
if fail:
    print(f"  失败 {len(fail)} 项（前 6）: {fail[:6]}")
