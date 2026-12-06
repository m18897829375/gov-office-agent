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
import re
from typing import Any

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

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
    if _NOT_RECEIVER_RE.search(line):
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
def check_citations(
    documents: list[dict[str, Any]], citations: list[dict[str, Any]]
) -> dict[str, Any]:
    """逐条核验 doc_id/article/quote；quote 只在指定文档中按空白归一化后子串匹配。"""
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
        article_found = bool(doc and article and norm(article) in norm(doc_text))
        quote_found = bool(doc and quote and norm(quote) in norm(doc_text))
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
                    "message": f"第 {index + 1} 条引用的 quote 未在指定文档逐字命中",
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
        answer_md = f"{_ANSWER_HEADING}\n\n{answer or '资料中没有相关规定。'}"
        validation = {"ok": not citations, "issues": issues}
    else:
        check = check_citations(documents, citations)
        issues = _s1_issues(check, citations, documents)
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
        validation = {"ok": bool(answer) and check["ok"], "issues": issues}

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

    if assemble:
        parts = [title, "", f"{recipient}：", "", raw]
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
        "ok": bool(structure["ok"] and contact_in and not missing),
        "issues": issues,
    }
    return {
        "draft_md": draft,
        "doc_type": doc_type,
        "elements_table": table,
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
            lines.append(
                f"{index}. {action.get('owner', '')}：{action.get('task', '')}，"
                f"{action.get('deadline', '')} 前完成。"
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
    if not decisions:
        violations.append(
            {"code": "missing_decisions", "detail": "记录中无决议输出"}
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
        if deadline != "待定" and not _DATE_RE.match(deadline):
            violations.append(
                {
                    "code": "deadline_unparsable",
                    "detail": f"期限 {deadline!r} 不是 YYYY-MM-DD 或“待定”",
                }
            )
    consistency = {"ok": not violations, "violations": violations}

    issue_map = {
        "attendee_mismatch": ("other", "attendees"),
        "missing_decisions": ("missing_element", "decisions"),
        "owner_not_attendee": ("owner_not_attendee", "action_items"),
        "empty_action_task": ("missing_element", "action_items"),
        "deadline_unparsable": ("deadline_unparsable", "action_items"),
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
