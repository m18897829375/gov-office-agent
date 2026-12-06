# -*- coding: utf-8 -*-
"""S4「公文审校」评测集采集器（真实差错通报，L0）。

硬约束（见 EVAL-RULES.md）：
  * 只收政府公开网站上「差错通报/错情通报/检查通报」里公开列举的真实错例；
  * 禁止人工注入错误、禁止模型生成错误句 —— 本脚本不含任何"改错"逻辑；
  * 每条 input / gold 都是通报页面正文的**连续逐字片段**，脚本逐条做子串命中校验，
    命中失败即丢弃并在报告里列出。

用法：
    python s4_collect.py            # 抓取（带缓存）+ 校验 + 生成 jsonl
    python s4_collect.py --verify   # 只用缓存复核一遍逐字命中率（不重新联网）

缓存：_cache/s4/*.bin（原始字节）、_cache/s4/_http_status.json、_cache/s4/verbatim_check.json
"""
import gzip
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s4"
CACHE.mkdir(parents=True, exist_ok=True)
STATUS_F = CACHE / "_http_status.json"
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
THROTTLE = 0.6  # 单站/单请求间隔 ≥0.5s

# --------------------------------------------------------------------------- #
# 来源页（每页一通报，逐条错例共用）
# --------------------------------------------------------------------------- #
SOURCES = {
    "chongyang": {
        "url": "http://chongyang.gov.cn/xxgk/dfbmptlj/bmxxgkpt/zwfwhdsjglj/fdzdgknr_35412/"
               "qtzdgknr_35435/zwdc_35439/202407/t20240710_3652230.shtml",
        "title": "关于2024年二季度政府网站及政务新媒体抽查情况的通报",
        "issuing_org": "崇阳县政务公开领导小组办公室",
        "published": "2024-07-10",
        "source_type": "政府网站与政务新媒体抽查情况通报",
        "origin": "chongyang-gov",
    },
    "anju2024q4": {
        "url": "https://www.scanju.gov.cn/phone/show/5defcecb20847c9c75a1d314c5131db3.html",
        "title": "遂宁市安居区人民政府办公室关于2024年第四季度全区政府网站和政府系统政务新媒体普查情况的通报",
        "issuing_org": "遂宁市安居区人民政府办公室",
        "published": "2025-01-10",
        "source_type": "政府网站与政务新媒体普查情况通报",
        "origin": "scanju-gov",
    },
    "anju2025q3": {
        "url": "https://www.scanju.gov.cn/phone/show/d3cb4ae683d6476db18534810a0e8284.html",
        "title": "遂宁市安居区人民政府办公室关于2025年第三季度全区政府网站和政府系统政务新媒体普查情况的通报",
        "issuing_org": "遂宁市安居区人民政府办公室",
        "published": "2025-10-29",
        "source_type": "政府网站与政务新媒体普查情况通报",
        "origin": "scanju-gov",
    },
    "cangxi": {
        "url": "https://www.cncx.gov.cn/gongkai/show/20251125111123584.html",
        "title": "苍溪县人民政府办公室关于2025年第三季度全县政务公开和政务新媒体监测情况的通报",
        "issuing_org": "苍溪县人民政府办公室",
        "published": "2025-11-25",
        "source_type": "政务公开和政务新媒体监测情况通报",
        "origin": "cncx-gov",
    },
    "yanan": {
        "url": "https://yanan.gov.cn/gk/zc/qtwj/szfbh/1584446270867619841.html",
        "title": "延安市人民政府办公室关于2022年第三季度全市政府网站与政务新媒体检查结果的通报",
        "issuing_org": "延安市人民政府办公室",
        "published": "2022-10-20",
        "source_type": "政府网站与政务新媒体检查结果通报",
        "origin": "yanan-gov",
    },
    "shuangliao": {
        "url": "http://xxgk.shuangliao.gov.cn/zsts/fgw_12508/zfxxgkml/202010/t20201016_532590.html",
        "title": "关于政府信息公开专栏的整改报告（兴政发〔2020〕65号）",
        "issuing_org": "双辽市兴隆镇人民政府",
        "published": "2020-08-13",
        "source_type": "整改报告（逐条引述市政务公开专栏检测分析报告的问题清单，含正误对照）",
        "origin": "shuangliao-gov",
    },
    "shiquan": {
        "url": "https://www.shiquan.gov.cn/Content-2877177.html",
        "title": "石泉县人民政府网站及政务新媒体建设2025年第四季度（第二批）自查通报",
        "issuing_org": "石泉县人民政府（县政府政务信息中心）",
        "published": "2025-11-08",
        "source_type": "政府网站及政务新媒体自查通报",
        "origin": "shiquan-gov",
    },
    "renshou": {
        "url": "https://www.rs.gov.cn/info/4422/170397.htm",
        "title": "仁寿县人民政府办公室关于2025年第四季度县政府门户网站与政务新媒体检查情况的通报",
        "issuing_org": "仁寿县人民政府办公室",
        "published": "2025-11-27",
        "source_type": "政府网站与政务新媒体检查情况通报",
        "origin": "rs-gov",
    },
    "songxi": {
        "url": "https://manager.np.gov.cn/cms/html/sxxrmzf/2018-12-12/354030373.html",
        "title": "松溪县人民政府办公室关于2017年投资工程包实施方案公文错情的通报",
        "issuing_org": "松溪县人民政府办公室",
        "published": "2018-12-12",
        "source_type": "公文错情通报（逐条列明错处并给出「应改为」）",
        "origin": "songxi-np-gov",
    },
    "shaowu": {
        "url": "https://www.shaowu.gov.cn/cms/infopublic/publicInfo.shtml"
               "?id=430514094182430000&siteId=280407559286400000",
        "title": "邵武市人民政府办公室关于2014年上半年各单位报送公文错情的通报",
        "issuing_org": "邵武市人民政府办公室",
        "published": "2014-06-27",
        "source_type": "公文错情通报（分文种/格式/行文规则三类，逐份点名并给出正确文种）",
        "origin": "shaowu-gov",
    },
}

# --------------------------------------------------------------------------- #
# 样本表：input / gold 全部是页面正文的连续逐字片段
#   input_mode:
#     pair      = 通报只给「错→对」对照，input 即该对照句（两侧都是真实材料）
#     quote     = 通报单独引了「文本错误处」，input 取被引原文，答案另在「应改为」
# --------------------------------------------------------------------------- #
SAMPLES = [
    # ---- 崇阳县 ----
    dict(src="chongyang", mode="pair", sub="错别字（同音字）", diff="easy", risk="low",
         input_text="同时未及时排查过往信息内容中的错敏词、错别字，例如咸宁市生态环境局崇阳县分局、"
                    "县市场监督管理局、县公安局、县人力资源和社会保障局、县水利局在政府网上发布的文章，"
                    "将“截至目前”错误表述为“截止目前”；",
         gold_answer="将“截至目前”错误表述为“截止目前”；",
         gold_correct="截至目前", gold_wrong="截止目前",
         type_src="错别字", note="「截至」表时间终点，「截止」表停止，属同音近义误用。"),
    dict(src="chongyang", mode="pair", sub="政治性表述错误", diff="medium", risk="medium",
         input_text="县自然资源和规划局、县卫健局将“庆祝中国共产党建党”写成“纪念中国共产党建党”；",
         gold_answer="将“庆祝中国共产党建党”写成“纪念中国共产党建党”；",
         gold_correct="庆祝中国共产党建党", gold_wrong="纪念中国共产党建党",
         type_src="错别字", note="建党是「庆祝」而非「纪念」，属政治性表述错误。"),
    dict(src="chongyang", mode="pair", sub="错别字（同音字）", diff="easy", risk="low",
         input_text="县自然资源和规划局将“安排部署”写成“安排布署”；",
         gold_answer="将“安排部署”写成“安排布署”；",
         gold_correct="安排部署", gold_wrong="安排布署",
         type_src="错别字", note="「部署」误作「布署」。"),
    dict(src="chongyang", mode="pair", sub="多字/重复", diff="easy", risk="low",
         input_text="县财政局、县医疗保障局、县人社局、县水利局将“财政拨款”写成“财财政拨款”。",
         gold_answer="将“财政拨款”写成“财财政拨款”。",
         gold_correct="财政拨款", gold_wrong="财财政拨款",
         type_src="错别字", note="多打一个「财」字，属重复多余。"),

    # ---- 遂宁市安居区 2024Q4 ----
    dict(src="anju2024q4", mode="pair", sub="错别字（同音字）", diff="medium", risk="low",
         input_text="如保石镇、白马镇将“环保督察”写成“环保督查”",
         gold_answer="如保石镇、白马镇将“环保督察”写成“环保督查”",
         gold_correct="环保督察", gold_wrong="环保督查",
         type_src="错别字", note="生态环境保护督察是固定提法，不写作「督查」。"),
    dict(src="anju2024q4", mode="pair", sub="语义重复", diff="medium", risk="low",
         input_text="区市场监管局将“原因是”写成“原因是由于”",
         gold_answer="区市场监管局将“原因是”写成“原因是由于”",
         gold_correct="原因是", gold_wrong="原因是由于",
         type_src="表述不规范", note="「原因是」已含因果，再加「由于」重复。"),

    # ---- 遂宁市安居区 2025Q3 ----
    dict(src="anju2025q3", mode="pair", sub="错别字（形近字）", diff="easy", risk="low",
         input_text="如，区自然资源和规划局将“不动产权第”误写为“不动产全”；",
         gold_answer="如，区自然资源和规划局将“不动产权第”误写为“不动产全”；",
         gold_correct="不动产权第", gold_wrong="不动产全",
         type_src="错别字", note="「权」误作「全」。"),
    dict(src="anju2025q3", mode="pair", sub="错别字（形近字）", diff="easy", risk="low",
         input_text="区教育局将“社会”误写为“杜会”；",
         gold_answer="区教育局将“社会”误写为“杜会”；",
         gold_correct="社会", gold_wrong="杜会",
         type_src="错别字", note="「社」误作「杜」。"),
    dict(src="anju2025q3", mode="pair", sub="漏字", diff="easy", risk="low",
         input_text="区交通运输局将“主城区”误写为“主区”；",
         gold_answer="区交通运输局将“主城区”误写为“主区”；",
         gold_correct="主城区", gold_wrong="主区",
         type_src="错别字", note="漏「城」字（通报归入错别字、多字、漏字类）。"),

    # ---- 苍溪县 ----
    dict(src="cangxi", mode="pair", sub="错别字（同音字）", diff="easy", risk="low",
         input_text="如县文化广电体育和旅游局将“有效期截至2024年12月22日”误写为“有效期截止2024年12月22日”",
         gold_answer="如县文化广电体育和旅游局将“有效期截至2024年12月22日”误写为“有效期截止2024年12月22日”",
         gold_correct="有效期截至2024年12月22日", gold_wrong="有效期截止2024年12月22日",
         type_src="错别字", note="「截至」误作「截止」。"),
    dict(src="cangxi", mode="pair", sub="错别字（形近字）", diff="medium", risk="low",
         input_text="将“苍溪县人力资源和社会保障局”误写为“苍溪县人力资源和社会报账局”；",
         gold_answer="将“苍溪县人力资源和社会保障局”误写为“苍溪县人力资源和社会报账局”；",
         gold_correct="苍溪县人力资源和社会保障局", gold_wrong="苍溪县人力资源和社会报账局",
         type_src="错别字", note="机关全称漏「保障」且「保障局」误作「报账局」。"),
    dict(src="cangxi", mode="pair", sub="错别字（同音字）", diff="easy", risk="low",
         input_text="运山镇将“志愿者”误写为“自愿者”；",
         gold_answer="运山镇将“志愿者”误写为“自愿者”；",
         gold_correct="志愿者", gold_wrong="自愿者",
         type_src="错别字", note="「志愿」误作「自愿」。"),

    # ---- 延安市 ----
    dict(src="yanan", mode="pair", sub="错别字（形近字）", diff="easy", risk="low",
         input_text="如：“吴起县发布”微信订阅号将“贯彻”误写为“贯切”",
         gold_answer="如：“吴起县发布”微信订阅号将“贯彻”误写为“贯切”",
         gold_correct="贯彻", gold_wrong="贯切",
         type_src="错别字", note="「彻」误作「切」。"),
    dict(src="yanan", mode="pair", sub="漏字", diff="medium", risk="medium",
         input_text="“脱贫攻坚”误写为“脱贫攻”；",
         gold_answer="“脱贫攻坚”误写为“脱贫攻”；",
         gold_correct="脱贫攻坚", gold_wrong="脱贫攻",
         type_src="错别字", note="漏「坚」字，属政治性固定表述残缺。"),

    # ---- 双辽市兴隆镇（引述市级检测分析报告问题清单）----
    dict(src="shuangliao", mode="pair", sub="错别字（同音字）", diff="easy", risk="low",
         input_text="（一）公开信息《关于成立兴隆镇农村公路养护管理站的通知》（索引号：/2019-03514）中"
                    "存在一处错别字：“根据《双辽市人民政府办公室关于转发双辽市农村公路养护管理制度的通知》"
                    "中将政府误写为镇府。",
         gold_answer="中存在一处错别字：“根据《双辽市人民政府办公室关于转发双辽市农村公路养护管理制度的通知》"
                     "中将政府误写为镇府。",
         gold_correct="政府", gold_wrong="镇府",
         type_src="错别字", note="引述市政府办公室文件时把「政府」误作「镇府」。"),

    # ---- 石泉县 ----
    dict(src="shiquan", mode="pair", sub="政治性表述错误", diff="medium", risk="medium",
         input_text="如：饶峰镇将“中华优秀传统文化”错误表述为“中华传统文化”；",
         gold_answer="如：饶峰镇将“中华优秀传统文化”错误表述为“中华传统文化”；",
         gold_correct="中华优秀传统文化", gold_wrong="中华传统文化",
         type_src="错误表述", note="漏「优秀」二字，改变了规范提法。"),
    # 注：同一页「民政局将‘共产党党员’错误表述为‘共产党员’」一条不复用 —— 通报给出的正误
    # 与规范提法（共产党员）疑似颠倒，正误不明，按「不可用」排除（见 S4-REPORT.md 排除记录）。

    # ---- 仁寿县 ----
    dict(src="renshou", mode="pair", sub="数据表述错误", diff="hard", risk="high",
         input_text="县红十字会将“捐款金额为5万元”误写为“捐款金额为50000万元”。",
         gold_answer="县红十字会将“捐款金额为5万元”误写为“捐款金额为50000万元”。",
         gold_correct="捐款金额为5万元", gold_wrong="捐款金额为50000万元",
         type_src="严重数据表述错误", note="5万元误作50000万元，放大一万倍。"),

    # ---- 松溪县（公文错情通报，逐条给「应改为」）----
    dict(src="songxi", mode="quote", sub="标点符号误用", diff="hard", risk="low",
         input_text="文件第7页：“按照‘总体规划，分批建包逐年实施’的要求”",
         gold_answer="应改为“按照‘总体规划、分批建包、逐年实施’的要求”",
         gold_correct="按照‘总体规划、分批建包、逐年实施’的要求",
         gold_wrong="按照‘总体规划，分批建包逐年实施’的要求",
         type_src="标点使用不规范", note="并列成分应用顿号，且「分批建包」后漏顿号。"),
    dict(src="songxi", mode="quote", sub="标点符号误用", diff="medium", risk="low",
         input_text="文件第8页：“闽政[2014]44号、闽政[2015]26号”",
         gold_answer="应为“闽政〔2014〕44号、闽政〔2015〕26号”",
         gold_correct="闽政〔2014〕44号、闽政〔2015〕26号",
         gold_wrong="闽政[2014]44号、闽政[2015]26号",
         type_src="标点使用错误", note="公文年份序号须用六角括号〔〕，不能用半角方括号[]。"),

    # ---- 邵武市（公文错情通报，分「文种/格式/行文规则」三类）----
    dict(src="shaowu", mode="quote", sub="文种误用", diff="hard", risk="medium",
         input_text="《邵武市残联关于“福乐家园”项目建设亟需协调解决问题的报告》（邵残联〔2014〕17号）",
         gold_answer="应当改用“请示”文种",
         gold_correct="请示", gold_wrong="报告",
         type_src="公文种类使用错误（报告夹带请示事项）",
         note="向上级请求审批事项应当用「请示」，不能用「报告」；通报原文：报告夹带请示事项。"),
    dict(src="shaowu", mode="quote", sub="文种误用", diff="hard", risk="medium",
         input_text="《邵武大竹镇人民政府关于吴坑村维修道路请求资金扶助的报告》（大政〔2014〕29号）",
         gold_answer="应使用“请示”文种",
         gold_correct="请示", gold_wrong="报告",
         type_src="公文种类使用错误（“请示”“报告”文种混用）",
         note="向市政府申请工作经费属请求批准事项，应当用「请示」。"),
]

QUERY = ("请审校下面这段材料：找出其中的差错，说明错在哪里，并给出正确写法与差错类型"
         "（错别字／标点／表述／数据等）。若同一句含多处差错，逐一列出。")


# --------------------------------------------------------------------------- #
def load_status() -> dict:
    if STATUS_F.exists():
        return json.loads(STATUS_F.read_text("utf-8"))
    return {}


def fetch(url: str, force: bool = False):
    """返回 (原始字节, HTTP 状态码)。状态码首次抓取时写入 sidecar，命中缓存时为 None。"""
    key = re.sub(r"\W+", "_", url)[-90:]
    p = CACHE / (key + ".bin")
    st = load_status()
    if p.exists() and not force:
        return p.read_bytes(), st.get(url)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=45) as r:
        raw = r.read()
        code = r.status
        enc = (r.headers.get("Content-Encoding") or "").lower()
    if enc == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    p.write_bytes(raw)
    st[url] = code
    STATUS_F.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    time.sleep(THROTTLE)
    return raw, code


def decode(raw: bytes) -> str:
    for enc in ("utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def to_text(raw: bytes) -> str:
    t = decode(raw)
    t = re.sub(r"(?is)<(script|style|noscript).*?</\1>", "", t)
    t = re.sub(r"(?is)<!--.*?-->", "", t)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|td|section|article)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ").replace("\u3000", "　")
    return "\n".join(ln.strip() for ln in t.splitlines() if ln.strip())


def main() -> int:
    verify_only = "--verify" in sys.argv
    print(f"[1/3] 抓取 {len(SOURCES)} 个通报页（缓存 {CACHE}）...")
    texts, oks = {}, {}
    for name, s in SOURCES.items():
        try:
            if verify_only:
                key = re.sub(r"\W+", "_", s["url"])[-90:]
                raw = (CACHE / (key + ".bin")).read_bytes()
                code = load_status().get(s["url"])
            else:
                raw, code = fetch(s["url"])
            texts[name] = to_text(raw)
            oks[name] = (code, len(texts[name]))
            print(f"   {name:12s} HTTP {code} 正文 {len(texts[name])} 字")
        except Exception as exc:  # noqa: BLE001
            texts[name] = ""
            oks[name] = ("ERR", repr(exc))
            print(f"   {name:12s} 抓取失败 {exc!r}")

    print("[2/3] 逐字校验（input / gold_answer / gold_correct / gold_wrong 必须命中页面正文）...")
    rows, dropped, checks = [], [], []
    for i, s in enumerate(SAMPLES, 1):
        src = SOURCES[s["src"]]
        t = texts.get(s["src"], "")
        if not t:
            dropped.append((i, s, "来源页不可用"))
            continue
        miss = [k for k in ("input_text", "gold_answer", "gold_correct", "gold_wrong")
                if not s[k] or s[k] not in t]
        # 通报标题也应在页内（松溪页标题含文件名，允许只校验前 20 字）
        title_ok = src["title"][:20] in t or src["title"] in t
        checks.append({
            "n": i, "src": s["src"], "mode": s["mode"],
            "url": src["url"], "http": oks[s["src"]][0],
            "input_hit": s["input_text"] in t,
            "gold_answer_hit": s["gold_answer"] in t,
            "gold_correct_hit": s["gold_correct"] in t,
            "gold_wrong_hit": s["gold_wrong"] in t,
            "title_hit": title_ok,
            "miss": miss,
        })
        if miss:
            dropped.append((i, s, "未命中: " + ",".join(miss)))
            print(f"   [DROP] #{i} {s['gold_wrong']} -> {','.join(miss)}")
            continue
        n = len(rows) + 1
        rows.append({
            "id": f"s4-real-{n:04d}",
            "scenario": "proofread",
            "sub_scenario": s["sub"],
            "difficulty": s["diff"],
            "risk": s["risk"],
            "input": {
                "documents": [{
                    "doc_id": f"doc-{n:03d}",
                    "title": src["title"],
                    "text": s["input_text"],
                    "source": "real_public",
                    "input_mode": s["mode"],
                }],
                "context": "某单位报送的公文/政务公开稿件被上级在差错通报中点名，需按通报口径复核文字。",
                "notice": src["title"],
            },
            "query": QUERY,
            "expected": {
                "output_type": "text_with_fix",
                "gold_answer": s["gold_answer"],
                "gold_correct": s["gold_correct"],
                "gold_wrong": s["gold_wrong"],
                "error_type": s["sub"],
                "error_type_official": s["type_src"],
                "required_elements": ["指出差错所在（错误写法）", "给出正确写法", "给出差错类型"],
            },
            "real_level": "L0",
            "real_level_basis": "input 与 gold 均为通报正文连续逐字片段，正确写法由发布机关直接给出（非人工注入、非模型生成）",
            "provenance": {
                "title": src["title"],
                "issuing_org": src["issuing_org"],
                "published": src["published"],
                "source_type": src["source_type"],
                "url": src["url"],
                "url_status": oks[s["src"]][0],
                "fetched_at": "2026-11-29",
                "note": s["note"],
            },
            "split": "test" if n % 3 == 0 else "dev",
            "origin": src["origin"],
        })

    out = DIR / "s4-eval-set-v1.jsonl"
    out.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")

    hit = sum(1 for c in checks if not c["miss"])
    rate = hit / len(checks) * 100 if checks else 0.0
    (CACHE / "verbatim_check.json").write_text(
        json.dumps({"total": len(checks), "hit": hit, "rate": round(rate, 2), "checks": checks},
                   ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"[3/3] 写入 {out}：{len(rows)} 条；丢弃 {len(dropped)} 条")
    print(f"   逐字命中：{hit}/{len(checks)} = {rate:.1f}%")
    from collections import Counter
    print("   来源分布:", dict(Counter(x["origin"] for x in rows)))
    print("   错类分布:", dict(Counter(x["expected"]["error_type"] for x in rows).most_common()))
    print("   input 形态:", dict(Counter(x["input"]["documents"][0]["input_mode"] for x in rows)))
    for d in dropped:
        print("   DROP:", d[0], d[2])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
