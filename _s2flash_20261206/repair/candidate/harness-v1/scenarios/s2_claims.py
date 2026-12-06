"""Check evidence for completed acts and distinct follow-up assignments."""
import re

from scenarios.s2_grounding import basis_evidence, style_only

_SENTENCE = re.compile(r"[。；;\n]")
_CLAUSE = re.compile(r"[，,]")
_NUMBER = re.compile(r"^(?:[一二三四五六七八九十]+、|第[一二三四五六七八九十0-9]+条\s*)")
_COMPLETED = re.compile(r"(?:已经?|业已)[^，,。；;]{0,26}?(?:报告|上报|报送|确认|归档)|(?:报告|上报|报送|确认|归档)(?:完毕|完成|了)")
_REQUEST = re.compile(r"(?:请|须|应当|负责|要求)[^，。；]{0,36}确认|(?:开展|组织|进行|安排|完成)自查")
_SCOPE = re.compile(r"仅限|除非|例外|前提|但|若|如果|如有|如需|否则|条件|情况下|以便|去年|此前|例如|未发现|并非|未经|不得|禁止|无需|不要求|不必|不能|后[，,]|时[，,]")

def _statements(text):
    return [_NUMBER.sub("", s.strip()) for s in _SENTENCE.split(text) if s.strip()]

def claim_issues(body, data):
    bases = (data.get("elements") or {}).get("basis") or []
    refs = [ref for ref in data.get("references") or [] if not style_only(ref)
            and not re.search(r"不作为本事项依据|仅供登记体例", ref["text"])
            and any(basis_evidence(value, [ref])["status"] == "verified" for value in bases)]
    statements = {s for ref in refs for s in _statements(ref["text"])}
    # Never detach an assertion from its source condition, negation or exception.
    unconditional = {clause.strip() for s in statements if not _SCOPE.search(s)
                     for clause in _CLAUSE.split(s)}
    issues = []
    for statement in _statements(body):
        if statement in statements:
            continue
        for raw in _CLAUSE.split(statement):
            clause = raw.strip()
            if not (_COMPLETED.search(clause) or _REQUEST.search(clause)):
                continue
            if clause in unconditional and not _SCOPE.search(statement):
                continue
            issues.append({"field":"事实或交办","code":"other",
                           "message":"请核实办理状态或附加交办的原文依据："+clause[:120]})
    return issues
