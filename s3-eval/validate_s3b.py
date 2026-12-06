# -*- coding: utf-8 -*-
"""S3b 评测集自检：实时 URL 200、逐字命中、名单分离、字段完整率。

    python validate_s3b.py            # 全量实时校验（不复用缓存）
"""
import json
import re
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
SRC = DIR / "s3b-eval-set-v1.jsonl"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
      "Accept-Language": "zh-CN,zh;q=0.9"}


def norm(s):
    return re.sub(r"\s+", "", s or "")


def live(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        blob = r.read()
        code = r.status
    time.sleep(0.55)
    for enc in ("utf-8", "gbk"):
        try:
            return code, blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return code, blob.decode("utf-8", "ignore")


def text_of(raw):
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|td)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    import html as _html
    return _html.unescape(t).replace("\u00a0", " ").replace("\u3000", " ")


def main():
    rows = [json.loads(l) for l in SRC.read_text("utf-8").splitlines() if l.strip()]
    stats = Counter()
    per = []
    seen_urls = Counter()
    for r in rows:
        url = r["provenance"]["url"]
        extra = r["provenance"].get("extra_urls") or []
        seen_urls[url] += 1
        d = {"id": r["id"], "url": url, "http": None, "names": 0, "name_miss": [],
             "transcript_hit": None, "decisions_hit": 0, "decisions_total": len(r["expected"]["decisions"]),
             "separated": True, "attendees": len(r["input"]["attendees"])}
        try:
            code, raw = live(url)
            d["http"] = code
            page = norm(text_of(raw))
            if extra:
                for u2 in extra:
                    _, raw2 = live(u2)
                    page += norm(text_of(raw2))
        except Exception as exc:
            d["http"] = f"ERR {exc}"
            per.append(d)
            continue
        if d["http"] == 200:
            stats["http200"] += 1
        names = [a["name"] for a in r["input"]["attendees"]] + [o["name"] for o in r["input"]["observers"]]
        for n in names:
            if n in page:
                d["names"] += 1
            else:
                d["name_miss"].append(n)
        tr = re.sub(r"^【[^】]*】", "", r["input"]["transcript"]).strip()
        d["transcript_hit"] = norm(tr) in page if tr else False
        for dec in r["expected"]["decisions"]:
            if norm(dec) in page:
                d["decisions_hit"] += 1
        att = {a["name"] for a in r["input"]["attendees"]}
        obs = {o["name"] for o in r["input"]["observers"]}
        d["separated"] = not (att & obs)
        if d["separated"]:
            stats["separated"] += 1
        if d["transcript_hit"]:
            stats["tr_hit"] += 1
        if d["decisions_hit"] == d["decisions_total"]:
            stats["dec_hit"] += 1
        per.append(d)

    n = len(rows)
    complete = sum(
        1 for r in rows
        if r["input"]["meeting_title"] and r["input"]["meeting_time"]
        and r["input"]["attendees"] and r["input"]["transcript"] and r["input"]["observers"]
    )
    with_att = sum(1 for r in rows if r["input"]["attendees"])
    with_obs = sum(1 for r in rows if r["input"]["observers"])
    out = {
        "count": n,
        "http200": stats["http200"],
        "transcript_verbatim": stats["tr_hit"],
        "decisions_verbatim_all": stats["dec_hit"],
        "attendees_observers_separated": stats["separated"],
        "full_4_fields": complete,
        "rows_with_attendees": with_att,
        "rows_with_observers": with_obs,
        "per_sample": per,
    }
    (DIR / "s3b-verify.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "per_sample"}, ensure_ascii=False, indent=1))
    for d in per:
        if d["http"] != 200 or not d["transcript_hit"] or d["decisions_hit"] != d["decisions_total"] or d["name_miss"]:
            print("  !", d["id"], d["http"], "tr", d["transcript_hit"], "dec", d["decisions_hit"],
                  "/", d["decisions_total"], d["name_miss"])


if __name__ == "__main__":
    main()
