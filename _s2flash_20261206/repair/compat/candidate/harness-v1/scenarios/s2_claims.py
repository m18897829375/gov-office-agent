"""Require evidence for asserted dispositions and additional review assignments."""
import re

from scenarios.s2_grounding import basis_evidence, style_only

_SENTENCE = re.compile(r"[。；;\n]")
_CLAUSE = re.compile(r"[，,]")
_NUMBER = re.compile(r"^(?:[一二三四五六七八九十]+、|第[一二三四五六七八九十0-9]+条\s*)")
# In 完成归档清点, 归档 modifies 清点. An actual assertion such as 已归档
# or 已完成归档 still requires evidence, even in a historical statement.
_ACT = (
    r"(?:报告|上报|报送|确认|复核|(?!(?<=完成)归档清点(?=(?:工作)?(?:$|以及|和|与|及|、)))归档)"
    r"(?!单|表|书|稿|目录|样本|模板|材料)"
)
_COMPLETED = re.compile(rf"(?:已经?|业已)[^，,。；;]{{0,26}}?{_ACT}|{_ACT}(?:完毕|完成|了)")
_REQUEST = re.compile(r"(?:请|须|应当|负责|要求)[^，。；]{0,36}确认(?!单|表|书|稿|目录|样本|模板|材料)|(?:开展|组织|进行|安排|完成)自查")
_DISPOSITION = re.compile(r"(?:办公室|值班室|工作组|部门|单位|岗位|组|岗|局|科)(?:对[^，,。；]{1,20})?(?:予以|负责)(?:确认|复核)(?!单|表|书)")
_RETENTION = re.compile(r"(?:由|交由)[^，,。；]{1,22}(?:登记)?留存(?!单|表)|(?:岗|室|组|科)(?:负责|应当|须)(?:登记)?留存")
_NO_CHANGE = re.compile(r"(?:未(?:曾)?(?:出现|发生|发现)|没有(?:出现|发生|发现))(?:任何)?(?:变更|变动)(?:事项|情况)?")
_MONITOR = re.compile(r"(?:请|须|要求|负责|应当)[^，,。；]{0,25}(?:掌握|跟踪)(?:办理|工作)进度")
_RECORD_PAIR = re.compile(r"(?:本次)?办理记录[、和与](?:本次)?核对均由(?P<actor>[一-龥]{2,24})办理$")
_RECORD_AUTHOR = re.compile(r"(?:请|由|责成|负责|应当|须)[^，。；]{0,30}(?:撰写|编写|填写|编制)(?:本次)?办理记录")

def _same_record_duties(clause, source):
    pair = _RECORD_PAIR.fullmatch(clause)
    if not pair:
        return False
    actor = pair["actor"]
    return all(any(item in source for item in (f"本次{task}由{actor}办理", f"{task}由{actor}办理"))
               for task in ("办理记录", "核对"))


_SUGGESTION = re.compile(r"^(?:建议|可考虑|拟建议)[^，。；]{0,30}(?:予以|开展|进行)?(?:确认|复核)$")
_SCOPE = re.compile(r"仅限|除非|例外|前提|但|若|如果|如有|如无|如需|否则|条件|情况下|以便|去年|此前|例如|未发现|并非|未经|不得|禁止|无需|不要求|不必|不能|后[，,]|时[，,]")
_INVALID = re.compile(r"仅供(?:登记)?体例|仅供参考|格式参考|不作为本事项依据|历史样稿|历史资料|往年记录|上年度办理记录|其他事项办理记录|(?:本(?:记录|文件|材料|办法)|状态[：:])(?:已)?(?:废止|失效|撤销|作废)")
_RECORD = re.compile(r"^(?:本次|本事项|本项任务|本轮)(?:事项)?(?:办理|工作|核验)(?:情况)?记录$")
# A scope heading or trailing qualification can cover more than its own sentence.
_SCOPE_NOTE = re.compile(r"^(?:以下|下列|上述|以上|前述).{0,20}(?:仅限|仅在|除外|假设|示例|历史|其他事项)|^(?:仅限|仅在|假设|历史示例|其他事项)[^，,]{0,20}$")
_SUBJECT = re.compile(r"(?:^|[。；;\n])\s*(?:事项(?:名称)?|办理事项|任务名称)[：:]\s*([^。；;\n]+)")
_POLARITY = re.compile(r"尚未|未曾|并未|没有|已经|业已|已|未")

def _statements(text):
    return [_NUMBER.sub("", s.strip()) for s in _SENTENCE.split(text) if s.strip()]

def _applicable(ref, elements):
    text = ref["text"]
    if style_only(ref) or _INVALID.search(ref["title"] + "。" + text):
        return False
    if any(name.strip() != elements.get("subject") for name in _SUBJECT.findall(text)):
        return False
    return bool(_RECORD.fullmatch(ref["title"].strip()) or any(
        basis_evidence(value, [ref])["status"] == "verified"
        for value in elements.get("basis") or []))

def _assertion_key(clause):
    """Match explicit opposite polarities on the same actor, action and object."""
    hit = _POLARITY.search(clause)
    if hit is None:
        return None
    return (clause[:hit.start()] + clause[hit.end():],hit[0] in ("已","已经","业已"))

def claim_issues(body, data):
    elements = data.get("elements") or {}
    statements = set()
    for ref in data.get("references") or []:
        if not _applicable(ref, elements):
            continue
        record = _statements(ref["text"])
        if not any(_SCOPE_NOTE.search(s) for s in record):
            statements.update(record)
    unconditional = {clause.strip() for s in statements if not _SCOPE.search(s)
                     for clause in _CLAUSE.split(s)}
    polarities = {_assertion_key(c) for c in unconditional}
    issues = []
    for statement in _statements(body):
        for raw in _CLAUSE.split(statement):
            clause = raw.strip()
            if not (_COMPLETED.search(clause) or _REQUEST.search(clause) or _DISPOSITION.search(clause)
                    or _RETENTION.search(clause) or _NO_CHANGE.search(clause) or _MONITOR.search(clause)
                    or _RECORD_AUTHOR.search(clause) or _RECORD_PAIR.search(clause)):
                continue
            if _SUGGESTION.fullmatch(clause) and not (_COMPLETED.search(clause) or _REQUEST.search(clause)):
                continue
            key = _assertion_key(clause)
            conflict = key and (key[0],not key[1]) in polarities
            if not conflict and (statement in statements or
                    ((clause in unconditional or _same_record_duties(clause, unconditional))
                     and not _SCOPE.search(statement))):
                continue
            issues.append({"field":"事实或交办","code":"other",
                           "message":"请核实办理状态或附加交办的原文依据："+clause[:120]})
    return issues

