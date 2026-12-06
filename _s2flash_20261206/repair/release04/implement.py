from pathlib import Path
r=Path(__file__).resolve().parent
p=r/'candidate/harness-v1/scenarios/validators.py'
s=p.read_text('utf8')
a=s.index('_DRAFT_SLOT =')
b=s.index('def _notice_duty_issues(',a)
s=s[:a]+'''_SLOT_PAIRS = {"【": "】", "[": "]", "〔": "〕"}
_SLOT_SIGNS = re.compile(r"[【】\\[\\]〔〕]")
_SLOT_HEAD = re.compile(r"\\s*(?:待补充?|待核(?:实)?|待填)(?=[\\s：:，,、；;。.!?！？】〕\\]]|$)")
_SLOT_TAIL = re.compile(r"待(?:补|核|填)\\s*$")
_OPEN_FIELD = re.compile(r"[^【】\\[\\]〔〕：:；;。\\n]{1,40}?(?:待补|待核|待填)(?=[。；;\\n]|$)")
_SLOT_EXAMPLE = re.compile(r"(?:占位|填写|格式)(?:符)?(?:示例|范例)(?:为|是|[：:])?$")

def _slot_spans(body):
    """Locate matching delimiters once, independent of sentences, lines and label length."""
    opens = []
    stack = []
    closes = {}
    for mark in _SLOT_SIGNS.finditer(body):
        i = mark.start()
        if mark[0] in _SLOT_PAIRS:
            opens.append(i)
            stack.append(i)
        elif stack and mark[0] == _SLOT_PAIRS[body[stack[-1]]]:
            closes[stack.pop()] = i
        else:
            stack.clear()
    for start in opens:
        end = closes.get(start)
        if (_SLOT_HEAD.match(body,start+1)
                or (end is not None and _SLOT_TAIL.search(body,max(start+1,end-12),end))
                or (end is None and _OPEN_FIELD.match(body,start+1))):
            yield start, end


def _notice_open_slots(body, data):
    issues = []
    quoted_until = 0
    for start, end in _slot_spans(body):
        if start < quoted_until:
            continue
        if end is not None:
            before, after = body[max(0,start-50):start], body[end+1:end+15]
            quoted = (before.endswith("“") and after.startswith("”")) or (before.endswith('"') and after.startswith('"'))
            if quoted:
                lead = before[:-1].rstrip()
                if re.search(r"(?:无需|不必|不得|禁止)(?:填写|使用|保留|标注)$", lead) and re.match(r"^[”\\\"](?:的)?占位(?:符|标记)", after):
                    quoted_until = end+1
                    continue
                if _SLOT_EXAMPLE.search(lead):
                    literal = body[start:end+1]
                    cited = any(re.search(r"(?:占位|填写|格式)(?:符)?(?:示例|范例)(?:为|是|[：:])?[“\\\"]?" + re.escape(literal),ref["text"])
                                for ref in data.get("references") or [])
                    if cited:
                        quoted_until = end+1
                        continue
        snippet = body[start:min(end+1 if end is not None else len(body),start+120)]
        issues.append({"code":"other","field":"待补","message":"正文仍有未解决的待补标记："+snippet})
    return issues


'''+s[b:]
p.write_bytes(s.encode())
p=r/'candidate/harness-v1/scenarios/s2_handoff.py'
s=p.read_text('utf8')
s=s.replace('def _source_actor_transfer(prefix, sentence, clause, grants, verified, elements):','''_SHORT_ARTICLE = re.compile(r"^(?:按照|根据|依据)(第[一二三四五六七八九十0-9]+条)(?:规定)?[，,]")

def _source_actor_transfer(prefix, sentence, clause, grants, verified, elements):''')
s=s.replace('prefix not in ("应", actor, actor + "负责")','prefix not in ("", "应", actor, actor + "负责")')
s=s.replace('    if not lead:\n        return True\n    conditional = re.fullmatch(re.escape(actor) + r"完成([一-龥]{2,40})后", lead)\n    return bool(conditional and any(task.endswith(conditional[1]) for task in source_tasks))','''    short = _SHORT_ARTICLE.match(lead + "，")
    if short:
        named = [value for value in elements.get("basis") or [] if value.endswith("》"+short[1])]
        if len(named) != 1 or not any(basis_evidence(named[0], [verified[g.doc]])["status"] == "verified" for g in grants):
            return False
        lead = (lead+"，")[short.end():].rstrip("，")
    if not lead:
        return True
    conditional = re.fullmatch(re.escape(actor) + r"完成([一-龥]{2,40})后", lead)
    if not conditional and prefix == actor:
        conditional = re.fullmatch(r"([一-龥]{2,40})完成后", lead)
    return bool(conditional and any(task.endswith(conditional[1]) for task in source_tasks))''')
s=s.replace('                    elif (clause[:match.start()].strip() not in (','''                    elif (_SHORT_ARTICLE.match(_NUMBER.sub("",sentence.strip()))
                          and not _source_actor_transfer(clause[:match.start()].strip(),sentence,clause,
                                                         recipients,verified,elements)):
                        reason = "简称条款或办理顺序缺少同一交办依据"
                    elif (clause[:match.start()].strip() not in (''')
p.write_bytes(s.encode())
