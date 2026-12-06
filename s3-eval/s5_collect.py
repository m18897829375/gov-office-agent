# -*- coding: utf-8 -*-
"""构建 S5 字段抽取评测集（L0）：源文真实、金标来自官方字段。

金标字段全部取自政府网站自身的元数据或原文逐字：
  标题 / 发文字号 / 发文机关 / 成文日期 / 主送机关
每条都做「金标字段必须在原文中逐字出现」的校验，不通过即丢弃。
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
CACHE = DIR / "_cache" / "s5"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
TARGET = 30

API = ("https://sousuo.www.gov.cn/search-gov/data?t={ch}&q=&timetype=timeqb"
       "&sort=pubtime&sortType=1&p={p}&n=50&type=gwyzcwjk")
CHANNELS = [("zhengcelibrary_gw", "国务院"), ("zhengcelibrary_bm", "部门")]

META = {
    "index": re.compile(r"索\s*引\s*号[：:]\s*([0-9A-Za-z/．.\-]+)"),
    "topic": re.compile(r"主题分类[：:]\s*([^\n]{2,40})"),
    "org": re.compile(r"发文机关[：:]\s*([^\n]{2,40})"),
    "signed": re.compile(r"成文日期[：:]\s*(\d{4}年\d{1,2}月\d{1,2}日)"),
    "pcode": re.compile(r"发文字号[：:]\s*([^\n]{2,40})"),
}
TO_RE = re.compile(r"^([\u4e00-\u9fa5、，（）()]{2,60})[：:]$")
ORG_HINT = re.compile(r"(省|市|县|区|局|委|办|厅|部|署|院|公司|政府|各部门|各直属机构|人民政府)")
BAD_HINT = re.compile(r"(包括|如下|以下|是指|应当|必须|主要|链接|其中|规定|办法|要求)")
# 行政法规体裁本身不带主送机关
NO_TO_TITLE = re.compile(r"(条例|规定|办法|细则)$")


def find_to(lines: list, title: str) -> tuple:
    """返回 (主送机关, 是否允许为空)。"""
    for ln in lines[:80]:
        m = TO_RE.match(ln)
        if not m:
            continue
        v = m.group(1).strip()
        if len(v) > 40 or BAD_HINT.search(v):
            continue
        if re.search(r"(分类|机关|日期|字号|标题|索引号|主题词)[：:]", ln):
            continue
        if not ORG_HINT.search(v):
            continue
        return v, True
    return "", bool(NO_TO_TITLE.search(title))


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


def cn_date(s: str) -> str:
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""


def collect_meta() -> list:
    out, seen = [], set()
    for ch, _label in CHANNELS:
        for page in (1, 2):
            try:
                data = json.loads(get(API.format(ch=ch, p=page)))
            except Exception as exc:  # noqa: BLE001
                print(f"  [ERR] {ch} p{page} {exc!r}")
                continue
            for it in data.get("searchVO", {}).get("listVO", []):
                u = it.get("url", "")
                if not u or u in seen:
                    continue
                seen.add(u)
                out.append(it)
            time.sleep(0.3)
    return out


def build(it: dict) -> dict | None:
    url = it["url"]
    try:
        raw = get(url)
    except Exception:  # noqa: BLE001
        return None
    lines = lines_of(raw)
    text = "\n".join(lines)

    title = re.sub(r"<[^>]+>", "", it.get("title", "")).strip()
    pcode_api = (it.get("pcode") or "").strip()
    org_api = (it.get("puborg") or "").strip()

    m_signed = META["signed"].search(text)
    signed = cn_date(m_signed.group(1)) if m_signed else ""
    m_pcode = META["pcode"].search(text)
    pcode = pcode_api or (m_pcode.group(1).strip() if m_pcode else "")
    m_org = META["org"].search(text)
    org = org_api or (m_org.group(1).strip() if m_org else "")

    # 主送机关：以「：」结尾、像机关名、且不是元数据行
    to_line, to_ok = find_to(lines, title)
    if not to_ok:
        return None

    # 正文：从「版头」开始（包含标题行与发文字号行），到页脚之前。
    # 关键：不能从主送机关起截，否则发文字号不在输入里，抽取任务不成立。
    idx = None
    if pcode:
        idx = next((i for i, ln in enumerate(lines) if ln.strip() == pcode), None)
    if idx is None and title:
        idx = next((i for i, ln in enumerate(lines) if ln.strip() == title), None)
    if idx is None and to_line:
        idx = next((i for i, ln in enumerate(lines) if ln.startswith(to_line)), None)
    if idx is None:
        return None
    start = max(0, idx - 2)          # 带上紧邻的标题/机关行
    body = re.split(r"(扫一扫在手机打开|相关稿件|【打印】|【关闭】|责任编辑)", "\n".join(lines[start:]))[0]

    fields = {"标题": title, "发文字号": pcode, "发文机关": org, "成文日期": signed, "主送机关": to_line}
    # 逐字校验：非空文本字段必须在原文出现
    for k in ("标题", "发文字号", "发文机关", "主送机关"):
        if fields[k] and fields[k] not in text:
            return None
    if not fields["标题"] or not fields["发文字号"] or not fields["发文机关"]:
        return None
    if not signed or signed [:4] not in text:
        return None
    if len(body) < 300:
        return None

    return {
        "fields": fields,
        "body": body,
        "url": url,
        "topic": (META["topic"].search(text).group(1).strip() if META["topic"].search(text) else ""),
        "index": (META["index"].search(text).group(1).strip() if META["index"].search(text) else ""),
        "list_title": title,
        "pubtime_str": it.get("pubtimeStr", ""),
    }


def main() -> int:
    print("[1/3] 拉元数据 ...")
    metas = collect_meta()
    print(f"      {len(metas)} 条候选")

    print("[2/3] 抓正文并抽字段 ...")
    items, dropped = [], 0
    for i, it in enumerate(metas, 1):
        if len(items) >= TARGET:
            break
        d = build(it)
        if not d:
            dropped += 1
            continue
        n = len(items) + 1
        items.append({
            "id": f"s5-real-{n:04d}",
            "scenario": "extraction",
            "sub_scenario": "公文要素抽取",
            "difficulty": "easy" if len(d["body"]) < 1500 else ("medium" if len(d["body"]) < 4000 else "hard"),
            "risk": "low",
            "input": {
                "documents": [{"doc_id": f"doc-{n:03d}", "title": d["list_title"], "text": d["body"], "source": "real_public"}],
                "context": "政务办公助手需要把来文登记进台账，需从公文正文中抽取关键要素。",
            },
            "query": ("从下面这份公文中抽取要素，输出严格 JSON（不要解释、不要 markdown 代码块）：\n"
                      '{"标题": "", "发文字号": "", "发文机关": "", "成文日期": "YYYY-MM-DD", "主送机关": ""}\n'
                      "规则：只填文中确实出现的内容；文中没有的字段填空字符串，不得推测或编造。"),
            "expected": {
                "output_type": "json",
                "gold_answer": json.dumps(d["fields"], ensure_ascii=False),
                "required_fields": ["标题", "发文字号", "发文机关", "成文日期", "主送机关"],
            },
            "real_level": "L0",
            "provenance": {
                "list_title": d["list_title"], "index": d["index"], "topic": d["topic"],
                "published": d["pubtime_str"], "url": d["url"], "fetched_at": "2026-11-29",
            },
            "split": "test" if n % 3 == 0 else "dev",
            "origin": "gwy-zhengceku",
        })
        if n % 5 == 0:
            print(f"      {n}/{TARGET} ...")

    out = DIR / "s5-eval-set-v1.jsonl"
    out.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in items) + "\n", encoding="utf-8")
    print(f"[3/3] 生成 {len(items)} 条（丢弃 {dropped} 条不合格），写入 {out}")

    from collections import Counter
    print("  难度:", dict(Counter(x["difficulty"] for x in items)))
    print("  主题 top5:", Counter(x["provenance"]["topic"][:12] for x in items).most_common(5))
    lens = sorted(len(x["input"]["documents"][0]["text"]) for x in items)
    if lens:
        print(f"  正文长度 min/med/max: {lens[0]} / {lens[len(lens)//2]} / {lens[-1]}")
    for x in items[:3]:
        print(f"\n  {x['id']} {x['difficulty']} 正文{len(x['input']['documents'][0]['text'])}字")
        print("   金标:", x["expected"]["gold_answer"][:150])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
