from pathlib import Path
p=Path(__file__).resolve().parent/'candidate/harness-v1/scenarios/s2_handoff.py'
s=p.read_text('utf8')
i=s.index('_REPORT =')
s=s[:i]+'''# Parse the draft's bare recipient as a candidate only. It becomes evidence
# only when it matches an independently extracted source role below.
_BARE_TRANSFER = re.compile(rf"将(?P<item>{_ITEM})(?:及时)?报送(?P<role>[一-龥]{{2,20}})$")
_DATE_LIMIT = r"[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日(?:前|之前)"
_CITATION_LEAD = re.compile(r"^(?:根据|依据|按照)(?P<cite>《[^《》]+》第[一二三四五六七八九十0-9]+条)(?:规定)?"
                            r"(?P<record>(?:和|及|与)(?:本次|本事项)(?:办理)?记录(?:载明|记载)的办理期限)?(?:[，,]|$)")
_DEADLINE_FIELD = re.compile(rf"^(?:本次)?办理期限(?:为|[：:])(?P<date>{_DATE_LIMIT})$")


def _record_deadline(deadline, refs, elements):
    """Require a current record field, including an unambiguous value across records."""
    if deadline != elements.get("deadline"):
        return False
    values = set()
    for ref in refs:
        if ref["title"] in ("本次办理记录", "本事项办理记录"):
            text = ref["text"]
            if re.search(r"(?:事项|事项名称)[：:]", text) and not re.search(
                    r"(?:事项|事项名称)[：:]\\s*"+re.escape(str(elements.get("subject") or ""))+r"(?=[。；;\\n]|$)",text):
                continue
        else:
            mark = _RECORD_HEADER.search(ref["text"])
            if not mark:
                continue
            text = ref["text"][mark.end():]
        text = re.split(r"(?:^|[。；;\\n])\\s*(?:第[一二三四五六七八九十0-9]+条|其他事项|另项办理记录)",text)[0]
        if _RECORD_CAVEAT.search(text) or re.search(r"历史|已撤销|已作废|已失效|仅供参考",text):
            continue
        for field in _SPLIT.split(text):
            match = _DEADLINE_FIELD.fullmatch(field.strip())
            if match:
                values.add(match["date"])
    return values == {deadline}


'''+s[i:]
s=s.replace('verified, elements):\n    """A stated actor','verified, elements, refs):\n    """A stated actor')
i=s.index('    if not actor or prefix not in')
j=s.index('    short =',i)
s=s[:i]+'''    if not actor:
        return False
    qualifiers = re.fullmatch(r"(?P<actor>" + re.escape(actor) + r")?(?:负责|应当|应|须)?"
                              rf"(?:(?:于|在)(?P<deadline>{_DATE_LIMIT}))?", prefix)
    if not qualifiers:
        return False
    date = qualifiers["deadline"]
    if date and date != elements.get("deadline"):
        return False
    lead = _NUMBER.sub("", sentence.partition(clause)[0].strip()).rstrip("，,")
    selected = None
    citation = _CITATION_LEAD.match(lead)
    record_source = False
    if citation:
        selected = citation["cite"]
        if selected not in (elements.get("basis") or []):
            return False
        record_source = bool(citation["record"])
        lead = lead[citation.end():]
    if (record_source or (date and not selected)) and not _record_deadline(date, refs, elements):
        return False
'''+s[j:]
s=s.replace('            text = evidence["quote"]','''            text = evidence["quote"]
            if date and not record_source and (date not in text or _RECORD_CAVEAT.search(text)):
                continue''')
s=s.replace('for s in _SPLIT.split(body) for c in _CLAUSE.split(s)):', 'for s in _SPLIT.split(body) for c in _CLAUSE.split(s)):',1)
s=s.replace('if not grants and not any(_TRANSFER.search(c) and not _NEGATIVE.search(c)','if not grants and not any((_TRANSFER.search(c) or _BARE_TRANSFER.search(c)) and not _NEGATIVE.search(c)')
s=s.replace('and _NOUN_HEADING.fullmatch(_NUMBER.sub("",sentence.strip())):', '''and (
                _NOUN_HEADING.fullmatch(_NUMBER.sub("",sentence.strip())) or
                (_NUMBER.sub("",sentence.strip()) == "结果报送" and any(g.item.endswith("结果") for g in grants))):''')
s=s.replace('        timely_transfer = False\n        for raw','        timely_transfer = False\n        bare_transfer = False\n        for raw')
s=s.replace('            match = _TRANSFER.search(clause)\n            if (timely', '''            match = _TRANSFER.search(clause)
            bare_match = None if match else _BARE_TRANSFER.search(clause)
            if bare_match:
                match = bare_match
            if (timely''')
s=s.replace('recipients,verified,elements)', 'recipients,verified,elements,refs)')
s=s.replace('                        timely_transfer |= "及时" in match[0]','                        timely_transfer |= "及时" in match[0]\n                        bare_transfer |= bool(bare_match)')
s=s.replace('or (timely_transfer and not assurance):','or ((timely_transfer or bare_transfer) and not assurance):')
a=s.index('                    if not (restatement and')
s=s[:a]+'''                    if not restatement:
                        actor = str(elements.get("main_recipient") or "")
                        date = elements.get("deadline")
                        lead = sentence.partition(clause)[0].strip().rstrip("，,")
                        reference = re.fullmatch(r"(?:本次|本事项)(?:办理)?记录(?:载明|记载)办理期限为("+_DATE_LIMIT+r")",lead)
                        restatement = (actor and date and reference and reference[1] == date
                                       and re.fullmatch(re.escape(actor)+r"(?:应当|应|须)?于该期限前完成报送",clause)
                                       and _record_deadline(date, refs, elements))
'''+s[a:]
p.write_bytes(s.encode())
