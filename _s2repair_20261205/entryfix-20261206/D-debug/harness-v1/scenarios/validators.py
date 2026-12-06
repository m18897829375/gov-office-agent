"""C5 确定性校验：harness **自身实现**的输入/结构校验工具。

> eval-v1 已于 2026-11-30 删除；本模块的校验工具为 harness 自身实现
> （输入/结构校验，**不产出评测分数**）。

本模块只做两件事：
1. 纯文本归一工具：`norm`（空白 + HTML 实体归一）、`coverage`（片段覆盖）、
   `deadline_hit`（期限命中）；
2. 场景门禁（输出契约里的校验，不是评测 grader）：
   - S1：引用逐字核验（doc/article/quote）；
   - S2：结构/要素/联系方式/格式校验（`format_check.detail` 的口径见
     `scenarios/contracts/S2.schema.json#/$defs/FormatDetail`：title / receiver /
     date / sign 四项布尔）；
   - S3：参会人/责任人/期限/决议一致性。

口径边界：本模块的 `ok/issue` 回答"产物是否满足输出契约与场景门禁"，
**不回答**"这篇稿子写得好不好"。评测分数由 `s3-eval` 的真实评测集承担，
两边不可比、也不互相替代。
"""

from __future__ import annotations

import html
import hashlib
import json
import re
from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Any

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ARTICLE_HEADING = re.compile(
    r"(?:^|(?<=[\n。；]))[ \t　]*(第[零〇一二三四五六七八九十百千万两0-9]+条(?:之[零一二三四五六七八九十百0-9]+)?)"
    r"(?=[\s：:、。]|$)"
)
_OUTLINE_HEADING = re.compile(
    r"(?m)^[ \t　]*(?P<label>[0-9]+(?:\.[0-9]+)+(?=\s)|[0-9]+[.、](?!\d)|"
    r"[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）)"
    r"[ \t　]*(?P<title>[^\n。；]{1,100})"
)

#: S1 产物正文的一级标题（`draft.md` / `final.md` 首行必须是 markdown 标题）
_ANSWER_HEADING = "# 政策法规问答"

#: 公文文种（标题判定用）；与 `scenarios/contracts/S2.schema.json` 的 `doc_type`
#: 枚举（通知/请示/报告）保持兼容，同时覆盖真实语料里常见的其它文种。
_DOC_TYPES: tuple[str, ...] = (
    "通知",
    "请示",
    "报告",
    "意见",
    "函",
    "批复",
    "决定",
    "公告",
    "通报",
    "纪要",
    "命令",
    "方案",
)
#: 中文成文日期：〇二〇二六年十二月十日 / 二〇二六年十二月十日 等
_CN_DATE_RE = re.compile(
    r"[〇零一二三四五六七八九]{2,4}年[〇零一二三四五六七八九十]{1,3}月"
    r"[〇零一二三四五六七八九十]{1,3}日"
)
_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
#: 主送机关行：以中/英文冒号结尾，且不是联系方式/依据/注
_RECEIVER_RE = re.compile(r"^.{2,80}[：:]$")
_NOT_RECEIVER_RE = re.compile(r"联系人|联系电话|电话|依据|注[：:]|说明")
#: 落款机关后缀（用于 sign 判定）
_SIGN_SUFFIXES: tuple[str, ...] = (
    "局",
    "委",
    "办",
    "政府",
    "公司",
    "厅",
    "部",
    "院",
    "处",
    "所",
    "中心",
    "办公室",
    "委员会",
)


class ValidatorError(RuntimeError):
    """校验输入非法（历史异常名，保留以兼容既有调用方的 except）。"""


def norm(text: Any) -> str:
    """空白 + HTML 实体归一：去标签实体、全角空格转半角、压缩空白、转小写。

    `doc_md`/转录文本里常见 `&nbsp;`、全角空格与换行差异，逐字核验前必须归一；
    这是**文本比较**口径，不是评测口径。
    """
    value = html.unescape(str(text if text is not None else ""))
    value = value.replace("\u3000", " ").replace("\xa0", " ")
    value = re.sub(r"\s+", " ", value)
    return value.strip().lower()


def coverage(needle: str, haystack: str) -> float:
    """`needle` 的字符二元组有多大比例出现在 `haystack` 里（0.0–1.0）。

    结构断言用（如"决议是否覆盖会议记录"），不做语义判断；空 needle → 0.0。
    """
    left = re.sub(r"\s+", "", norm(needle))
    right = re.sub(r"\s+", "", norm(haystack))
    if not left or not right:
        return 0.0
    if len(left) == 1:
        return 1.0 if left in right else 0.0
    grams = {left[index : index + 2] for index in range(len(left) - 1)}
    hit = sum(1 for gram in grams if gram in right)
    return round(hit / len(grams), 4)


def deadline_hit(deadline: str, out: str) -> bool:
    """期限是否出现在正文：先逐字，再把中文日期折叠成数字后比对。"""
    needle = norm(deadline)
    haystack = norm(out)
    if not needle:
        return False
    if needle in haystack:
        return True
    digits = _date_digits(needle)
    return bool(digits) and digits in _date_digits(haystack)


_CN_DIGITS = {
    "〇": "0",
    "零": "0",
    "一": "1",
    "二": "2",
    "三": "3",
    "四": "4",
    "五": "5",
    "六": "6",
    "七": "7",
    "八": "8",
    "九": "9",
}


def _date_digits(text: str) -> str:
    """把 `2026年12月20日` / `二〇二六年十二月二十日` 折叠成 `2026-12-20` 形态。"""
    match = re.search(
        r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", str(text or "")
    )
    if match:
        return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    cn = _CN_DATE_RE.search(str(text or ""))
    if not cn:
        match = _ISO_DATE_RE.search(str(text or ""))
        return match.group(0) if match else ""
    raw = cn.group(0)
    year_part, rest = raw.split("年", 1)
    month_part, day_part = rest.split("月", 1)
    year = "".join(_CN_DIGITS.get(ch, "") for ch in year_part)
    month = _cn_number(month_part)
    day = _cn_number(day_part.replace("日", ""))
    if not year or month is None or day is None:
        return ""
    return f"{int(year):04d}-{month:02d}-{day:02d}"


def _cn_number(text: str) -> int | None:
    """`十二` / `二十` / `十` / `二` → int；含未知字符返回 None。"""
    value = str(text or "").strip()
    if not value:
        return None
    if "十" not in value:
        if any(ch not in _CN_DIGITS for ch in value):
            return None
        return int("".join(_CN_DIGITS[ch] for ch in value))
    head, _, tail = value.partition("十")
    tens = 1 if not head else (int(_CN_DIGITS[head]) if head in _CN_DIGITS else None)
    ones = 0 if not tail else (int(_CN_DIGITS[tail]) if tail in _CN_DIGITS else None)
    if tens is None or ones is None:
        return None
    return tens * 10 + ones


# ---------------------------------------------------------------------------
# 结构判定（S2 `format_check.detail`）
# ---------------------------------------------------------------------------
def _body_lines(text: str) -> list[str]:
    return [line.strip() for line in str(text or "").splitlines() if line.strip()]


def _title_like(line: str) -> bool:
    if not line or len(line) > 120:
        return False
    if line.endswith(("：", ":", "。", "；", ";", "，", ",")):
        return False
    # A heading may legitimately mention a policy basis or an explanatory notice.
    # Exclude labelled metadata lines, rather than those words inside a title.
    if re.match(r"^(?:联系人|联系电话|电话|依据|注|说明)\s*[：:]", line):
        return False
    return any(line.endswith(doc_type) for doc_type in _DOC_TYPES)


def _sign_like(line: str) -> bool:
    if not line or not (2 <= len(line) <= 60):
        return False
    if line.endswith(("：", ":", "。", "；", ";", "，", ",")):
        return False
    return any(line.endswith(suffix) for suffix in _SIGN_SUFFIXES)


def format_detail(text: str) -> dict[str, bool]:
    """四要素结构判定，口径 = `contracts/S2.schema.json#/$defs/FormatDetail`。"""
    lines = _body_lines(text)
    title = bool(lines) and _title_like(lines[0])
    receiver = any(
        _RECEIVER_RE.match(line) and not _NOT_RECEIVER_RE.search(line)
        for line in lines[1:6]
    )
    date_index = -1
    for index in range(len(lines) - 1, max(-1, len(lines) - 5), -1):
        if _CN_DATE_RE.search(lines[index]) or _ISO_DATE_RE.search(lines[index]):
            date_index = index
            break
    date = date_index >= 0
    sign = False
    if date_index > 0:
        for index in range(date_index - 1, max(-1, date_index - 4), -1):
            if lines[index]:
                sign = _sign_like(lines[index])
                break
    return {"title": title, "receiver": receiver, "date": date, "sign": sign}


# ---------------------------------------------------------------------------
# S1：引用逐字核验
# ---------------------------------------------------------------------------
_QUANTITY = re.compile(
    r"(百分之)?([0-9]+(?:\.[0-9]+)?|[零〇一二两三四五六七八九十百千万亿]+)"
    r"\s*(%|％|个?工作日|个月|万元|元|年|月|日|天|人|次)?"
)


def _policy_quantities(text: str) -> set[tuple[str, str]]:
    quantities = set()
    for prefix, number, unit in _QUANTITY.findall(text):
        if not unit and not prefix:
            continue
        if prefix:
            unit = "%"
        if number[0].isascii():
            number = format(Decimal(number).normalize(), "f")
        elif number == "百":
            number = "100"
        else:
            converted = _cn_number(number.replace("两", "二"))
            if converted is not None:
                number = str(converted)
        quantities.add((number, unit.replace("个工作日", "工作日").replace("％", "%")))
    return quantities


_CLAIM_MARKER = re.compile(
    r"(?:^|(?<=[。；;\n]))[ \t]*(?:[一二三四五六七八九十]+是|[一二三四五六七八九十]+、|"
    r"[（(][一二三四五六七八九十0-9]+[）)]|\d+[.、](?!\d)|[-*]\s+)"
)


def policy_claim_issues(answer: str, citations: list[dict[str, Any]]) -> list[dict[str, str]]:
    """分项或多句结论必须逐句落到有效原文；转述不明确时交回补证。"""
    body = re.split(r"(?m)^\s*(?:#{1,6}\s*)?(?:政策)?依据[：:]\s*$", answer, maxsplit=1)[0]
    body = re.sub(r"^\s*#\s*政策法规问答\s*", "", body).strip()
    markers = list(_CLAIM_MARKER.finditer(body))
    chunks = [body]
    if markers:
        prefix = body[:markers[0].start()].strip()
        chunks = [body[m.end():markers[i + 1].start() if i + 1 < len(markers) else None]
                  for i, m in enumerate(markers)]
        # 只略过以冒号结束的列表导语；正文中的独立事实仍要核对。
        if prefix and not prefix.endswith(("：", ":")) and not re.fullmatch(
                r"[^。！？]*(?:举措|措施|方面|规定|做法|如下)[。]?", prefix):
            chunks.insert(0, prefix)
    sentences = [s.strip() for chunk in chunks for s in re.split(r"[。；;\n]", chunk) if s.strip()]
    if not sentences:
        return [{"code": "missing_element", "field": "answer", "message": "稿件缺少可核的结论正文。"}]
    def comparable(text):
        compact = re.sub(r"\s+", "", text)
        return re.sub(r"[零〇一二两三四五六七八九十]+(?=(?:个?工作日|个月|年|天|日|人|次))",
                      lambda m: str(n) if (n := _cn_number(m[0].replace("两", "二"))) is not None else m[0],
                      compact)

    quoted = [comparable(str(c.get("quote") or "")) for c in citations]
    issues = []
    for i, sentence in enumerate(sentences, 1):
        claim = re.sub(r"^(?:依据|根据)《[^》]+》(?:第[^，,。]{1,12}条)?[，,]", "", sentence)
        claim = comparable(claim)
        # 简短答复“会收回”后接带原句的详细说明时，共用该引文。
        if len(claim) <= 4 and claim.startswith("会"):
            claim = claim[1:]
        if not any(claim and any(not re.search(r"(?:不得|禁止|严禁|不允许|不能|不应|不会|无需|免于|不|未)$",
                                               quote[:m.start()])
                                 for m in re.finditer(re.escape(claim), quote)) for quote in quoted):
            issues.append({"code": "other", "field": "answer",
                           "message": f"第{i}项结论缺少直接引文：{sentence[:85]}。请将结论写成材料原句，并附该句引用。"})
    return issues


def policy_refusal_markdown(input_data: dict[str, Any]) -> str:
    question = str(input_data.get("question") or "").strip()
    return f"{_ANSWER_HEADING}\n\n给定材料不足以回答“{question}”。请补充与该问题有关的具体条款。"


def _policy_sections(text: str):
    headings = list(_ARTICLE_HEADING.finditer(text)) or list(_OUTLINE_HEADING.finditer(text))
    for i, heading in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        label = heading.group(1)
        yield (label, heading.group().strip(), label.rstrip(".、")), text[heading.start(1):end]


def policy_evidence_catalog(documents: list[dict[str, Any]]) -> tuple[str, dict[str, dict[str, str]]]:
    """编号只在指定材料的当前快照内有效；不访问全局文档索引。"""
    raw = json.dumps(documents, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    version = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    catalog = {}
    if len({d.get("doc_id") for d in documents}) != len(documents):
        return version, catalog
    for document in documents:
        for labels, section in _policy_sections(document.get("text") or ""):
            body = section[len(labels[0]):].lstrip(" \t　：:")
            for match in re.finditer(r"[^。！？；\n]+[。！？；]?", body):
                quote = match.group().strip()
                if 2 <= len(quote) <= 1000:
                    catalog[f"E{len(catalog) + 1}"] = {
                        "doc_id": document["doc_id"], "article": labels[0], "quote": quote,
                    }
    return version, catalog


def check_citations(
    documents: list[dict[str, Any]], citations: list[dict[str, Any]]
) -> dict[str, Any]:
    """按文档及条款截取原文，再匹配连续引文，保留大小写与标点。"""
    by_id = {str(doc.get("doc_id")): doc for doc in documents or []}
    per: list[dict[str, Any]] = []
    for raw in citations or []:
        citation = (
            raw
            if isinstance(raw, dict)
            else {"doc_id": "", "article": "", "quote": str(raw)}
        )
        doc_id = str(citation.get("doc_id") or "").strip()
        article = str(citation.get("article") or "").strip()
        quote = str(citation.get("quote") or "").strip()
        doc = by_id.get(doc_id)
        doc_text = str(doc.get("text") or "") if doc else ""
        sections = [section for labels, section in _policy_sections(doc_text) if article in labels]
        article_found = bool(sections)
        quote_found = bool(quote and any(
            " ".join(html.unescape(quote).split()) in " ".join(html.unescape(section).split())
            for section in sections
        ))
        per.append(
            {
                "doc_id": doc_id,
                "article": article,
                "article_found": article_found,
                "quote_found": quote_found,
            }
        )
    if not per:
        return {"ok": False, "per_citation": [], "reason": "no_citation"}
    ok = all(item["article_found"] and item["quote_found"] for item in per)
    if ok:
        return {"ok": True, "per_citation": per}
    if any(not item["quote_found"] for item in per):
        reason = "quote_not_verbatim"
    else:
        reason = "article_not_found"
    return {"ok": False, "per_citation": per, "reason": reason}


def _s1_issues(
    check: dict[str, Any],
    citations: list[dict[str, Any]],
    documents: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if not citations:
        issues.append(
            {
                "code": "citation_not_verbatim",
                "message": "有答案但没有引用；S1 要求每个结论至少一条逐字引用",
                "field": "citations",
            }
        )
        return issues
    known_docs = {str(doc.get("doc_id")) for doc in documents or []}
    for index, item in enumerate(check.get("per_citation") or []):
        if not item.get("quote_found"):
            issues.append(
                {
                    "code": "citation_not_verbatim",
                    "message": f"第 {index + 1} 条引用的 quote 未在指定条款逐字命中",
                    "field": "citations",
                }
            )
        if not item.get("article_found"):
            code = (
                "citation_article_missing"
                if item.get("doc_id") in known_docs
                else "citation_doc_unknown"
            )
            issues.append(
                {
                    "code": code,
                    "message": f"第 {index + 1} 条引用的文档/条号未在输入中找到",
                    "field": "citations",
                }
            )
    return issues


def validate_s1(
    input_data: dict[str, Any],
    parsed: dict[str, Any],
    *,
    model_raw: str,
    request_id: str,
) -> dict[str, Any]:
    documents = input_data.get("documents") or []
    refused = bool(parsed.get("refused"))
    answer = str(parsed.get("answer") or "").strip()
    citations = [
        raw
        if isinstance(raw, dict)
        else {"doc_id": "", "article": "", "quote": str(raw)}
        for raw in (parsed.get("citations") or [])
    ]
    refusal_reason = parsed.get("refusal_reason")
    selection_invalid = False
    if "evidence_ids" in parsed:
        version, catalog = policy_evidence_catalog(documents)
        ids = parsed["evidence_ids"]
        selection_invalid = (
            refused or parsed.get("source_version") != version or not isinstance(ids, list)
            or not 1 <= len(ids) <= 20 or any(type(i) is not str or i not in catalog for i in ids)
            or len(set(ids)) != len(ids)
        )
        citations = [] if selection_invalid else [catalog[i] for i in ids]
        answer = "\n".join(f"{i}. {c['quote']}" for i, c in enumerate(citations, 1))

    if refused:
        issues: list[dict[str, Any]] = []
        if citations:
            issues.append(
                {
                    "code": "other",
                    "message": "拒答时不应携带引用",
                    "field": "citations",
                }
            )
        check = {
            "ok": not citations,
            "per_citation": [],
            "reason": "refused" if not citations else "refusal_with_citations",
        }
        answer_md = policy_refusal_markdown(input_data)
        if answer != answer_md.partition("\n\n")[2] and (
            _policy_quantities(answer) or _policy_quantities(str(refusal_reason or ""))
        ):
            issues.append({"code": "other", "field": "answer", "message": "拒答不得附加未经核验的数额或期限。"})
        refusal_reason = "给定材料缺少能够回答该问题的具体条款。"
        validation = {"ok": not issues, "issues": issues}
    else:
        check = check_citations(documents, citations)
        issues = _s1_issues(check, citations, documents)
        if check["ok"]:
            issues.extend(policy_claim_issues(answer, citations))
            quoted = "\n".join(str(c.get("quote") or "") for c in citations)
            if _policy_quantities(answer) - _policy_quantities(quoted):
                issues.append({"code": "other", "field": "answer",
                               "message": "结论中的数值及单位缺少逐字引文支持，请复核。"})
        answer_md = f"{_ANSWER_HEADING}\n\n{answer}"
        if answer and citations:
            bullets = "\n".join(
                f"- {c.get('doc_id')}#{c.get('article')}：{c.get('quote')}"
                for c in citations
            )
            answer_md = f"{_ANSWER_HEADING}\n\n{answer}\n\n依据：\n{bullets}"
        if not answer:
            issues.append(
                {
                    "code": "missing_element",
                    "message": "answer 为空",
                    "field": "answer",
                }
            )
        validation = {"ok": not issues, "issues": issues}

    if selection_invalid:
        validation["ok"] = False
        validation["issues"].append({"code": "other", "field": "citations",
                                     "message": "来源句编号无效、重复或材料版本已变更，请重新选择。"})
    return {
        "answer_md": answer_md,
        "citations": citations,
        "citation_check": check,
        "refused": refused,
        "refusal_reason": refusal_reason,
        "model_raw": model_raw,
        "request_id": request_id,
        "validation": validation,
    }


# ---------------------------------------------------------------------------
# S2：结构 / 要素 / 联系方式 / 格式
# ---------------------------------------------------------------------------
def format_structure(text: str) -> dict[str, Any]:
    """S2 结构校验：四要素全中才算 `ok`（口径见 `format_detail` / S2 契约）。"""
    detail = format_detail(text)
    return {"ok": all(detail.values()), "detail": detail}


def business_markdown(
    scenario_key: str, input_data: dict[str, Any], structured: dict[str, Any]
) -> str:
    """S1/S3：把结构化模型输出渲染成**人类可读 markdown**（`answer_md` / `minutes_md`）。

    用途：DSH 路径下业务工具（`biz.draft.write` / `biz.revision.revise`）的 `content`
    必须是 markdown 正文；结构化 JSON 只留在 `output`。渲染直接复用
    `validate_s1` / `validate_s3` 已有的 markdown 装配，不复制第二套规则。
    """
    key = str(scenario_key or "").strip().upper()
    if key == "S1":
        return str(
            validate_s1(
                dict(input_data or {}),
                dict(structured or {}),
                model_raw="",
                request_id="business-markdown",
            )["answer_md"]
        )
    if key == "S3":
        return str(
            validate_s3(
                dict(input_data or {}),
                dict(structured or {}),
                model_raw="",
                request_id="business-markdown",
            )["minutes_md"]
        )
    raise ValueError(f"business_markdown only supports S1/S3, got {scenario_key!r}")


_S2_DATE = re.compile(
    rf"{_CN_DATE_RE.pattern}|\d{{4}}年\d{{1,2}}月\d{{1,2}}日|"
    rf"{_ISO_DATE_RE.pattern}|(?<!\d)\d{{1,2}}月\d{{1,2}}日"
)


def _s2_date_key(text: str) -> str:
    if "年" not in text and "月" in text:
        month, day = text.rstrip("日").split("月")
        return f"{int(month):02d}-{int(day):02d}"
    return _date_digits(text)


def _s2_deadline_use(text: str, match: re.Match, *, work_date: bool) -> bool:
    before = text[max(0, match.start() - 14):match.start()]
    after = text[match.end():match.end() + 14]
    return bool(re.search(r"(?:截止(?:日期|时间)?|截至|最迟|限至)[至为到于：:\s]*$", before)
                or re.match(r"\s*(?:之|以)?前", after)
                or work_date and re.match(r"\s*(?:完成|报送|提交|更新|上报)", after))


def _unsupported_s2_deadlines(body: str, input_data: dict[str, Any]) -> list[str]:
    elements = input_data.get("elements") or {}
    notice = input_data.get("doc_type") == "通知"
    allowed = {_s2_date_key(m[0]) for m in _S2_DATE.finditer(str(elements.get("deadline") or ""))}
    for ref in input_data.get("references") or []:
        material = ref.get("text") or ""
        allowed.update(_s2_date_key(m[0]) for m in _S2_DATE.finditer(material)
                       if not notice or _s2_deadline_use(material, m, work_date=True))
        if not notice:
            allowed.update(_s2_date_key(m[0]) for m in _S2_DATE.finditer(ref.get("title") or ""))
    if not notice:
        for item in elements.get("basis") or []:
            allowed.update(_s2_date_key(m[0]) for m in _S2_DATE.finditer(item))
    allowed.update(k[-5:] for k in tuple(allowed))
    unsupported = []
    for match in _S2_DATE.finditer(body):
        if not _s2_deadline_use(body, match, work_date=notice):
            continue
        if _s2_date_key(match[0]) not in allowed and match[0] not in unsupported:
            unsupported.append(match[0])
    if notice:
        duration = re.compile(r"[0-9一二三四五六七八九十两]+(?:个工作日|个自然日|天|日)(?:之|以)?内")
        sources_text = "。".join([str(elements.get("deadline") or ""),
                                 *(ref.get("text") or "" for ref in input_data.get("references") or [])])
        allowed_durations = set(duration.findall(sources_text))
        for token in duration.findall(body):
            if token not in allowed_durations and token not in unsupported:
                unsupported.append(token)
    return unsupported


_NOTICE_BASIS = re.compile(r"《([^《》\n]+)》(第[一二三四五六七八九十百千万零〇0-9]+条)?")
_NOTICE_NEGATIVE = r"(?:无需|无须|不用|免予|不再|不得|不必|不需|不要求|不设|不作|不纳入|禁止|取消)(?:另行|另外|进行|开展|组织|任何|单独|重复|再|设置|年度|绩效|专项|集中)*"
_NOTICE_DUTIES = {"报送": r"报送|上报|报交|报至|报县", "考核": r"考核|考评"}


def _notice_basis(data: dict[str, Any]) -> list[tuple[str, str, bool]]:
    """Only format a named source, with article labels verified in that same source."""
    return [(value, *_notice_source(value, data.get("references") or []))
            for value in dict.fromkeys((data.get("elements") or {}).get("basis") or [])]


def _notice_source(value: str, refs: list[dict[str, Any]]) -> tuple[str, bool]:
    from scenarios.s2_grounding import basis_evidence
    item = basis_evidence(value, refs)
    return item["citation"], item["status"] == "verified"


def _notice_extra_citations(body: str, data: dict[str, Any]) -> list[str]:
    unsupported = []
    for lead in re.finditer(r"(?:根据|依据|按照|依照)\s*(《[^。；，,\n]{1,250})", body):
        for match in _NOTICE_BASIS.finditer(lead[1]):
            citation = match[0]
            if not _notice_source(citation, data.get("references") or [])[1] and citation not in unsupported:
                unsupported.append(citation)
    return unsupported



def _notice_cites(body: str, value: str, citation: str) -> bool:
    if citation in body:
        return True
    # Unbracketed original names may already occur in prose.
    return "《" not in value and value in re.sub(r"《[^》]*》", "", body)


def _notice_body_parts(raw: str, recipient: str) -> tuple[str, str]:
    """Preserve a supplied heading and salutation when adding a lead paragraph."""
    lines = raw.splitlines(keepends=True)
    for index, line in enumerate(lines[:8]):
        if line.strip().rstrip("：:") == recipient and line.strip().endswith(("：", ":")):
            return "".join(lines[:index + 1]).rstrip(), "".join(lines[index + 1:]).lstrip()
    if raw.startswith("#") and lines:
        return lines[0].rstrip(), "".join(lines[1:]).lstrip()
    return "", raw


_HANDOFF_SOURCE = re.compile(r"(?:并)?将(?P<item>[一-龥]{2,12}?(?:结果|清单|记录))"
                             r"(?:移交|交给|交至|交|报送至)(?P<role>[一-龥]{2,12}岗)$")
_HANDOFF_REQUEST = re.compile(r"(?:并)?将(?P<item>[一-龥]{0,12}?(?:结果|清单|记录))"
                              r"(?:报送至|报送给|报送到|交给|交至|移交|交)(?P<role>[一-龥]{2,12}岗)$")
_HANDOFF_FREQUENCY = re.compile(r"每天|每日|每周|每月|定期|按[日周月季年]|逐[日周月]|分批|分次|每次|分别|另行|额外|全县|所有|全体")


def _handoff_issues(body, data):
    """Check an explicit handoff to a named post, including its direct recipient and object."""
    from scenarios.s2_grounding import basis_evidence, style_only
    refs = [r for r in data.get("references") or [] if not style_only(r)
            and not re.search(r"不作为本事项依据|仅供登记体例", r["text"])]
    contact = ((data.get("elements") or {}).get("contact") or {}).get("name", "")
    cited = (data.get("elements") or {}).get("basis") or []
    verified = {r["doc_id"] for r in refs for value in cited
                if basis_evidence(value,[r])["status"] == "verified"}
    pairs = set()
    main_recipient = str((data.get("elements") or {}).get("main_recipient") or "")
    actor_pattern = re.compile(r"(?:请|由|要求|责成)([一-龥]{1,18}?(?:办公室|部门|业务组|工作组|学校|单位|乡镇|社区|组|岗|科|局))"
                               r"(?=负责|于|在|办理|完成|开展|将|均|应|须|确保|登记)")
    context = re.compile(r"曾经|此前|去年|往年|例如|如果|如需|假设")
    negative = False
    source_clauses = []
    for ref in refs:
        operative = "。".join(sentence for sentence in re.split(r"[。；;\n]", ref["text"])
                            if not context.search(sentence))
        for clause in re.split(r"[，,。]", operative):
            clause = clause.strip()
            source_clauses.append(clause)
            if re.search(r"(?:无需|免予|免报|不得|不必|禁止|不要求|不用|无须).{0,20}(?:交|报)|免报", clause):
                negative = True
                continue
            match = _HANDOFF_SOURCE.fullmatch(clause)
            if match and ref["doc_id"] in verified:
                item, role = match.groups()
                pairs.add((item, role))
                if (contact == "演练" + role
                        and re.search(r"联系人[：:]\s*"+re.escape(contact)+r"(?=[，,。；;\s]|$)", ref["text"])):
                    pairs.add((item, contact))
    if not pairs:
        return None
    issues = []
    objects = "|".join(re.escape(item) for item, _ in sorted(pairs))
    duty = re.compile(_NOTICE_DUTIES["报送"] + rf"|将(?:{objects}|结果)(?:移交|交)")
    negative_action = re.compile(_NOTICE_NEGATIVE + r".{0,15}(?:报送|上报|交)|免报")
    for sentence in re.split(r"[。；;\n]", body):
        clauses = re.split(r"[，,]", sentence)
        for clause in clauses:
            if not duty.search(clause) or negative_action.search(clause) or context.search(clause):
                continue
            normalized = re.sub(r"^(?:[一二三四五六七八九十]+、|请|须|应当)\s*", "", clause.strip())
            match = _HANDOFF_REQUEST.fullmatch(normalized)
            allowed = False
            if match:
                item, role = match.groups()
                allowed = (item, role) in pairs
                if item == "结果" and not allowed:
                    # An anaphor needs the actual deliverable stated in this draft.
                    candidates = {obj for obj, target in pairs if target == role and obj.endswith("结果")}
                    allowed = len(candidates) == 1 and next(iter(candidates)) in body[:body.find(clause)]
            extra_actor = any(actor != main_recipient for actor in actor_pattern.findall(sentence))
            if not allowed or negative or extra_actor or _HANDOFF_FREQUENCY.search(sentence):
                issues.append({"field":"报送","code":"other","message":"报送对象、内容、频率或范围缺少一致的交办依据，请核对："+clause.strip()[:100]})
        for match in re.finditer(r"([一-龥]{2,12}(?:结果|清单|记录))由([一-龥]{2,12}岗)(?:统一|负责)?汇总", sentence):
            item, role = match.groups()
            assigned = re.compile(re.escape(item) + r"由" + re.escape(role) + r"(?:统一|负责)?汇总")
            if not any(assigned.search(c) and not negative_action.search(c)
                       and not re.search(_NOTICE_NEGATIVE, c) and not context.search(c) for c in source_clauses):
                issues.append({"field":"assignment","code":"other","message":"接收方的汇总责任缺少材料依据，请核对："+match[0]})
    return issues


def _notice_duty_issues(body: str, data: dict[str, Any]) -> list[dict[str, str]]:
    # Check operational requirements, not every mention of an administrative term.
    source = "。".join(ref["text"] for ref in data.get("references") or [])
    source += "。" + str((data.get("elements") or {}).get("subject") or "")
    clauses = re.split(r"[。；;，,\n]", source)
    issues = []
    handoff = _handoff_issues(body, data)
    if handoff is not None:
        issues.extend(handoff)
    for label, terms in _NOTICE_DUTIES.items():
        if label == "报送" and handoff is not None:
            continue
        # Scope negation up to the action, allowing an intervening recipient.
        negated = re.compile(rf"{_NOTICE_NEGATIVE}(?:(?:向|给|由)[^。；，,]{{1,20}}?)?(?:{terms})")
        requires = re.compile(rf"(?:请|应当|必须|务必|须(?!知)|应(?=将|于|在|按)|并将|要将|将|纳入|列入|开展|实施)"
                              rf"[^。；;，,\n]{{0,65}}(?:{terms})|(?:{terms})(?:至|到|给)")
        def affirmative(clause: str) -> bool:
            return bool(requires.search(clause) and not negated.search(clause))

        asks = any(affirmative(c) for c in re.split(r"[。；;，,\n]", body))
        if not asks:
            continue
        if not any(affirmative(c) for c in clauses):
            issues.append({"code": "other", "field": label, "message": f"正文新增{label}要求，任务材料未提供相应要求，请人工核对"})
    return issues


# Only an unmistakable personnel-training action is eligible for mechanical correction.
# "培训材料/课程" can be an object of quite different work and is not such an action.
_TRAIN = (r"(?:加强|组织|开展|安排|举办|实施|参加)(?:(?:对|面向|有关|相关|全体|一线|窗口|工作|业务|"
          r"服务|人员|职工|员工|干部|职员|集中|专项|内部|岗前|岗位|技能|进行|开展|参加|的)){0,8}"
          r"培训(?!材料|资料|手册|教材|记录|档案|课程|需求|计划|通知|系统|平台|项目)")
# Shared predicate: "完成资料整理和人员培训" assigns both activities. Keep
# the whole coordination for human review when its training duty lacks evidence.
_TRAIN_COORDINATED = (
    r"完成[^。；;，,\n]{1,70}?(?:以及|和|与|及|、)"
    r"(?:对)?(?:工作人员|业务人员|服务人员|办事人员|人员|员工|职工|干部)"
    r"(?:的)?(?:业务|岗位|岗前|技能|专项|集中)?培训(?:工作)?"
    r"(?!工作|材料|资料|手册|教材|记录|档案|课程|需求|计划|通知|系统|平台|项目|总结|台账|方案)"
)
_TRAIN_ACTION = re.compile(rf"{_TRAIN}|{_TRAIN_COORDINATED}")
_TRAIN_NEGATIVE = re.compile(r"(?:不(?:再|需|用|要求|安排|组织|开展|得|必)|无须|无需|禁止|免予)(?:完成[^，。；\n]{1,80}|[^，。；\n]{0,18})培训")
_TRAIN_PAST = re.compile(r"曾经?|已经?|此前|去年|往年")
_TRAIN_SIMPLE = re.compile(rf"(?:并|同时)?(?:请|须|应当|务必)?{_TRAIN}(?:工作)?")
_NOTICE_NUMBER = re.compile(r"^(\s*(?:[一二三四五六七八九十]+、|[0-9]+[.、])?\s*)")


def _notice_training_evidence(data: dict[str, Any]) -> tuple[bool, bool, str]:
    elements = data.get("elements") or {}
    refs = data.get("references") or []
    values = [str(elements.get("subject") or ""), *(ref["text"] for ref in refs)]
    positive = negative = ambiguous = False
    for value in values:
        for sentence in re.split(r"[。；;\n]", value):
            if not _TRAIN_ACTION.search(sentence) and not _TRAIN_NEGATIVE.search(sentence):
                continue
            if _TRAIN_ACTION.search(sentence) and re.search(r"如需|如有|如果|若|视情况|例如|示例|举例|一词|字样|仅供参考", sentence):
                ambiguous = True
                continue
            for clause in re.split(r"[，,]", sentence):
                if _TRAIN_NEGATIVE.search(clause):
                    negative = True
                elif (_TRAIN_ACTION.search(clause) and not _TRAIN_PAST.search(clause)
                      and (_TRAIN_SIMPLE.fullmatch(clause.strip()) or re.search(r"请|须|务必|负责|应当|要求", clause))):
                    positive = True

    # Only a complete, bounded directive from a named, verified task source can
    # replace a standalone action. Multiple different directives are ambiguous.
    names = {citation for _, citation, supported in _notice_basis(data) if supported}
    directives = []
    for ref in refs:
        title = re.sub(r"[（(]节选[）)]$", "", ref["title"].strip()).strip("《》")
        if f"《{title}》" not in names:
            continue
        for match in re.finditer(r"(?:^|[，,。；;\n])\s*(请[^，,。；;：:\n]{2,160})(?=[。；;\n]|$)", ref["text"]):
            phrase = match[1].strip()
            if ("培训" not in phrase and not re.search(r"如需|如果|若|例如|举例", phrase)
                    and re.search(r"更新|展示|张贴|核对|整理|登记|归档|办理|核验|发布|公示|核实", phrase)):
                directives.append(phrase)
    unique = list(dict.fromkeys(directives))
    return positive and not negative and not ambiguous, ambiguous or positive and negative, unique[0] if len(unique) == 1 else ""


def _notice_training(body: str, data: dict[str, Any], assemble: bool) -> tuple[str, list[str]]:
    if not _TRAIN_ACTION.search(body):
        return body, []
    authorized, ambiguous, directive = _notice_training_evidence(data)
    if authorized:
        return body, []
    issues = []

    def correct(match: re.Match) -> str:
        sentence = match[0]
        if not _TRAIN_ACTION.search(sentence):
            return sentence
        prefix = _NOTICE_NUMBER.match(sentence)[0]
        parts = re.split(r"([，,])", sentence[len(prefix):])
        edits = []
        for index in range(0, len(parts), 2):
            clause = parts[index].strip()
            if not _TRAIN_ACTION.search(clause) or _TRAIN_NEGATIVE.search(clause) or _TRAIN_PAST.search(clause):
                continue
            # Conditional, mixed, or conflicting wording requires a human decision.
            if (not assemble or not directive or ambiguous or not _TRAIN_SIMPLE.fullmatch(clause)
                    or re.search(r"如果|如需|若|除非|视情况|培训后|培训前", sentence)):
                issues.append(clause)
                continue
            edits.append(index)
        if not edits:
            return sentence
        remaining = [i for i in range(0, len(parts), 2) if i not in edits and parts[i].strip()]
        if not remaining:
            return prefix + directive
        # If training was the sole predicate, retain the source directive instead
        # of leaving a numbered fragment such as "请各窗口结合实际" by itself.
        if not any(re.search(r"更新|展示|张贴|整理|核对|登记|归档|核实|办理|提供|确保|完成|落实|发布", parts[i]) for i in remaining):
            issues.extend(parts[i].strip() for i in edits)
            return sentence
        return prefix + "".join((parts[i - 1] if n else "") + parts[i] for n, i in enumerate(remaining))

    return re.sub(r"[^。；;\n]+", correct, body), list(dict.fromkeys(issues))


def validate_s2(
    input_data: dict[str, Any],
    body: str,
    *,
    assemble: bool,
    date_cn: str,
    model_raw: str,
    request_id: str,
) -> dict[str, Any]:
    elements = input_data.get("elements") or {}
    doc_type = str(input_data.get("doc_type") or "通知")
    agency = str(elements.get("issuing_agency") or "").strip()
    recipient = str(elements.get("main_recipient") or "").strip()
    subject = str(elements.get("subject") or "").strip()
    contact = elements.get("contact") or {}
    raw = str(body or "").strip()
    title = f"{agency}关于{subject}的{doc_type}" if agency and subject else ""
    contact_block = (
        f"联系人：{contact.get('name', '')}　联系电话：{contact.get('phone', '')}"
        if contact
        else ""
    )

    notice = doc_type == "通知"
    from scenarios.s2_grounding import basis_evidence, grounding_issues, needs_unspecified_basis, operative_text
    values = list(dict.fromkeys(elements.get("basis") or []))
    if not values and needs_unspecified_basis(input_data):
        # A later manual edit can supply a named citation from newly attached materials
        # without rewriting the original element sheet or any former revision.
        for lead in re.finditer(r"(?:根据|依据|按照|依照)\s*(《[^。；，,\n]{1,250})", operative_text(raw)):
            values.extend(match[0] for match in _NOTICE_BASIS.finditer(lead[1]) if match[0] not in values)
    evidence = [basis_evidence(value, input_data.get("references") or []) for value in values]
    if not values and (needs_unspecified_basis(input_data) or "依据待补" in raw or re.search(r"(?:依据|根据)有关规定",raw)):
        evidence.append({"citation": "", "status": "missing", "doc_id": "", "quote": ""})
    bases = [(value, e["citation"], e["status"] == "verified") for value, e in zip(values, evidence)]
    heading, core = _notice_body_parts(raw, recipient)
    missing_citations = [citation for value, citation, supported in bases
                         if supported and not _notice_cites(operative_text(core), value, citation)]
    body_for_draft, training_issues = _notice_training(core, input_data, assemble) if notice else (core, [])
    if heading.startswith("#") and not _title_like(heading.splitlines()[0].lstrip("# ").strip()):
        missing_citations = []
    if assemble and missing_citations:
        lead = {"通知": "现将有关事项通知如下", "请示": "现就有关事项请示如下", "报告": "现将有关情况报告如下"}[doc_type]
        body_for_draft = "根据" + "、".join(dict.fromkeys(missing_citations)) + "，" + lead + "。\n\n" + body_for_draft

    if assemble and heading:
        draft = heading + "\n\n" + body_for_draft if body_for_draft != core else raw
    elif assemble:
        parts = [title, "", f"{recipient}：", "", body_for_draft]
        if contact_block:
            parts += ["", contact_block]
        parts += ["", agency, date_cn]
        draft = "\n".join(parts).strip()
    else:
        draft = raw

    structure = format_structure(draft)
    model_structure = format_structure(raw)
    contact_in = bool(contact_block) and contact_block in draft

    table: list[dict[str, Any]] = []
    for name in ("issuing_agency", "main_recipient", "subject", "basis", "deadline"):
        value = elements.get(name)
        if name == "basis":
            for item, citation, supported in bases:
                table.append({"name": name, "value": item,
                              "in_text": supported and _notice_cites(operative_text(body_for_draft), item, citation)})
            continue
        if isinstance(value, list):
            value = "；".join(str(item) for item in value)
        if value is None or str(value).strip() == "":
            continue
        table.append(
            {"name": name, "value": str(value), "in_text": str(value) in draft}
        )
    if contact_block:
        table.append(
            {"name": "contact", "value": contact_block, "in_text": contact_in}
        )

    missing = [row["name"] for row in table if row["name"] != "contact" and not row["in_text"]]
    issues: list[dict[str, Any]] = []
    issues.extend(grounding_issues(body_for_draft if assemble else core, input_data))
    issues.extend(_notice_duty_issues(core, input_data))
    for clause in training_issues:
        issues.append({"code": "other", "field": "training",
                       "message": f"请核实材料是否授权该培训交办：{clause[:180]}"})
    for citation in _notice_extra_citations(operative_text(core), input_data):
        issues.append({"code": "citation_doc_unknown", "field": "basis",
                       "message": f"依据待补：正文引用 {citation[:180]}，缺少同一有效来源"})
    if "依据待补" in raw and values and all(e["status"] == "verified" for e in evidence):
        issues.append({"code":"missing_element","field":"basis","message":"正文仍标有依据待补，请核对并编辑本版后送审"})
    for index, item in enumerate(evidence):
        if item["status"] != "verified":
            reason = {"missing":"未找到同材料有效文件或条款", "revoked":"材料明确提示废止或不适用",
                      "style_only":"所指材料仅供体例参考"}[item["status"]]
            issues.append({"code":"citation_doc_unknown", "field":"basis",
                           "message":f"依据待补：{item['citation'] or '任务要求列明依据'}；{reason}"})
        elif not any(row["in_text"] for row in table if row["name"] == "basis" and
                     row["value"] == values[index]):
            item["status"] = "not_cited"
    for deadline in _unsupported_s2_deadlines(core if notice else raw, input_data):
        issues.append({"code": "other", "field": "deadline",
                       "message": f"正文期限 {deadline} 在任务期限及参考材料中无据"})
    if not structure["ok"]:
        issues.append(
            {
                "code": "format_invalid",
                "message": "标题/主送/成文日期/落款四项未全部通过确定性格式检查",
                "field": "format",
            }
        )
    if not contact_in:
        issues.append(
            {
                "code": "missing_contact_block",
                "message": "缺少标准联系方式块（联系人/联系电话）",
                "field": "contact",
            }
        )
    for name in missing:
        issues.append(
            {
                "code": "missing_element",
                "message": f"要素 {name} 未出现在正文中",
                "field": name,
            }
        )

    repairs: list[str] = []
    if assemble and not model_structure["ok"]:
        repairs = ["title", "main_recipient", "contact", "sign", "date"]
    format_check = {
        "ok": structure["ok"],
        "detail": structure["detail"],
        "model_ok": model_structure["ok"],
        "repairs": repairs,
    }
    validation = {
        "ok": not issues,
        "issues": issues,
    }
    return {
        "draft_md": draft,
        "doc_type": doc_type,
        "elements_table": table,
        "basis_evidence": evidence,
        "format_check": format_check,
        "assembly": {
            "assembled": bool(assemble),
            "notes": (
                ["结构块由要素表装配：标题/主送/联系方式/落款/成文日期"]
                if assemble
                else ["未装配：仅模型原文，结构/联系方式缺失由审核人拦截"]
            ),
            "date_cn": date_cn if assemble else "",
        },
        "model_raw": model_raw,
        "request_id": request_id,
        "validation": validation,
    }


# ---------------------------------------------------------------------------
# S3：一致性
# ---------------------------------------------------------------------------
def _minutes_md(
    input_data: dict[str, Any],
    topics: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    attendees: list[str],
) -> str:
    lines = [
        f"# {str(input_data.get('meeting_title') or '会议纪要')}",
        "",
        f"会议时间：{input_data.get('meeting_time') or ''}",
    ]
    if input_data.get("meeting_place"):
        lines.append(f"会议地点：{input_data['meeting_place']}")
    if input_data.get("host"):
        lines.append(f"主持人：{input_data['host']}")
    lines.append(f"参会人员：{'、'.join(attendees)}")
    lines += ["", "一、议题"]
    if topics:
        for index, topic in enumerate(topics, 1):
            lines.append(f"{index}. {topic.get('text', '')}")
    else:
        lines.append("（记录中未单列议题）")
    lines += ["", "二、决议"]
    if decisions:
        for index, decision in enumerate(decisions, 1):
            lines.append(f"{index}. {decision.get('text', '')}")
    else:
        lines.append("（记录中未形成明确决议）")
    lines += ["", "三、待办事项"]
    if actions:
        for index, action in enumerate(actions, 1):
            deadline = action.get("deadline", "")
            when = "期限待定" if deadline == "待定" else f"{deadline} 前完成"
            lines.append(
                f"{index}. {action.get('owner', '')}：{action.get('task', '')}，"
                f"{when}。"
            )
    else:
        lines.append("（记录中未形成明确待办）")
    return "\n".join(lines).strip()


def _text_items(value: Any) -> list[dict[str, Any]]:
    """模型可能把 {text: ...} 写成纯字符串；统一成对象并丢掉空项。"""
    items: list[dict[str, Any]] = []
    for raw in value or []:
        if isinstance(raw, str):
            text = raw.strip()
            if text:
                items.append({"text": text})
        elif isinstance(raw, dict):
            text = str(raw.get("text") or "").strip()
            if text:
                items.append({"text": text})
    return items


def _action_items(value: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for raw in value or []:
        if isinstance(raw, dict):
            items.append(raw)
        elif isinstance(raw, str):
            items.append({"task": raw.strip(), "owner": "", "deadline": ""})
    return items


def _minutes_deadline_supported(day: date, data: dict[str, Any]) -> bool:
    """检查日期是否与截止/交付表达相连；会议召开日期本身不构成期限。"""
    transcript = str(data.get("transcript") or "")
    if not transcript:
        return True  # 旧的局部校验调用；产品输入本身要求非空会议记录
    year, month, num = day.year, day.month, day.day
    dates = [re.escape(day.isoformat()), rf"{year}年0?{month}月0?{num}[日号]"]
    meeting_time = str(data.get("meeting_time") or "")
    if meeting_time.startswith(str(year)):
        dates.append(rf"(?<![年\d])0?{month}月0?{num}[日号]")
        if num == monthrange(year, month)[1]:
            dates.append(rf"(?<![年\d])0?{month}月(?:底|末)")
            if re.match(rf"{year}(?:年|-)0?{month}(?:月|-)", meeting_time):
                dates.append(r"(?<![\d年月])月(?:底|末)")
    date_text = "(?:" + "|".join(dates) + ")"
    after = rf"{date_text}\s*(?:以?前|之前|为限|截止)"
    before = rf"(?:最迟(?:于)?|(?:完成|报送|提交)?(?:期限|截止日期|截止时间)(?:为|至|到|是|[：:])?)\s*{date_text}"
    deliver = rf"(?:请|须|应当|要求|负责|牵头)[^。；\n]{{0,60}}{date_text}\s*(?:完成|提交|报送|办结|反馈|上报)"
    return bool(re.search(f"{after}|{before}|{deliver}", transcript))


def validate_s3(
    input_data: dict[str, Any],
    parsed: dict[str, Any],
    *,
    model_raw: str,
    request_id: str,
) -> dict[str, Any]:
    input_attendees = [str(a.get("name")) for a in input_data.get("attendees") or []]
    attendees = [str(name) for name in (parsed.get("attendees") or [])]
    topics = _text_items(parsed.get("topics"))
    decisions = _text_items(parsed.get("decisions"))
    actions = _action_items(parsed.get("action_items"))

    violations: list[dict[str, str]] = []
    if attendees != input_attendees:
        violations.append(
            {
                "code": "attendee_mismatch",
                "detail": f"模型参会人 {attendees} 与输入 {input_attendees} 不一致",
            }
        )
    for action in actions:
        owner = str(action.get("owner") or "").strip()
        deadline = str(action.get("deadline") or "").strip()
        task = str(action.get("task") or "").strip()
        if owner not in input_attendees:
            violations.append(
                {
                    "code": "owner_not_attendee",
                    "detail": f"责任人 {owner!r} 不在参会名单",
                }
            )
        if not task:
            violations.append(
                {"code": "empty_action_task", "detail": "存在空事项的待办"}
            )
        try:
            valid_deadline = deadline == "待定" or (
                bool(_DATE_RE.fullmatch(deadline)) and bool(date.fromisoformat(deadline))
            )
        except ValueError:
            valid_deadline = False
        if not valid_deadline:
            violations.append(
                {
                    "code": "deadline_unparsable",
                    "detail": f"期限 {deadline!r} 不是 YYYY-MM-DD 或“待定”",
                }
            )
        elif deadline != "待定" and not _minutes_deadline_supported(date.fromisoformat(deadline), input_data):
            violations.append({"code": "deadline_not_supported",
                               "detail": f"事项“{task[:55]}”的期限 {deadline} 缺乏截止或交付原文，请改为待定后人工核对。"})
    consistency = {"ok": not violations, "violations": violations}

    issue_map = {
        "attendee_mismatch": ("other", "attendees"),
        "owner_not_attendee": ("owner_not_attendee", "action_items"),
        "empty_action_task": ("missing_element", "action_items"),
        "deadline_unparsable": ("deadline_unparsable", "action_items"),
        "deadline_not_supported": ("other", "action_items"),
    }
    issues = [
        {
            "code": issue_map.get(item["code"], ("other", "consistency"))[0],
            "message": item["detail"],
            "field": issue_map.get(item["code"], ("other", "consistency"))[1],
        }
        for item in violations
    ]
    validation = {"ok": consistency["ok"], "issues": issues}
    minutes_md = _minutes_md(
        input_data, topics, decisions, actions, input_attendees
    )
    return {
        "minutes_md": minutes_md,
        "topics": topics,
        "decisions": decisions,
        "action_items": actions,
        "attendees": attendees,
        "consistency": consistency,
        "model_raw": model_raw,
        "request_id": request_id,
        "validation": validation,
    }


__all__ = [
    "ValidatorError",
    "business_markdown",
    "check_citations",
    "coverage",
    "deadline_hit",
    "format_detail",
    "format_structure",
    "norm",
    "validate_s1",
    "validate_s2",
    "validate_s3",
]
