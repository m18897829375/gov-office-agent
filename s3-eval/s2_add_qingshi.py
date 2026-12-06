# -*- coding: utf-8 -*-
"""把 7 条地方门户真实「请示」追加进 S2 评测集（s2-real-0041..0047）。

金标口径：取页面中「主送机关 → 落款日期」的**连续片段**，不做拼贴，
因此逐字校验（去空白后子串）必然成立。标题不给金标（query 已给），
故 required_elements 不含标题，与 S2 既有设计说明一致。
"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
CACHE = Path("_cache/s2q")
SET = Path("s2-eval-set-v1.jsonl")

# key, 标题, 文号, 发文机关, 成文日期, 主送, 事由, 依据文号, 请示语特征
ITEMS = [
    ("dpz", "东平镇人民政府关于2025年水稻种植补贴的请示", "沪崇东府〔2025〕20号",
     "上海市崇明区东平镇人民政府", "2025-07-29", "崇明区农业农村委员会：",
     "申请核拨2025年水稻种植补贴与水稻机直播补贴资金", "沪崇农发〔2022〕3号", "以上请示，盼复。"),
    ("hqz", "黑泉镇人民政府关于申请拨付2024年生态及地质灾害避险搬迁对象补助资金的请示", "政发〔2025〕6号",
     "高台县黑泉镇人民政府", "2025-01-22", "县自然资源局：",
     "申请拨付2024年度生态及地质灾害避险搬迁对象补助资金", "", ""),
    ("ljz", "上海市宝山区罗泾镇人民政府关于拨付罗泾镇市级土地整治项目（全域）搬迁补偿费用的请示", "泾府〔2025〕45号",
     "上海市宝山区罗泾镇人民政府", "2025-11-18", "上海市宝山区规划和自然资源局:",
     "申请拨付市级土地整治项目（全域）第一期搬迁补偿费用", "", "特此请示。"),
    ("xbz", "新坝镇人民政府关于申请拨付新坝镇2025年生态及地质灾害避险搬迁对象补助资金的请示", "政府报〔2025〕56号",
     "高台县新坝镇人民政府", "2025-07-26", "县人民政府：",
     "申请拨付2025年生态及地质灾害避险搬迁对象补助资金", "", "妥否，请批示。"),
    ("taz", "关于申请拨付同安镇西安村产业振兴示范村县级配套资金的请示", "同政〔2025〕172号",
     "永泰县同安镇人民政府", "2025-05-06", "永泰县人民政府：",
     "申请拨付西安村产业振兴示范村县级配套财政补助资金", "闽财农指〔2023〕55号", ""),
    ("cjz", "陈家镇人民政府关于申请裕安村设施菜田建设项目资金的请示", "沪崇陈府〔2025〕25号",
     "上海市崇明区陈家镇人民政府", "2025-03-11", "上海市崇明区农业农村委员会：",
     "申请拨付裕安村高标准设施菜田建设项目市、区级财政资金", "沪崇农发〔2024〕4号", "当否，特此请示。"),
    ("xlz", "关于申请拨付2025年兴林镇大荒沟村蓝莓防雹棚建设项目资金的请示", "通兴政发〔2025〕57号",
     "通化县兴林镇人民政府", "2025-10-20", "县财政局：",
     "申请拨付蓝莓防雹棚建设项目资金", "", "妥否，请批示。"),
    ("xlz2", "关于兴林镇申请拨付2025年农村人居环境整治专项资金的请示", "通兴政发〔2025〕63号",
     "通化县兴林镇人民政府", "2025-11-26", "县财政局：",
     "申请拨付2025年农村人居环境整治专项资金", "", "妥否，请批示。"),
]

URLS = {
    "dpz": "https://shcm.gov.cn/govxxgk/dpz/2025-07-30/1d7cdd52-ada5-414a-b9fd-cf5dc59c1d90.html",
    "hqz": "http://www.gaotai.gov.cn/zfxxgk/gzzfxxgk/hqz/zdgkwj_hqz/202502/t20250227_1363124.html",
    "ljz": "https://xxgk.shbsq.gov.cn/article.html?infoid=90f4f2cb-b4a0-4fc1-b758-d450e6232531",
    "xbz": "http://www.gaotai.gov.cn/zfxxgk/gzzfxxgk/xbz/zdgkwj_xbz/202507/t20250729_1433080.html",
    "taz": "https://www.yongtai.gov.cn/xjwz/zwgk/zfxxgk/dfbmptlj/xzrmzf/taz/fdzdgknr/gclsgjgyncgzzcdqk/202506/t20250620_5036382.htm",
    "cjz": "https://shcm.gov.cn/govxxgk/cjz/2025-03-13/1178869c-a66d-43e5-ab18-a1901ec09f2f.html",
    "xlz": "http://xxgk.tonghuaxian.gov.cn/xz6/xl/xbxxgkml_13797/202601/t20260108_761986.html",
    "xlz2": "http://xxgk.tonghuaxian.gov.cn/xz6/xl/xbxxgkml_13797/202601/t20260108_761994.html",
}


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def extract_span(key: str, to_line: str, date_cn: str) -> str:
    """从缓存文件里截取「主送 → 落款日期」的连续片段。"""
    raw = (CACHE / f"{key}.txt").read_text("utf-8")
    lines = raw.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.strip() == to_line)
    # 落款日期行：形如 2025年7月29日（pubtime 可能是 2025-07-29）
    m = re.search(r"(\d{4})[年-](\d{1,2})[月-](\d{1,2})", date_cn)
    y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
    cand = {f"{y}年{mo}月{d}日", f"{y}年{mo:02d}月{d:02d}日"}
    end = None
    for i in range(len(lines) - 1, start, -1):
        if lines[i].strip() in cand:
            end = i
            break
    if end is None:
        raise RuntimeError(f"{key}: 找不到落款日期行 {cand}")
    return "\n".join(ln.strip() for ln in lines[start:end + 1] if ln.strip())


def main() -> int:
    rows = [json.loads(ln) for ln in SET.read_text("utf-8").splitlines() if ln.strip()]
    have = {r["id"] for r in rows}
    existing_qs = sum(1 for r in rows if r["sub_scenario"] == "请示")
    print(f"既有 {len(rows)} 条，其中请示 {existing_qs} 条")

    new = []
    for n, (key, title, pcode, org, pubtime, to_line, cause, basis, tail) in enumerate(ITEMS, start=41):
        nid = f"s2-real-{n:04d}"
        if nid in have:
            print(f"  [skip] {nid} 已存在")
            continue
        gold = extract_span(key, to_line, pubtime)
        if len(gold) < 120:   # 请示天然偏短，该文种阈值放宽到 120
            print(f"  [skip] {key} 金标过短 {len(gold)}")
            continue
        basis_txt = f"，依据文号 {basis}" if basis else ""
        tail_txt = f"；结尾须使用「{tail}」" if tail else "；结尾须有明确的请示语"
        context = (
            "起草任务单\n"
            "- 文种：请示\n"
            f"- 发文机关：{org}\n"
            f"- 主送机关：{to_line.rstrip('：:')}\n"
            f"- 请示事项：{cause}\n"
            f"- 依据：按材料所载口径引用{basis_txt}；不得引用材料之外的文件\n"
            "- 正文结构：先写请示缘由与事实依据（含数量、金额、标准），再写具体请求事项\n"
            "- 落款：发文机关署名 + 成文日期\n"
            f"- 禁止事项：不得编造未给出的数字、单位、时限、文件名{tail_txt}"
        )
        doc = {
            "id": nid,
            "scenario": "doc_draft",
            "sub_scenario": "请示",
            "difficulty": "easy" if len(gold) < 400 else ("medium" if len(gold) < 800 else "hard"),
            "risk": "low",
            "input": {"documents": [], "context": context, "material_kind": "real_official"},
            "query": f"请按给定要素起草这份《{title}》，文种为请示。要求：主送机关、正文结构、落款齐全；"
                     "依据必须引用给定材料中的真实文件名与文号；不得编造未给出的数字和单位。",
            "expected": {
                "output_type": "text",
                "gold_answer": gold,
                "required_elements": ["主送机关", "请示缘由与事实依据（含数量/金额）", "具体请求事项", "请示语", "发文机关署名与成文日期"],
            },
            "real_level": "L1",
            "provenance": {
                "title": title, "pcode": pcode, "puborg": org, "pubtime": pubtime,
                "url": URLS[key], "fetched_at": "2026-11-28",
                "gold_from": "页面连续片段：主送机关→落款日期（不含标题行）",
            },
            "split": "dev" if n % 2 else "test",
            "origin": "local-gov-openinfo",
        }
        new.append(doc)
        print(f"  [add] {nid} {key} gold={len(gold)}字 {title[:26]}")

    if not new:
        print("无新增")
        return 0
    with SET.open("a", encoding="utf-8") as f:
        for d in new:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    total = len(rows) + len(new)
    qs = sum(1 for d in new if d["sub_scenario"] == "请示") + existing_qs
    print(f"\n追加 {len(new)} 条；总计 {total} 条，其中请示 {qs} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

