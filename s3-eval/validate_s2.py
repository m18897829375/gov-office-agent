# -*- coding: utf-8 -*-
"""按 EVAL-RULES §6 校验 S2 公文初稿集：逐字 / 来源 / 防泄漏（分口径）。"""
import html
import json
import re
import sys
import time
import urllib.request
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
rows = [json.loads(ln) for ln in open("s2-eval-set-v1.jsonl", encoding="utf-8") if ln.strip()]


def page_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    return re.sub(r"\s+", "", html.unescape(t))


def norm(s: str) -> str:
    return re.sub(r"\s+", "", html.unescape(str(s or "")))


def grams(s: str, n: int = 8) -> set:
    s = norm(s)
    return {s[i:i + n] for i in range(max(0, len(s) - n + 1))}


def lcs_len(a: str, b: str) -> int:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > best:
                    best = cur[j]
        prev = cur
    return best


def body_only(gold: str) -> str:
    """去掉标题行、文号行、主送行、落款，只留正文。"""
    lines = [ln for ln in gold.splitlines() if ln.strip()]
    if len(lines) <= 4:
        return gold
    core = lines[1:]                       # 去标题
    core = [ln for ln in core if not re.match(r"^[\u4e00-\u9fa5]{1,8}〔\d{4}〕\d+号$", ln.strip())]
    core = [ln for ln in core if not ln.strip().endswith("：")]   # 主送
    core = [ln for ln in core if not re.match(r"^\s*[〇零一二三四五六七八九]{4}年.*日\s*$", ln.strip())]
    return "\n".join(core)


print(f"== 结构 / 来源（{len(rows)} 条）==")
print("  sub_scenario:", dict(Counter(r["sub_scenario"] for r in rows)))
print("  origin      :", dict(Counter(r["origin"] for r in rows)))
print("  difficulty  :", dict(Counter(r["difficulty"] for r in rows)))
print("  split       :", dict(Counter(r["split"] for r in rows)))
print("  real_level  :", dict(Counter(r["real_level"] for r in rows)))
bad_src = [r["id"] for r in rows for d in r["input"]["documents"] if d.get("source") != "real_public"]
bad_url = [r["id"] for r in rows if not r["provenance"].get("url", "").startswith("http")]
print(f"  非 real_public 参考材料: {sorted(set(bad_src)) or '无'}")
print(f"  缺 provenance.url: {bad_url or '无'}")
print(f"  带参考材料: {sum(1 for r in rows if r['input']['documents'])}")

print("\n== 逐字校验（实时抓 provenance.url）==")
cache, ok, bad = {}, 0, []
for r in rows:
    u = r["provenance"]["url"]
    if u not in cache:
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30) as resp:
                cache[u] = page_text(resp.read().decode("utf-8", "ignore"))
            time.sleep(0.25)
        except Exception as exc:  # noqa: BLE001
            cache[u] = ""
            bad.append((r["id"], repr(exc)[:50]))
    txt = cache[u]
    if txt and norm(r["expected"]["gold_answer"]) in txt:
        ok += 1
    elif txt:
        bad.append((r["id"], "gold 非原文子串"))
print(f"  逐字命中: {ok}/{len(rows)} = {ok/len(rows):.1%}")
if bad:
    print(f"  失败: {bad[:6]}")

print("\n== 防泄漏（三种口径）==")
over_ctx, over_gold, lcss, title_leak, date_leak = [], [], [], 0, 0
worst = []
for r in rows:
    ctx, gold = r["input"]["context"], r["expected"]["gold_answer"]
    g, c = grams(gold), grams(ctx)
    if g:
        over_gold.append((len(c & g) / len(g), r["id"]))
    if c:
        over_ctx.append((len(c & g) / len(c), r["id"]))
    lcss.append((lcs_len(ctx, gold), r["id"]))
    if norm(r["provenance"]["title"]) and norm(r["provenance"]["title"])[:20] in norm(ctx):
        title_leak += 1
    if norm(r["provenance"].get("pubtime", ""))[:10] and r["provenance"]["pubtime"][:4] in ctx:
        date_leak += 1
    # 去掉标题/文号/主送/落款后，正文与 context 的重合
    bo = grams(body_only(gold))
    body_ov = len(c & bo) / len(bo) if bo else 0.0
    worst.append((body_ov, len(c & g) / len(c) if c else 0, r["id"], r["sub_scenario"]))

def stat(name, pairs, th):
    over = [x for x, _ in pairs if x > th]
    mx = max(pairs, key=lambda x: x[0])
    print(f"  {name:<26} >{th:.0%}: {len(over):>2}/{len(pairs)}   max={mx[0]:.2%} ({mx[1]})")

stat("8-gram ÷ gold", over_gold, 0.05)
stat("8-gram ÷ context", over_ctx, 0.05)
lcs_pairs = [(float(n), i) for n, i in lcss]
stat("LCS > 20 字", lcs_pairs, 20)
print(f"  context 含标题: {title_leak}/{len(rows)}   context 含成文年份: {date_leak}/{len(rows)}")

worst.sort(reverse=True)
print("\n  正文段与 context 重合最高的 5 条（去掉标题/文号/主送/落款后）：")
for bo, oc, i, sc in worst[:5]:
    print(f"    {i} {sc}  正文重合={bo:.1%}  ÷context={oc:.1%}")
