from pathlib import Path
p=Path(__file__).resolve().parent/'candidate/harness-v1/scenarios/s2_handoff.py'
s=p.read_text('utf8')
idx=s.index('def _supported_waiver(')
s=s[:idx]+'''_RECORD_INTRO = re.compile(r"^(?:本次|本事项)办理记录(?:载明|显示|记载)$")
_RECORD_HEADER = re.compile(r"(?:^|[。；;\\n])\\s*(?:本次|本事项)办理记录[。：:\\n]")
_NOUN_HEADING = re.compile(r"^(?:办理(?:时限|期限)(?:和|与|及))?报送(?:安排|事项)$")
_RECORD_CAVEAT = re.compile(r"仅限|若|如无|如有|如需|如果|除非|例外|除外|前提|但|案例|范例|已废止|其他事项")

def _record_waiver(sentence, refs, verified, elements):
    """Return None outside this construction; otherwise require the cited record itself."""
    clauses = [c.strip() for c in _CLAUSE.split(_NUMBER.sub("",sentence.strip()))]
    if len(clauses) < 2 or not _RECORD_INTRO.fullmatch(clauses[0]):
        return None
    claim = clauses[1]
    if not (_REPORT.search(claim) or "免报" in claim) or not _NEGATIVE.search(claim):
        return None
    request = _OPTIONAL_REPORT.fullmatch(claim)
    if not request:
        return False
    conflict_terms = "".join(request.groups())
    def instruction_conflict(doc):
        return any(conflict_terms in c and not _NEGATIVE.search(c) for c in _operative(doc))
    if any(instruction_conflict(doc) for doc in verified.values()):
        return False
    for doc in refs:
        if doc["title"] in ("本次办理记录","本事项办理记录"):
            body = doc["text"]
            subjects = re.findall(r"(?:^|[。；;\\n])\\s*(?:事项(?:名称)?|办理事项)[：:]([^。；;\\n]+)",body)
            if any(subject.strip()!=elements.get("subject") for subject in subjects):
                continue
        elif doc["doc_id"] in verified:
            marker = _RECORD_HEADER.search(doc["text"])
            if not marker:
                continue
            body = doc["text"][marker.end():]
        else:
            continue
        # A subsequent article or different task section is not this record.
        body = re.split(r"(?:^|[。；;\\n])\\s*(?:第[一二三四五六七八九十0-9]+条|另项办理记录|其他事项)",body)[0]
        if (_RECORD_CAVEAT.search(body) or re.search(r"本记录(?:已)?(?:撤销|作废|失效)|历史样稿|仅供参考",body)
                or instruction_conflict({"text":body})):
            continue
        for line in _SPLIT.split(body):
            parts = [c.strip() for c in _CLAUSE.split(line)]
            source = _OPTIONAL_REPORT.fullmatch(parts[0])
            if source and source.groups()==request.groups() and clauses[2:]==parts[1:len(clauses)]:
                return True
    return False


'''+s[idx:]
s=s.replace('prefix not in ("应", actor + "负责")','prefix not in ("应", actor, actor + "负责")')
pos=s.index('    if not grants and not any(')
s=s[:pos]+s[pos:].replace('        return None\n\n    issues', '''        for sentence in _SPLIT.split(body):
            if _record_waiver(sentence, refs, verified, elements) is False:
                return [{"field":"报送","code":"other","message":"本次办理记录未载明该免报要求："+sentence[:120]}]
        return None

    issues''',1)
s=s.replace('        timely_transfer = False\n        for raw', '''        # A numbered, standalone nominal heading carries no instruction by itself.
        if _NUMBER.match(sentence.strip()) and _NOUN_HEADING.fullmatch(_NUMBER.sub("",sentence.strip())):
            continue
        record_waiver = _record_waiver(sentence, refs, verified, elements)
        timely_transfer = False
        for raw''')
s=s.replace('and not _supported_waiver(clause,sentence,verified.values())):\n                issues.append({"field":"报送"', '''and (record_waiver is False or (record_waiver is None
                         and not _supported_waiver(clause,sentence,verified.values())))):
                issues.append({"field":"报送"''')
p.write_bytes(s.encode())
