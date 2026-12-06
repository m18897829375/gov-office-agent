"""Deterministic S2 evidence checks for operative citations and bounded assignments."""
import re


CITATION = re.compile(r"《([^《》\n]+)》(第[一二三四五六七八九十百千万零〇0-9]+条)?")
_REVOKED = r"已(?:经)?(?:废止|失效|作废)|不再适用|停止执行"
_NEGATIVE = re.compile(r"无需|无须|不用|不必|不得|不要求|不安排|未安排|不开展|不设|禁止|取消")
_CONTEXT = re.compile(r"曾经|此前|去年|往年|已经|已完成|如需|如果|如有|若需|假设|举例|仅作示例|拟请|拟开展|提请批准|申请批准")


def title_of(ref):
    return re.sub(r"(?:[（(]节选[）)]|\.(?:md|txt))$", "", ref["title"].strip()).strip("《》")


def style_only(ref):
    if re.search(r"仅供参考|体例参考|格式参考|参考样稿|(?:格式|公文)模板|范文", ref["title"]):
        return True
    return bool(re.search(r"(?:^|[。；\n])\s*(?:(?:本(?:文|件|材料|示例|范文)|此(?:文|件|材料))\s*)?"
                          r"(?:仅供|仅作|仅为|只作|只供)(?:行文|公文)?(?:体例|格式|写法|样式)?参考",
                          ref["text"]))


def basis_evidence(value, refs):
    match = CITATION.fullmatch(value.strip())
    title, article = match.groups() if match else (value.strip(), "")
    citation = f"《{title}》{article or ''}"
    name = re.escape(f"《{title}》")
    evidence = {"citation": citation, "status": "missing", "doc_id": "", "quote": ""}
    rejected = None
    evidence["kind"] = "none"
    for ref in refs:
        text = ref["text"]
        own = title_of(ref) == title
        if style_only(ref):
            if own or f"《{title}》" in text:
                rejected = dict(evidence, status="style_only", doc_id=ref["doc_id"], quote=ref["title"])
            continue
        revoked = re.search(rf"(?:不再依据|不得依据|不适用|废止)\s*{name}|{name}\s*(?:{_REVOKED}|不适用)", text)
        if not revoked and own:
            revoked = re.search(rf"(?:本(?:文|办法|规定|通知|文件|意见)|状态[：:])\s*(?:{_REVOKED})", text)
        if revoked and not re.search(r"旧版|曾经|原先|假设|误称|例如|并非|不是", text[max(0,revoked.start()-8):revoked.start()]):
            return dict(evidence, kind="status_statement", status="revoked", doc_id=ref["doc_id"], quote=revoked[0])
        if own:
            hit = re.search(rf"(?:^|[。；\n]\s*)({re.escape(article)}(?=[\s　：:、]|$)[^。；\n]*)", text) if article else None
            if not article or hit:
                evidence = dict(evidence, kind="source_article" if hit else "source_title", status="verified", doc_id=ref["doc_id"], quote=hit[1] if hit else ref["title"])
        elif evidence["status"] != "verified":
            hit = re.search(rf"(?:根据|依据|按照|依照|按)\s*{re.escape(citation)}(?=[，、。；\s]|规定|要求)", text)
            if hit and not re.search(r"不得|不能|不可|不再|未曾|并非", text[max(0, hit.start()-4):hit.start()]):
                evidence = dict(evidence, kind="explicit_reference", status="verified", doc_id=ref["doc_id"], quote=hit[0])
    return evidence if evidence["status"] == "verified" else rejected or evidence


def needs_unspecified_basis(data):
    elements = data.get("elements") or {}
    if elements.get("basis_required") is True:
        return True
    task = [elements.get("subject", "")]
    for ref in data.get("references") or []:
        if re.search(r"任务|交办|联系单|委托", ref["title"]):
            task.append(ref["text"])
    return any(not _NEGATIVE.search(s) and re.search(r"(?:必须|须|需|要求|请)(?:在正文中?|逐条|明确|列明|注明|写明|提供|援引|引用){1,4}(?:政策|文件|条款|办理)?依据", s) for text in task for s in re.split(r"[。；，\n]", text))


def operative_text(body):
    # A salutation/title or a list of reading materials is not a substantive citation.
    lines = []
    for line in body.splitlines():
        if re.match(r"\s*(?:附件|参考书目|参考资料|联系人|联系电话)[：:]|\s*#|\s*依据待补", line):
            continue
        lines.extend(c for c in re.split(r"[。；;\n]",line) if not re.search(
            r"仅供参考|仅作参考|供阅读|仅供阅读|不再依据|不得依据|已废止|未依据|并非依据", c))
    return "\n".join(lines)


_ACTIONS = {
    "督促": r"督促|督办", "巡查": r"巡查|巡检", "建账": r"建立[^，。；\n]{0,8}台账|登记造册",
    "采购": r"采购|购置", "处罚": r"处罚|罚款", "检查": r"组织检查|开展检查|专项检查",
    "宣传": r"开展宣传|进行宣传|张贴宣传", "培训": r"组织培训|开展培训",
}
_MUST = re.compile(r"请(?!示|求批准|求审议)|应当|应该|应(?!用|急|对)|须(?!知)|必须|务必|负责|要求|结合日常|一律|均要|统一|安排|决定")
_ACTOR = re.compile(r"(?:由|请|要求|责成|交由|委托)([一-龥]{1,14}?(?:办公室|工作组|联络组|管理组|村委会|学校|企业|服务站|窗口|局|科|组|办))(?=应|须|负责|开展|组织|督|巡|建|检|采|统|在|向|对|于)")
_SCOPE = re.compile(r"全县(?:各)?(?:学校|企业|单位|部门|社区|乡镇)|所有(?:学校|企业|单位|部门)|全体(?:师生|干部|人员)|各(?:学校|企业|社区|乡镇)")
# Only a directly attributed exemption is in scope. A legal-basis introduction
# does not assign every following sentence to that article.
_ARTICLE_LABEL = r"第[一二三四五六七八九十百千万零〇0-9]+条"
_ATTRIBUTION = re.compile(
    rf"(?:(?:按照|根据|依据|依照)\s*《(?P<title>[^《》\n]+)》(?P<article>{_ARTICLE_LABEL})(?:的?规定)?"
    rf"|《(?P<named>[^《》\n]+)》(?P<label>{_ARTICLE_LABEL})(?:明确)?规定)"
    r"[：:，,]\s*(?P<claim>[^。；;\n]+)")
_ARTICLE_MARK = re.compile(rf"(?:^|(?<=[。；;\n]))[ \t　]*(?P<label>{_ARTICLE_LABEL})(?=[ \t　：:、]|$)")
_RECORD_MARK = re.compile(r"(?:^|(?<=[。；;\n]))[ \t　]*(?:本次|本事项|此次)(?:办理记录|事项说明|任务说明|工作记录|办理说明)(?=[。：:\s]|$)")
_WAIVER = re.compile(r"^(?:本事项|本次|此次)?(?:无需|无须|不需|不必|不要求|不设|不作|不纳入|免予|免报)")
_QUALIFIED = re.compile(r"仅限|仅在|如无|如有|如果|若|除非|除外|例外|但|前提|情况下|条件下|时[，,]|后[，,]")

def _waiver_key(clause):
    text = re.sub(r"^(?:本事项|本次|此次)", "", clause.strip())
    return re.sub(r"^(?:无需|无须|不需|不必|不要求)(?=每|按)", "无需", text)

def _article_waivers(ref, label):
    text = ref["text"]
    markers = list(_ARTICLE_MARK.finditer(text))
    hits = [i for i, mark in enumerate(markers) if mark["label"] == label]
    if len(hits) != 1:
        return set()
    i = hits[0]
    end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
    article = _RECORD_MARK.split(text[markers[i].end():end].lstrip(" 　：:、"), maxsplit=1)[0]
    terms = set()
    for sentence in re.split(r"[。；;\n]", article):
        if not _QUALIFIED.search(sentence):
            terms.update(_waiver_key(c) for c in re.split(r"[，,]", sentence) if _WAIVER.match(c.strip()))
    return terms

def _article_attribution_issues(body, refs):
    issues = []
    for match in _ATTRIBUTION.finditer(body):
        clauses = [_waiver_key(c) for c in re.split(r"[，,]", match["claim"])]
        if not clauses or not _WAIVER.match(clauses[0]):
            continue
        title, label = match["title"] or match["named"], match["article"] or match["label"]
        sources = [ref for ref in refs if title_of(ref) == title and not style_only(ref)
                   and basis_evidence(f"《{title}》{label}", [ref])["status"] == "verified"]
        # Conflicting duplicate copies cannot supply an unambiguous article.
        terms = set.intersection(*[_article_waivers(ref, label) for ref in sources]) if sources else set()
        for clause in clauses:
            if not _WAIVER.match(clause):
                break
            if clause not in terms:
                issues.append({"code":"other","field":"basis",
                               "message":f"请核对《{title}》{label}是否直接载明：{clause[:100]}"})
    return issues


def grounding_issues(body, data):
    elements = data.get("elements") or {}
    refs = [r for r in data.get("references", []) if not style_only(r)]
    source = [elements.get("subject", ""), elements.get("main_recipient", ""), *(r["text"] for r in refs)]
    statements = [c for s in source for c in re.split(r"[。；;，,\n]", s) if not _CONTEXT.search(c)]
    clauses = [c for c in statements if not _NEGATIVE.search(c)]
    exclusions = [c for c in statements if _NEGATIVE.search(c)]
    issues = _article_attribution_issues(body, refs)
    def issue(field, note):
        item = {"field": field, "code": "other", "message": note[:300]}
        if item not in issues:
            issues.append(item)
    for sentence in re.split(r"[。；;\n]", body):
        if not _MUST.search(sentence):
            continue
        for clause in re.split(r"[，,]", sentence):
            if _NEGATIVE.search(clause) or _CONTEXT.search(clause):
                continue
            for label, action in _ACTIONS.items():
                if not re.search(action, clause):
                    continue
                actors = [*_ACTOR.findall(clause), *_SCOPE.findall(clause)]
                supporting = [c for c in clauses if re.search(action, c) and (
                    _MUST.search(c) or c == elements.get("subject") or "工作事项" in c)]
                conflicting = [c for c in exclusions if re.search(action, c) and not (
                    actors and _ACTOR.search(c) and not any(actor in c for actor in actors))]
                if supporting and conflicting:
                    issue("assignment", f"{label}交办在材料中存在矛盾，请人工核对：{supporting[0]}；{conflicting[0]}")
                elif not supporting:
                    issue("assignment", f"新增{label}交办，未找到对应任务原文：{clause.strip()}")
                elif actors and not any(all(actor in c or
                        (actor in elements.get("main_recipient","") and not _ACTOR.search(c)) for actor in actors)
                        for c in supporting):
                    issue("assignment", f"{label}的主体或范围与交办原文不符：{clause.strip()}；材料：{supporting[0]}")
            for scope in _SCOPE.findall(clause):
                if not any(scope in c for c in clauses):
                    issue("assignment", f"交办范围“{scope}”与主送或材料未对齐：{clause.strip()}")
            for modifier in re.findall(r"(?:使用|用|采用)([\u4e00-\u9fff]{1,5}(?:材料|材质))", clause):
                if not any(modifier in c for c in clauses):
                    issue("assignment", f"附加材质要求“{modifier}”缺少材料依据：{clause.strip()}")
    for ref in refs:
        # Only an unambiguous location + action explicitly directed by the task is required.
        for match in re.finditer(r"(?:请|须|务必|工作事项[：:])[^。；\n]{0,24}?在(窗口|大厅|站点|入口)(展示|张贴|公布|公示)([^。；\n]{2,42})", ref["text"]):
            place, action, item = match.groups()
            if not any(place in c and action in c and not _NEGATIVE.search(c) for c in re.split(r"[。；\n]", body)):
                issue("required_action", f"缺少材料明确交办的动作：{ref['doc_id']}「在{place}{action}{item}」")
    return issues
