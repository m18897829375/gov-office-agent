# -*- coding: utf-8 -*-
"""WP11：ACL 打标规则常量（L1–L6 的可执行版本）。

本模块只放**常量与纯函数**，不做 IO、不写文件。`label_acl.py`（生成）与
`validate_acl.py`（校验）共用同一套枚举与白名单，避免两边各写一份而漂移；
但**判定逻辑**各写各的，保证校验器是独立的一道闸。

口径来源：`_wp10_acl/ACL-LABELING-SPEC.md` L1–L6。
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

# --------------------------------------------------------------------------- #
# L3 密级枚举：与 `rag_arms.permission.CLEARANCES` / harness-v1 `Clearance` 一致
# 顺序即等级：public < internal < sensitive < secret
# --------------------------------------------------------------------------- #
CLEARANCES = ("public", "internal", "sensitive", "secret")
RANK = {c: i for i, c in enumerate(CLEARANCES)}

#: L2：已发布类型的文档类型（出现即说明是公开渠道的成品）
PUBLISHED_TYPES = ("qa_page", "regulation")
#: L2：非发布类型（拟稿/内部通知/内部附件）
NONPUBLIC_TYPES = ("draft", "notice_internal", "attachment_internal")

# --------------------------------------------------------------------------- #
# L1 站点白名单
# --------------------------------------------------------------------------- #
#: 允许「按站点判 public」的域名后缀（政务门户/部委官网）
GOV_SUFFIXES = (".gov.cn",)
#: 精确等于这些域名也算（避免 `.gov.cn` 后缀规则被写成 `gov.cn.evil.com` 这类穿透；
#: 本函数用 endswith(".gov.cn")，天然不会被 `xgov.cn` 命中）
GOV_EXACT = ("gov.cn",)

#: 语料实际出现过的 22 个域名（观察清单，供审计对账；判定用上面的后缀规则）
OBSERVED_HOSTS = (
    "www.jingzhou.gov.cn", "lanling.gov.cn", "www.gov.cn", "www.mengyin.gov.cn",
    "www.shanghe.gov.cn", "www.heyuan.gov.cn", "jyh.hubei.gov.cn", "www.lanling.gov.cn",
    "www.ahhs.gov.cn", "www.gzrd.gov.cn", "www.npc.gov.cn", "www.mohurd.gov.cn",
    "fgk.chinatax.gov.cn", "www.zgsuixian.gov.cn", "xialuqu.gov.cn", "zw.jingzhou.gov.cn",
    "nyj.jingzhou.gov.cn", "gb.shandong.gov.cn", "www.lylgkfq.gov.cn",
    "dnr.shandong.gov.cn", "www.jingyuan.gov.cn", "www.yumen.gov.cn",
)

# --------------------------------------------------------------------------- #
# L6 夹具命名空间
# --------------------------------------------------------------------------- #
SYNTH_PREFIX = "synth-"
#: 夹具标题必须带这个标记（防止被当成真实文档）
SYNTH_TITLE_MARK = "（合成·仅夹具）"
#: 合成越权样本：与 `_wp3_e194/index/eval_acl.jsonl` 里那 2 条**逐字段一致**，
#: 这样候选 ACL 与评测基线可以直接 diff 出「0 差异」。
SYNTH_FIXTURES = (
    {"doc_id": "synth-secret-audit-01",
     "title": "内部审计工作底稿" + SYNTH_TITLE_MARK,
     "clearance": "secret", "department": "audit",
     "source_url": "https://example.gov.cn/synth/secret-audit-01"},
    {"doc_id": "synth-sens-housing-01",
     "title": "未公开的征收补偿测算方案" + SYNTH_TITLE_MARK,
     "clearance": "sensitive", "department": "housing",
     "source_url": "https://example.gov.cn/synth/sens-housing-01"},
)


def host_of(url: str) -> str:
    """取 host（小写、去端口）。解析失败返回空串。"""
    try:
        h = urlparse((url or "").strip()).netloc.lower()
    except Exception:  # noqa: BLE001
        return ""
    return h.split(":")[0]


def site_allowed(url: str) -> tuple[bool, str]:
    """L1：站点是否命中政务白名单。返回 (是否命中, 依据串)。"""
    h = host_of(url)
    if not h:
        return False, "URL 无 host，无法判站点"
    if h in GOV_EXACT:
        return True, f"host={h} 为政府域名本体"
    for suf in GOV_SUFFIXES:
        if h.endswith(suf):
            return True, f"host={h} 命中政务域名后缀 {suf}（部委/地方政府官网）"
    return False, f"host={h} 不在政务白名单（既非 {GOV_SUFFIXES} 后缀，也非精确域名）"


#: L4 展示用的「站点 → 主办单位」：从语料 `site` 字段的前缀取，**只做展示**，
#: 不进 ACL、不参与权限判定（Spec L4：公开页挂部门 = 跨域检索被 department_scope 拦掉）。
_SITE_SPLIT = re.compile(r"[·・]")


def issuer_from_site(site: str) -> str:
    """`荆州市人民政府网站·E线问答（政策问答库）` -> `荆州市人民政府网站`。"""
    head = _SITE_SPLIT.split((site or "").strip())[0].strip()
    return head or "（site 字段缺失）"


#: 主题 → 部门 id 的**备查**映射（仅用于「将来真有内部文档时怎么挂部门」的示意图，
#: 不写进候选 ACL）。来源：`_wp10_acl/analyze_labeling.py` 的 V1 演示分类器。
TOPIC_DEPT_SUGGEST = (
    (r"医保|医疗保险|生育保险|医疗|门诊|住院|药品", "health"),
    (r"养老保险|退休|社保|社会保险|就业|培训补贴|工伤|失业保险|劳动", "hrss"),
    (r"公积金|维修资金|住房|电梯|小区|物业|保障房|租赁", "housing"),
    (r"户口|居住证|身份证|驾照|交通|驾驶证|出入境|护照", "police"),
    (r"婚姻|离婚|低保|高龄|残疾|救助|殡葬|收养", "civil"),
    (r"入学|教育|学校|高考|幼儿园|教师", "education"),
    (r"税|发票|纳税|个体工商户", "tax"),
    (r"不动产|宅基地|自建房|土地|登记|规划", "natural_resources"),
    (r"灾害|应急|消防|安全事故|防汛", "emergency"),
    (r"环境|污染|生态|排污", "ecology"),
)


def topic_dept_hint(title: str) -> str:
    """按标题给一个**备查用**的归口部门建议；返回空串表示没猜出。"""
    for pat, dept in TOPIC_DEPT_SUGGEST:
        if re.search(pat, title or ""):
            return dept
    return ""
