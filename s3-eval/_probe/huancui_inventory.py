"""环翠区常务会议公开页清点：视频、官方纪要、出席名单、责任人/时限线索。只读公开页面。"""

import json
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "http://www.huancui.gov.cn/ztCwhyWebList?id={}"
OUT = Path(__file__).parent / "huancui_minutes_inventory.json"
HEADERS = {"User-Agent": "Mozilla/5.0"}

rows = []
for mid in range(75, 145):
    rec = {"id": mid, "url": BASE.format(mid)}
    try:
        r = requests.get(rec["url"], headers=HEADERS, timeout=25)
        r.encoding = "utf-8"
        rec["status"] = r.status_code
        html = r.text
        soup = BeautifulSoup(html, "lxml")

        m = re.search(r'<div class="zthy_tit">.*?<b>(.*?)</b>', html, re.S)
        rec["title"] = re.sub(r"<[^>]+>", "", m.group(1)).strip() if m else ""

        videos = re.findall(r"https?://[^\"'\s]+?\.mp4", html)
        rec["video"] = videos[0] if videos else ""

        box = soup.select_one("div.zthy_watch div.txt")
        content = box.get_text("\n", strip=True) if box else ""
        content = re.sub(r"\n{2,}", "\n", content)
        rec["content"] = content
        rec["content_len"] = len(re.sub(r"\s", "", content))

        att = re.search(r"区领导([^。]{2,90}?)等?出席会议", content)
        rec["attendees_raw"] = att.group(1) if att else ""
        rec["attendee_count"] = (
            len([x for x in re.split(r"[、，,]", att.group(1)) if x.strip()]) if att else 0
        )

        rec["n_yantao"] = content.count("会议研究")
        rec["n_tongguo"] = content.count("研究通过")
        rec["n_chuanda"] = content.count("传达")
        rec["n_yaoqiu"] = content.count("要求")
        rec["has_owner"] = bool(re.search(r"牵头|责任单位|由[^。，]{2,15}(局|办|委|中心)", content))
        rec["owner_hits"] = re.findall(r"[^。；]{0,12}(?:牵头|责任单位)[^。；]{0,20}", content)[:3]
        rec["has_deadline"] = bool(
            re.search(r"\d+月底前|\d+月\d+日前|年底前|季度末|上半年|下半年|\d+月底", content)
        )
        rec["deadline_hits"] = re.findall(
            r"[^。；]{0,10}(?:\d+月底前|\d+月\d+日前|年底前|季度末)[^。；]{0,10}", content
        )[:3]
        rec["has_no_public_observer"] = "未邀请公众代表列席" in content
    except Exception as e:  # noqa: BLE001
        rec["status"] = "ERR"
        rec["error"] = str(e)[:200]
    rows.append(rec)
    time.sleep(0.15)

OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

ok = [r for r in rows if r.get("status") == 200]
print(f"pages={len(rows)} ok={len(ok)}")
print(f"有视频={sum(1 for r in ok if r.get('video'))}")
print(f"有出席名单={sum(1 for r in ok if r.get('attendee_count'))}")
print(f"有牵头/责任单位={sum(1 for r in ok if r.get('has_owner'))}")
print(f"有显式时限={sum(1 for r in ok if r.get('has_deadline'))}")
lens = sorted(r["content_len"] for r in ok)
print(f"纪要字数 min/median/max = {lens[0]}/{lens[len(lens)//2]}/{lens[-1]}")
print(f"平均议题数(会议研究) = {sum(r['n_yantao'] for r in ok)/len(ok):.1f}")
print("样例:", json.dumps(ok[45], ensure_ascii=False)[:600])
