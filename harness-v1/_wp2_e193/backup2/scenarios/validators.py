"""C5 确定性校验：只读复用 `workspace/eval-v1/scripts/score.py` 的确定性函数。

- 通过 importlib 从 `GOV_EVAL_V1_DIR`（默认 `C:/Users/ASUS/Desktop/workspace/eval-v1`）加载
  `score.py`；加载时 `sys.dont_write_bytecode=True`，不在 eval-v1 里写 `__pycache__`；
- 复用：`det_policy` / `det_draft` / `det_minutes` / `deadline_hit` / `coverage` / `norm`；
- 额外实现场景门禁（eval-v1 没有输出契约里的这些函数）：
  - S1：引用逐字核验（doc/article/quote）；
  - S2：结构/要素/联系方式/格式校验；
  - S3：参会人/责任人/期限/决议一致性。
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_EVAL_V1_DIR = Path(r"C:\Users\ASUS\Desktop\workspace\eval-v1")
EVAL_V1_DIR = Path(os.environ.get("GOV_EVAL_V1_DIR") or DEFAULT_EVAL_V1_DIR)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: S1 产物正文的一级标题（`draft.md` / `final.md` 首行必须是 markdown 标题）
_ANSWER_HEADING = "# 政策法规问答"


class ValidatorError(RuntimeError):
    """eval-v1 不可用或校验输入非法。"""


_EVAL_MODULE: Any = None


def eval_v1() -> Any:
    """懒加载 eval-v1 的 score.py（只读；无 __pycache__ 写入）。"""
    global _EVAL_MODULE
    if _EVAL_MODULE is not None:
        return _EVAL_MODULE
    path = EVAL_V1_DIR / "scripts" / "score.py"
    if not path.is_file():
        raise ValidatorError(
            f"eval-v1 score.py not found: {path}; set GOV_EVAL_V1_DIR"
        )
    spec = importlib.util.spec_from_file_location("gov_eval_v1_score_readonly", path)
    if spec is None or spec.loader is None:
        raise ValidatorError(f"cannot load eval-v1 score.py: {path}")
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    _EVAL_MODULE = module
    return module


def norm(text: Any) -> str:
    return eval_v1().norm(text)


def coverage(needle: str, haystack: str) -> float:
    return eval_v1().coverage(needle, haystack)


def deadline_hit(deadline: str, out: str) -> bool:
    return eval_v1().deadline_hit(deadline, out)


def det_policy(task: dict[str, Any], gold: dict[str, Any], out: str) -> dict[str, Any]:
    return eval_v1().det_policy(task, gold, out)


def det_draft(task: dict[str, Any], gold: dict[str, Any], out: str) -> dict[str, Any]:
    return eval_v1().det_draft(task, gold, out)


def det_minutes(task: dict[str, Any], gold: dict[str, Any], out: str) -> dict[str, Any]:
    return eval_v1().det_minutes(task, gold, out)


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
    detail = det_draft({}, {"key_points": [], "forbidden_claims": []}, text)
    return {"ok": bool(detail["format_ok"]), "detail": detail["format_detail"]}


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
    "DEFAULT_EVAL_V1_DIR",
    "EVAL_V1_DIR",
    "ValidatorError",
    "business_markdown",
    "check_citations",
    "coverage",
    "deadline_hit",
    "det_draft",
    "det_minutes",
    "det_policy",
    "eval_v1",
    "format_structure",
    "norm",
    "validate_s1",
    "validate_s2",
    "validate_s3",
]
