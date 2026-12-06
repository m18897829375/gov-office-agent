# -*- coding: utf-8 -*-
"""德城区「上会材料 .docx 原件 → 议定事项」成对采集。

与岱岳区的差别：这里输入侧是真公文原件（带签发人、汇报单位、成文日期），
产出用于补 S3 评测集的「完整公文要素」维度。
"""
import hashlib
import html
import io
import json
import re
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urljoin

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "dc"
CACHE.mkdir(parents=True, exist_ok=True)

BASE = "http://decheng.gov.cn/n30631877/n49598364/n49600792/n49718592/n49718607"
ITEMS_INDEX = BASE + "/n49718812/index.html"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}


def fetch(url: str, binary: bool = False):
    key = hashlib.sha1(url.encode()).hexdigest()[:16] + (".bin" if binary else ".html")
    p = CACHE / key
    if p.exists():
        return p.read_bytes() if binary else p.read_text("utf-8", errors="ignore")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        blob = r.read()
    p.write_bytes(blob)
    time.sleep(0.4)
    return blob if binary else blob.decode("utf-8", "ignore")


def body_text(raw: str) -> list[str]:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


TOPIC_RE = re.compile(r"^([一二三四五六七八九十]{1,3})、\s*(.*)$")
ATT_EXT = re.compile(r"\.(docx?|pdf|ofd)$", re.I)


def docx_text(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if "word/document.xml" not in z.namelist():
            return ""
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"(?is)<w:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"(?i)</w:p>", "\n", xml)
    txt = re.sub(r"<[^>]+>", "", xml)
    txt = html.unescape(txt)
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    return "\n".join(lines)


def main() -> int:
    print("[1/3] 拉议定事项列表 ...")
    raw = fetch(ITEMS_INDEX)
    pages = list(dict.fromkeys(re.findall(r'(c\d{5,}/content\.html)', raw)))
    print(f"      详情页 {len(pages)} 个")

    print("[2/3] 解析议题与附件 ...")
    pairs, stats = [], {"pages": 0, "topics": 0, "docx": 0, "doc_skipped": 0, "docx_fail": 0}
    for rel in pages:
        url = urljoin(ITEMS_INDEX, rel)
        try:
            raw = fetch(url)
        except Exception as exc:  # noqa: BLE001
            print(f"      [ERR] {url} {exc!r}")
            continue
        stats["pages"] += 1

        title_m = re.search(r"(\d{4})年[^<]{0,10}?政府第\s*(\d+)\s*次常务会议", raw)
        if not title_m:
            title_m = re.search(r"第\s*(\d+)\s*次常务会议", raw)
        meeting = f"{title_m.group(1)}年第{title_m.group(2)}次" if (title_m and title_m.lastindex == 2) \
            else (f"{title_m.group(1)}次" if title_m else rel)
        date_m = re.search(r"发布时间[:：]\s*(\d{4}-\d{2}-\d{2})", raw)
        pub = date_m.group(1) if date_m else ""

        # 附件：文件名 -> href
        att_map = {}
        for href, text in re.findall(r'href="([^"]+\.(?:docx?|pdf|ofd))"[^>]*>(.*?)</a>', raw, re.S | re.I):
            name = html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
            if name:
                att_map[name] = urljoin(url, href)

        lines = body_text(raw)
        topics, cur = [], None
        for ln in lines:
            m = TOPIC_RE.match(ln)
            if m and len(ln) < 400 and ("传达" in ln or "研究" in ln or "听取" in ln or "学习" in ln or "审议" in ln):
                cur = {"no": m.group(1), "title": m.group(2).strip(), "body": [], "atts": []}
                topics.append(cur)
                continue
            if cur is None:
                continue
            if ATT_EXT.search(ln) and len(ln) < 120:
                cur["atts"].append(ln)
            elif not ATT_EXT.search(ln):
                cur["body"].append(ln)

        for t in topics:
            gold = "\n".join(t["body"]).strip()
            gold = re.split(r"(相关链接|扫码使用手机|打印本页|【关闭本页】)", gold)[0].strip()
            t["gold"] = gold
            if len(t["gold"]) < 120:
                continue
            stats["topics"] += 1
            for aname in t["atts"]:
                href = att_map.get(aname)
                if not href:
                    continue
                if href.lower().endswith(".doc"):
                    stats["doc_skipped"] += 1
                    continue
                try:
                    text = docx_text(fetch(href, binary=True))
                except Exception:  # noqa: BLE001
                    stats["docx_fail"] += 1
                    continue
                if len(text) < 200:
                    continue
                stats["docx"] += 1
                pairs.append({
                    "pair_id": f"dc-{meeting}-{t['no']}-{len(pairs)+1}",
                    "district": "山东省德州市德城区",
                    "meeting_no": meeting,
                    "meeting_date": pub,
                    "topic_title": t["title"],
                    "input_title": aname.rsplit(".", 1)[0],
                    "input_text": text,
                    "gold_text": t["gold"],
                    "meeting_url": url,
                    "input_url": href,
                    "material_kind": "docx_original",
                    "materials_in_topic": len(t["atts"]),
                    "source": "real_public",
                })

    print("[3/3] 写出 ...")
    (DIR / "pairs-decheng.jsonl").write_text(
        "\n".join(json.dumps(p, ensure_ascii=False) for p in pairs) + "\n", encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"成对 {len(pairs)} 条 -> pairs-decheng.jsonl")
    for p in pairs[:6]:
        print(f"  {p['pair_id']:<24} in={len(p['input_text']):>5} gold={len(p['gold_text']):>4}  {p['input_title'][:36]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
