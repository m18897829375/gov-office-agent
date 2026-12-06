# -*- coding: utf-8 -*-
"""S1 扩样构建：把新增站点的真实问答对组装为 JSONL 并做逐字校验。

只做「挑选 + 标注 + 校验」，不生成、不改写任何问句或答案：
  - query       = 官网问句原文（仅去掉「问：」「N.」「【栏目】」等编号/栏目前缀）
  - gold_answer = 官网答复原文（仅把折行处拼成连续文本，见 smart join；不改一字）
  - sub_scenario / difficulty / risk / context / required_citations / forbidden_claims
    是评测标注，依据答复原文反推。

用法：
  python s1_topup_build.py            # 校验 + 追加进 s1-eval-set-v1.jsonl
  python s1_topup_build.py --dry      # 只校验、不写文件
"""
import argparse
import html
import json
import re
import sys
from collections import Counter

from s1_util import DIR, fetch

sys.stdout.reconfigure(encoding="utf-8")

CAND = json.loads((DIR / "_s1_topup_candidates.json").read_text(encoding="utf-8"))
OUT_JSONL = DIR / "s1-eval-set-v1.jsonl"
OUT_VERIFY = DIR / "_s1_topup_verify.json"
FETCHED_AT = "2026-11-29"

# ---------------------------------------------------------------------------
# 选题 + 标注
#   origin / url_tail / qkey 用来在候选里唯一定位一条问答
# ---------------------------------------------------------------------------
SEL = [
    # ---------------- 开鲁县人民政府 · 政策问答库（内蒙古通辽） ----------------
    dict(origin="kailu-zcwdk", url_tail="t20260205_1032675", qkey="试用期、年休假期间能少发工资吗",
         sub="政策条款查询", diff="medium", risk="high", split="dev",
         ctx="企业新招员工在试用期、以及职工休年休假期间的工资发放标准咨询",
         cites=["中华人民共和国劳动合同法实施条例#第十五条"],
         forb=["把试用期工资下限写成『不得低于劳动合同约定工资的50%』（原文为80%）",
               "遗漏『并不得低于用人单位所在地的最低工资标准』这一兜底要求",
               "答成试用期工资由单位与劳动者自由约定（原文有80%与最低工资双重下限）"]),
    dict(origin="kailu-zcwdk", url_tail="t20260825_1067889", qkey="铁路对未满14周岁的儿童",
         sub="标准与时限", diff="easy", risk="medium", split="dev",
         ctx="带孙辈乘火车的家长询问儿童优惠票的年龄界限和免票条件",
         cites=["开鲁县人民政府·政策问答库《铁路对未满14周岁的儿童，购票乘车是如何规定的？》"],
         forb=["把购买儿童优惠票的年龄上限写成12周岁（原文为年满6周岁且未满14周岁）",
               "答成一名成年人可免费携带两名未满6周岁儿童（原文为一名）",
               "答成免费乘车儿童单独占用席位无需购票（原文应购买儿童优惠票）"]),
    dict(origin="kailu-zcwdk", url_tail="t20260507_1046458", qkey="生育保险可以报销哪些费用",
         sub="政策条款查询", diff="medium", risk="medium", split="test",
         ctx="参保女职工询问生育保险能报销哪些医疗费用、按什么方式保障",
         cites=["开鲁县人民政府·政策问答库《生育保险可以报销哪些费用？具体怎么保障?》"],
         forb=["把生育医疗费用范围说成只含住院分娩（原文含产前检查、住院分娩和计划生育的医疗费用）",
               "答成全国统一按项目按比例报销（原文为定额保障与按项目按比例报销两种，各地自定）",
               "编造具体报销金额或报销比例（原文未给数值）"]),
    dict(origin="kailu-zcwdk", url_tail="t20261126_1084447", qkey="我把房子挂在网上做民宿",
         sub="政策条款查询", diff="hard", risk="high", split="test",
         ctx="把自有住房挂在平台做民宿的房东询问为何要缴个税、税款怎么算",
         cites=["开鲁县人民政府·政策问答库《我把房子挂在网上做民宿，为什么每个月需要缴纳个人所得税？这税是怎么算的？》"],
         forb=["把民宿收入按『经营所得』计税（原文认定为『财产租赁所得』）",
               "把财产租赁所得适用税率写成3%或10%（原文为比例税率20%）",
               "把费用扣除写成『一律减除20%』（原文每次收入不超过四千元减除八百元，四千元以上减除20%）"]),
    dict(origin="kailu-zcwdk", url_tail="t20240613_842988", qkey="个人首次购买住房，面积为120平米以上",
         sub="标准与时限", diff="medium", risk="high", split="test",
         ctx="首次购房、面积超过120平方米的购房人询问契税税率",
         cites=["财政部 国家税务总局 住房城乡建设部关于调整房地产交易环节契税 营业税优惠政策的通知（财税〔2016〕23号）#第一条",
                "财政部 税务总局 住房城乡建设部关于保障性住房有关税费政策的公告（2023年第70号）"],
         forb=["答成面积90平方米以上仍按1%征收（原文90平方米以上减按1.5%）",
               "把家庭唯一住房的成员范围说成仅购房人本人（原文含配偶及未成年子女）",
               "把文号写错（原文财税〔2016〕23号）"]),

    # ---------------- 无锡市人民政府 · 一问一答（江苏） ----------------
    dict(origin="wuxi-ywyd", url_tail="4758958", qkey="本次购房资助政策的适用范围和时间",
         sub="标准与时限", diff="medium", risk="high", split="dev",
         ctx="想在无锡市区买新建商品住房的家庭询问购房资助覆盖范围与执行期限",
         cites=["《关于支持市区基本居住需求家庭改善住房条件的通知》（无锡市）"],
         forb=["答成政策覆盖江阴、宜兴（原文明确无锡市区不含江阴、宜兴）",
               "把执行期限说成自2026年4月13日起长期有效（原文至2026年12月31日）",
               "把购房时间认定口径写成『以合同签订时间为准』（原文以完成商品住房网签备案时间为准）"]),
    dict(origin="wuxi-ywyd", url_tail="4758958", qkey="申请购房资助的家庭要满足哪些条件",
         sub="办事条件", diff="medium", risk="high", split="dev",
         ctx="名下已有一套小面积住房的本地家庭、以及非本市市区户籍购房人询问是否符合资助条件",
         cites=["《关于支持市区基本居住需求家庭改善住房条件的通知》（无锡市）"],
         forb=["把『仅拥有一套住宅』的面积上限写错（原文为75（含）平方米以下）",
               "答成非本市市区户籍一律不能申请（原文可凭居住证满三个月或社保满三个月申请）",
               "遗漏社保须『在申请时处于在缴状态』这一要求"]),
    dict(origin="wuxi-ywyd", url_tail="4758958", qkey="什么是“购房资助资格凭证”",
         sub="标准与时限", diff="medium", risk="high", split="test",
         ctx="已通过审核、拿到购房资助资格凭证的购房人询问凭证能用多久、何时作废",
         cites=["《关于支持市区基本居住需求家庭改善住房条件的通知》（无锡市）"],
         forb=["把有效期写成3个月或12个月（原文为6个月、自获取日起算）",
               "答成逾期未完成网签备案凭证仍然有效（原文逾期未完成《商品房买卖合同》备案的，凭证作废）",
               "把跨年口径写反（原文起始日到2026年12月31日不满6个月的，以该日为截止日）"]),
    dict(origin="wuxi-ywyd", url_tail="4758956", qkey="人才购房补贴申请要满足哪些条件",
         sub="办事条件", diff="hard", risk="high", split="test",
         ctx="在无锡市区就业的高学历人才询问人才房票（购房补贴）的申请门槛",
         cites=["《关于支持各类人才在锡发展给予购房补贴的通知》（无锡市）"],
         forb=["把学历要求写成本科及以上（原文为全日制普通高校大专及以上学历，或高级工及以上职业技能等级）",
               "把年龄要求写成35周岁及以下（原文为申请时年龄40周岁及以下）",
               "答成机关、事业单位在编人员也可申请（原文明确不包括机关、其他事业单位工作人员<含编外>）"]),

    # ---------------- 鹤峰县人民政府 · 政策问答库（湖北恩施州） ----------------
    dict(origin="hefeng-zcwdk", url_tail="t20230129_1399529", qkey="企业职工到底多少岁可以退休",
         sub="标准与时限", diff="hard", risk="high", split="dev",
         ctx="企业职工特别是女职工询问现行退休年龄与缴费年限要求",
         cites=["鹤峰县人民政府·政策问答库《企业职工到底多少岁可以退休？》"],
         forb=["把女性退休年龄一律写成55周岁（原文女工人年满50周岁、按单位缴费满10年等情形可退休）",
               "遗漏『累计缴费15年』这一前提",
               "编造特殊工种、病退的提前幅度（原文分别提前五年、最长提前十年，且须州人社局审批）"]),
    dict(origin="hefeng-zcwdk", url_tail="t20261109_1850108", qkey="特困人员救助供养国家层面的现行政策依据",
         sub="政策条款查询", diff="medium", risk="high", split="dev",
         ctx="乡镇民政经办人员询问特困人员救助供养可援引的国家层面政策依据",
         cites=["民政部关于印发特困人员认定办法的通知（民发〔2021〕43号）",
                "国务院关于进一步健全特困人员救助供养制度的意见（国发〔2016〕14号）"],
         forb=["把文号写错（如把民发〔2021〕43号写成民发〔2021〕34号）",
               "答成仅有《社会救助暂行办法》一部依据（原文列举社会救助法及多份国家、省、州文件）",
               "编造未列出的文件名称或文号"]),
    dict(origin="hefeng-zcwdk", url_tail="t20261109_1850099", qkey="请问如何在线预约婚姻登记",
         sub="材料清单", diff="medium", risk="high", split="dev",
         ctx="准备在湖北办理结婚登记、想先在网上预约的当事人询问预约规则与需上传的材料",
         cites=["鹤峰县人民政府·政策问答库《请问如何在线预约婚姻登记?》"],
         forb=["答成可以当天预约当天办理（原文须提前两个工作日申请）",
               "把可预约日期范围写成任意日期（原文最长可预约一个月（自然月）内的工作日）",
               "遗漏再婚者需提供离婚证或法院文书、丧偶者需提供配偶死亡证明等分情形材料"]),
    dict(origin="hefeng-zcwdk", url_tail="t20261109_1850083", qkey="福彩圆梦·孤儿助学工程”发放程序",
         sub="办事条件", diff="medium", risk="medium", split="test",
         ctx="年满18周岁仍在读的孤儿及其监护人询问福彩圆梦助学工程的申请与发放流程",
         cites=["鹤峰县人民政府·政策问答库《“福彩圆梦·孤儿助学工程”发放程序是怎样？》"],
         forb=["答成向县级民政部门直接提出申请（原文向孤儿身份认定地或户籍所在地乡镇（街道）负责民政工作的部门申请）",
               "把发放方式写成一次性发放（原文按季度发放到受助人本人银行账户）",
               "省略『通过全国儿童福利信息系统核对孤儿身份』这一审核环节"]),
    dict(origin="hefeng-zcwdk", url_tail="t20230130_1400124", qkey="职工医保个人账户可以给家人使用吗",
         sub="政策条款查询", diff="hard", risk="high", split="test",
         ctx="职工医保参保人询问个人账户能否给配偶父母子女用、怎么绑定与结算",
         cites=["鹤峰县人民政府·政策问答库《职工医保个人账户可以给家人使用吗？》"],
         forb=["答成个人账户可以给任何人使用（原文限配偶、父母、子女，且一个授权人最多绑定6名使用人）",
               "把政策起算时间写错（原文自2023年1月1日起实施职工医保门诊共济）",
               "答成结算时优先使用授权人账户余额（原文优先使用本人个人账户余额）"]),
    dict(origin="hefeng-zcwdk", url_tail="t20230203_1402618", qkey="延缓入学或者休学",
         sub="材料清单", diff="medium", risk="medium", split="dev",
         ctx="孩子因病需要延缓入学或休学的家长询问要交哪些材料、走什么流程",
         cites=["鹤峰县人民政府·政策问答库《我的孩子因身体原因需要延缓入学或者休学，请问我要准备哪些材料？有什么样的流程？》"],
         forb=["答成只需家长写一份申请即可（原文须提供县级及以上医疗机构诊断证明等材料）",
               "把延缓入学与休学的受理单位混为一谈（原文延缓入学向县教育局基础教育股申报，休学向就读学校申请）",
               "编造收费项目（原文只给办理时间，未涉及收费）"]),

    # ---------------- 咸丰县人民政府 · 政策问答库（湖北恩施州） ----------------
    dict(origin="xianfeng-zcwdk", url_tail="t20240805_1603138", qkey="办理企业职工养老保险退休需要满足什么条件",
         sub="办事条件", diff="hard", risk="high", split="dev",
         ctx="企业参保职工询问办理养老保险退休要满足哪些条件、特殊工种和病残能否提前",
         cites=["咸丰县人民政府·政策问答库《办理企业职工养老保险退休需要满足什么条件？》"],
         forb=["答成只要达到退休年龄即可办理（原文要求缴费年限满15年与退休年龄两个条件同时具备）",
               "把女工人退休年龄写成55周岁（原文女工人年满50周岁）",
               "把特殊工种提前退休的年限条件写错（原文高空/特别繁重满10年、井下高温满9年、有毒有害满8年）"]),
    dict(origin="xianfeng-zcwdk", url_tail="t20220108_1513261", qkey="申办民办职业培训机构需要哪些条件",
         sub="办事条件", diff="hard", risk="medium", split="test",
         ctx="想申办民办职业培训学校的举办者询问场地、师资、资金等准入条件",
         cites=["咸丰县人民政府·政策问答库《申办民办职业培训机构需要哪些条件？》"],
         forb=["把理论课教学场所面积写错（原文300平米以上）",
               "把资金门槛写错（原文固定资产20万元以上、注册资金10万元以上）",
               "答成租赁场地没有年限要求（原文租赁期不少于三年）"]),
    dict(origin="xianfeng-zcwdk", url_tail="t20240514_1577472", qkey="公民的民族成份如何确认登记",
         sub="政策条款查询", diff="medium", risk="high", split="test",
         ctx="为新生儿登记民族成份、或想变更民族成份的居民询问依据与条件",
         cites=["咸丰县人民政府·政策问答库《公民的民族成份如何确认登记?》"],
         forb=["答成民族成份可以依据祖父母或其他亲属的民族成份确认（原文只能依据父亲或母亲）",
               "答成登记后可以随时申请变更（原文规定一般不得变更）",
               "答成由申请人自行申报、无需公安部门确认（原文由公安部门在办理新增人口户口登记时确认）"]),

    dict(origin="hefeng-zcwdk", url_tail="t20230203_1402611", qkey="教师资格证认定需要什么条件",
         sub="材料清单", diff="hard", risk="high", split="test",
         ctx="准备在鹤峰县申请教师资格认定的师范类毕业生询问认定权限、条件和要交的材料",
         cites=["鹤峰县人民政府·政策问答库《请问教师资格证认定需要什么条件？流程是怎样的？需要提交哪些资料？》"],
         forb=["把认定权限搞错（原文初中、小学及幼儿园教师资格由县一级教育主管部门负责，高中和中职由地市州一级负责）",
               "把普通话要求一律写成二级乙等（原文语文、小学全科、幼儿园须二级甲等及以上）",
               "答成每年只组织一次认定（原文一年两次，上半年3月至7月、下半年9月至12月）",
               "遗漏《湖北省教师资格申请人员体检表》《中小学和幼儿园教师资格考试合格证明》等现场确认材料"]),

    # ---------------- 青岛市自然资源和规划局 · 不动产登记一问一答（山东） ----------------
    dict(origin="qingdao-zrzygh", url_tail="t20260602_10623908", qkey="投资未满25%",
         sub="政策条款查询", diff="hard", risk="high", split="dev",
         ctx="企业以未达投资额25%的国有建设用地使用权申请抵押融资时询问能否办理",
         cites=["《关于进一步做好涉企不动产登记服务有关工作的通知》政策问答（青岛市自然资源和规划局）"],
         forb=["答成投资未满25%一律不能办理抵押登记（原文可先办转移预告登记并申请抵押预告登记）",
               "答成分期开发项目只能用已建成部分抵押（原文可用未建设部分的土地使用权办理抵押登记）",
               "编造新的投资比例门槛（原文只提25%）"]),
]

QPREFIX = re.compile(r"^(【[^】]{1,12}】)+|^(问|问题\s*\d+|Q)\s*[：:]\s*|^[•·]\s*|^\d{1,2}\s*[.．、]\s*")


def norm_q(q: str) -> str:
    """去掉栏目/编号前缀（【文字】、问：、1. 等），问句正文一字不改。"""
    out = q.strip()
    for _ in range(3):
        new = QPREFIX.sub("", out).strip()
        if new == out:
            break
        out = new
    return out


def page_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    return re.sub(r"\s+", "", html.unescape(t))


def find(sel: dict) -> dict | None:
    hits = [c for c in CAND if c["origin"] == sel["origin"]
            and sel["url_tail"] in c["url"] and sel["qkey"] in c["question"]]
    if len(hits) != 1:
        print(f"  !! {sel['origin']} | {sel['qkey']} 命中 {len(hits)} 条")
        return None
    return hits[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()

    old = [json.loads(ln) for ln in OUT_JSONL.open(encoding="utf-8") if ln.strip()]
    start = max(int(r["id"].split("-")[-1]) for r in old) + 1
    oldq = {re.sub(r"\s+", "", r["query"]) for r in old}

    recs, ver, bad = [], [], []
    for k, sel in enumerate(SEL):
        it = find(sel)
        if not it:
            bad.append(sel["qkey"])
            continue
        q = norm_q(it["question"])
        if not q:
            bad.append(sel["qkey"])
            continue
        rec = {
            "id": f"s1-real-{start + len(recs):04d}",
            "scenario": "policy_qa",
            "sub_scenario": sel["sub"],
            "difficulty": sel["diff"],
            "risk": sel["risk"],
            "input": {"documents": [], "context": sel["ctx"], "qa_site": it["site"]},
            "query": q,
            "expected": {
                "output_type": "text_with_citations",
                "gold_answer": it["answer"],
                "required_citations": sel["cites"],
                "forbidden_claims": sel["forb"],
            },
            "real_level": "L0",
            "provenance": {
                "question_url": it["url"],
                "answer_url": it["url"],
                "site": it["site"],
                "fetched_at": FETCHED_AT,
                "list_url": it["list_url"],
                "published": it["pubdate"],
                "issuing_org": it["org"],
            },
            "split": sel["split"],
            "origin": it["origin"],
        }
        recs.append(rec)

    # 逐字校验：重读已抓取的原始 HTML，做「去空白后子串命中」
    print(f"[校验] {len(recs)} 条")
    for rec in recs:
        url = rec["provenance"]["answer_url"]
        try:
            raw, st = fetch(url)
        except Exception as exc:  # noqa: BLE001
            print(f"  [HTTP ERR] {rec['id']} {url} {repr(exc)[:60]}")
            st, raw = 0, ""
        txt = page_text(raw)
        v = {
            "id": rec["id"], "origin": rec["origin"], "url": url, "http_cached": st,
            "query_hit": re.sub(r"\s+", "", rec["query"]) in txt,
            "answer_hit": re.sub(r"\s+", "", rec["expected"]["gold_answer"]) in txt,
            "answer_len": len(rec["expected"]["gold_answer"]),
            "dup_query": re.sub(r"\s+", "", rec["query"]) in oldq,
        }
        ver.append(v)
        if not (v["query_hit"] and v["answer_hit"]) or v["http_cached"] != 200:
            print(f"  [FAIL] {rec['id']} q={v['query_hit']} a={v['answer_hit']} "
                  f"http={v['http_cached']} {url}")
            bad.append(rec["id"])

    ok = [r for r, v in zip(recs, ver) if v["query_hit"] and v["answer_hit"]
          and v["http_cached"] == 200 and not v["dup_query"]]
    failed = [r["id"] for r in recs if r not in ok]
    print(f"  逐字全通过 {len(ok)}/{len(recs)}；未通过/未入选 {failed}")

    stats = {
        "selected": len(SEL), "built": len(recs), "verified": len(ok),
        "by_origin": dict(Counter(r["origin"] for r in ok)),
        "by_sub": dict(Counter(r["sub_scenario"] for r in ok)),
        "by_diff": dict(Counter(r["difficulty"] for r in ok)),
        "by_split": dict(Counter(r["split"] for r in ok)),
        "answer_len_min": min((v["answer_len"] for v in ver), default=0),
        "answer_len_max": max((v["answer_len"] for v in ver), default=0),
        "bad": bad,
    }
    (DIR / "_s1_topup_verify.json").write_text(
        json.dumps({"stats": stats, "items": ver}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    if args.dry:
        print("[dry] 不写文件")
        return 0
    if len(ok) != len(SEL):
        print("[中止] 存在未通过项，不追加")
        return 1
    with OUT_JSONL.open("a", encoding="utf-8") as f:
        for rec in ok:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"[追加] {len(ok)} 条 → {OUT_JSONL.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
