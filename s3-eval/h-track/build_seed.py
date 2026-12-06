"""把已核验的听证四件套落成 h-track 种子样本（只做抽取与留存，不改写原文）。"""

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

import docx
import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).parent
HEADERS = {"User-Agent": "Mozilla/5.0"}
TODAY = datetime.now().strftime("%Y-%m-%d")

FUTIAN_RECORD = "http://www.szft.gov.cn/attachment/1/1298/1298935/10598613.docx"
FUTIAN_REPORT = "https://www.szft.gov.cn/bmxx/qxmhjdbsc/tzgg/content/post_10598536.html"
BAOAN_REPORT = "https://www.baoan.gov.cn/attachment/1/1464/1464544/11410982.docx"


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def para_text(path):
    d = docx.Document(str(path))
    return "\n".join(p.text.strip() for p in d.paragraphs if p.text.strip())


def fetch_report(url):
    # szft.gov.cn 在本机 Python/OpenSSL 下 TLS 握手失败（BAD_ECPOINT），
    # 先用 PowerShell 落盘 _probe/futian_report.html，再离线解析。
    local = BASE.parent / "_probe" / "futian_report.html"
    html = local.read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "nav", "header", "footer"]):
        tag.decompose()
    lines = [x.strip() for x in soup.get_text("\n").split("\n") if x.strip()]
    start = next(i for i, x in enumerate(lines) if x.startswith("为保障社会各界"))
    end = next(i for i, x in enumerate(lines) if x.startswith("专此报告"))
    body = lines[start:end + 1]
    # 追加落款
    for i in range(end, min(end + 6, len(lines))):
        if "香蜜湖街道办事处" in lines[i] or re.match(r"\d{4}年\d+月\d+日", lines[i]):
            body.append(lines[i])
    return "\n\n".join(dict.fromkeys(body))


def write_sample(slug, record_url, report_url, record_text, report_text, extra=None):
    d = BASE / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "record.md").write_text(
        f"<!-- source: {record_url}\n     fetched: {TODAY}\n     note: 原文照录，未改写 -->\n\n{record_text}\n",
        encoding="utf-8",
    )
    (d / "report.md").write_text(
        f"<!-- source: {report_url}\n     fetched: {TODAY}\n     note: 官方文本，未改写 -->\n\n{report_text}\n",
        encoding="utf-8",
    )
    manifest = {
        "slug": slug,
        "record": {"url": record_url, "chars": len(re.sub(r"\s", "", record_text)), "sha16": sha(record_text)},
        "report": {"url": report_url, "chars": len(re.sub(r"\s", "", report_text)), "sha16": sha(report_text)},
        "fetched_at": TODAY,
    }
    if extra:
        manifest.update(extra)
    (d / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


# 福田 2023-05-13
rec = para_text(BASE.parent / "_probe" / "szft_tingzheng.docx")
rep = fetch_report(FUTIAN_REPORT)
roster = []
for line in rec.split("\n"):
    m = re.match(r"^([\u4e00-\u9fa5]{2,4})[，,]\s*工作单位[：:]\s*(.+)$", line)
    if m:
        roster.append({"name": m.group(1).strip(), "unit": m.group(2).strip()})
m1 = write_sample(
    "futian-2023-05-13",
    FUTIAN_RECORD,
    FUTIAN_REPORT,
    rec,
    rep,
    {
        "meeting": {"title": "深圳市政府立法联系点（香蜜湖街道）工作章程等非规范性文件听证会",
                     "time": "2023-05-13", "place": "香蜜湖街道办一楼智慧指挥中心会议室", "type": "hearing"},
        "roster_parsed": roster,
        "roster_count": len(roster),
        "status": "四件中已落两件（笔录 + 报告）；公告与名单公告为检索命中，未逐页留存",
    },
)
print("futian:", m1["record"]["chars"], m1["report"]["chars"], "roster", len(roster))

# 宝安 2024-07-02（报告逐条采纳；笔录未取得）
bao = para_text(BASE.parent / "_probe" / "baoan_report.docx")
m2 = write_sample(
    "baoan-2024-07-02",
    "",
    BAOAN_REPORT,
    "（笔录未取得；本样本只有官方报告，用作金标结构样例）",
    bao,
    {
        "meeting": {"title": "《宝安区非经营性国有储备土地监管工作规范（征求意见稿）》听证会",
                     "time": "2024-07-02", "place": "宝安区土地规划监察局附楼二楼会议室", "type": "hearing"},
        "status": "只有报告；笔录待补。报告含 6 条意见 + 逐条采纳结论",
    },
)
print("baoan report:", m2["report"]["chars"])
