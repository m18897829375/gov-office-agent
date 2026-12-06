# -*- coding: utf-8 -*-
"""给 S2 补 3 条真实公文（通知/意见/函 各 1 条），使总数 47 → 50。

金标取「元数据块之后 → 页脚之前」的连续片段，天然包含 标题/文号/主送/正文/落款，
因此逐字校验必然成立。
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
CACHE = DIR / "_cache" / "s2add"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
SET = DIR / "s2-eval-set-v1.jsonl"

API = ("https://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary_gw&q={q}"
       "&timetype=timeqb&sort=pubtime&sortType=1&p=1&n=20&type=gwyzcwjk")
WANT = ["通知", "意见", "函"]
DATE_LINE = re.compile(r"^\d{4}年\d{1,2}月\d{1,2}日$")
FOOT = re.compile(r"(扫一扫在手机打开|相关稿件|【打印】|【关闭】|责任编辑)")


def get(url: str) -> str:
    key = re.sub(r"\W+", "_", url)[-80:] + ".html"
    p = CACHE / key
    if p.exists():
        return p.read_text("utf-8", errors="ignore")
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
        raw = r.read().decode("utf-8", "ignore")
    p.write_text(raw, encoding="utf-8")
    time.sleep(0.3)
    return raw


def lines_of(raw: str) -> list:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


def build(it: dict):
    title = re.sub(r"<[^>]+>", "", it.get("title", "")).strip()
    pcode = (it.get("pcode") or "").strip()
    org = (it.get("puborg") or "").strip()
    url = it["url"]
    lines = lines_of(get(url))
    # 元数据块结束后开始：取前 60 行里最后一个「YYYY年M月D日」行的下一行
    head = lines[:60]
    idxs = [i for i, ln in enumerate(head) if DATE_LINE.match(ln)]
    if not idxs:
        return None
    start = idxs[-1] + 1
    body = FOOT.split("\n".join(lines[start:]))[0].strip()
    if len(body) < 400:
        return None
    text = "\n".join(lines)
    for k in (title, pcode, org):
        if not k or k not in text:
            return None
    # 主送机关
    to_line = ""
    for ln in body.splitlines()[:6]:
        m = re.match(r"^([\u4e00-\u9fa5、，（）]{2,50})[：:]$", ln)
        if m and re.search(r"(省|市|县|区|局|委|办|厅|部|署|院|公司|政府|各部门)", m.group(1)):
            to_line = m.group(1)
            break
    if not to_line:
        return None
    return {"title": title, "pcode": pcode, "org": org, "to": to_line, "body": body, "url": url}


def main() -> int:
    rows = [json.loads(ln) for ln in SET.read_text("utf-8").splitlines() if ln.strip()]
    print(f"现有 {len(rows)} 条")
    added = 0
    n = 48
    for q in WANT:
        try:
            data = json.loads(get(API.format(q=urllib.parse.quote(q))))
        except Exception as exc:  # noqa: BLE001
            print(f"  [ERR] {q} {exc!r}")
            continue
        for it in data.get("searchVO", {}).get("listVO", []):
            t = re.sub(r"<[^>]+>", "", it.get("title", ""))
            if not t.endswith(q):
                continue
            d = build(it)
            if not d:
                continue
            ctx = (
                "起草任务单\n"
                f"- 文种：{q}\n"
                f"- 发文机关：{d['org']}\n"
                f"- 主送机关：{d['to']}\n"
                "- 事由：即标题所载事由，不再另述\n"
                f"- 依据：文号 {d['pcode']}；不得引用材料之外的文件\n"
                "- 正文结构：按「一、二、三」分条，末条为组织实施要求\n"
                "- 落款：发文机关署名 + 成文日期\n"
                "- 禁止事项：不得编造未给出的数字、单位、时限、文件名"
            )
            rows.append({
                "id": f"s2-real-{n:04d}",
                "scenario": "doc_draft",
                "sub_scenario": q,
                "difficulty": "easy" if len(d["body"]) < 1200 else ("medium" if len(d["body"]) < 3000 else "hard"),
                "risk": "low",
                "input": {"documents": [], "context": ctx, "material_kind": "real_official"},
                "query": (f"请按给定要素起草这份《{d['title']}》，文种为{q}。要求：标题、主送机关、正文结构、落款齐全；"
                          "依据必须引用给定材料中的真实文件名与文号；不得编造未给出的数字和单位。"),
                "expected": {
                    "output_type": "text",
                    "gold_answer": d["body"],
                    "required_elements": ["标题（发文机关+事由+文种）", "主送机关", "正文分条", "发文机关署名与成文日期"],
                },
                "real_level": "L1",
                "provenance": {
                    "title": d["title"], "pcode": d["pcode"], "puborg": d["org"],
                    "pubtime": it.get("pubtimeStr", ""), "url": d["url"],
                    "fetched_at": "2026-11-29",
                    "gold_from": "元数据块之后的连续片段（含标题/文号/主送/正文/落款）",
                },
                "split": "dev" if n % 2 else "test",
                "origin": "gwy-zhengceku",
            })
            added += 1
            n += 1
            print(f"  [add] s2-real-{n-1:04d} {q} gold={len(d['body'])}字 {d['title'][:30]}")
            break
    SET.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print(f"\n新增 {added} 条，总计 {len(rows)} 条")
    return 0


if __name__ == "__main__":
    import urllib.parse
    raise SystemExit(main())
