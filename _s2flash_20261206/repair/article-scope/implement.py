from pathlib import Path
p=Path(__file__).resolve().parent/'candidate/harness-v1/scenarios/s2_grounding.py'
s=p.read_text('utf8')
start=s.index('def grounding_issues(')
s=s[:start]+'''# Only a directly attributed exemption is in scope. A legal-basis introduction
# does not assign every following sentence to that article.
_ARTICLE_LABEL = r"第[一二三四五六七八九十百千万零〇0-9]+条"
_ATTRIBUTION = re.compile(
    rf"(?:(?:按照|根据|依据|依照)\\s*《(?P<title>[^《》\\n]+)》(?P<article>{_ARTICLE_LABEL})(?:的?规定)?"
    rf"|《(?P<named>[^《》\\n]+)》(?P<label>{_ARTICLE_LABEL})(?:明确)?规定)"
    r"[：:，,]\\s*(?P<claim>[^。；;\\n]+)")
_ARTICLE_MARK = re.compile(rf"(?:^|(?<=[。；;\\n]))[ \\t　]*(?P<label>{_ARTICLE_LABEL})(?=[ \\t　：:、]|$)")
_RECORD_MARK = re.compile(r"(?:^|(?<=[。；;\\n]))[ \\t　]*(?:本次|本事项|此次)(?:办理记录|事项说明|任务说明|工作记录|办理说明)(?=[。：:\\s]|$)")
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
    for sentence in re.split(r"[。；;\\n]", article):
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


'''+s[start:]
s=s.replace('    issues = []\n    def issue(field, note):','    issues = _article_attribution_issues(body, refs)\n    def issue(field, note):')
p.write_bytes(s.encode())
