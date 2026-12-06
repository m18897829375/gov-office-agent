from pathlib import Path
h=Path(__file__).resolve().parent/'candidate/harness-v1/scenarios'
p=h/'s2_handoff.py'
s=p.read_text('utf8')
start=s.index('def handoff_issues(')
s=s[:start]+'''def _source_actor_transfer(prefix, sentence, clause, grants, verified, elements):
    """A stated actor/completion condition must describe this source assignment."""
    actor = str(elements.get("main_recipient") or "")
    if not actor or prefix not in ("应", actor + "负责"):
        return False
    source_tasks = []
    for grant in grants:
        ref = verified[grant.doc]
        for source in _SPLIT.split(ref["text"]):
            parts = [part.strip() for part in _CLAUSE.split(source)]
            if grant.clause not in parts:
                continue
            for part in parts[:parts.index(grant.clause)]:
                match = re.search(re.escape(actor) + r"负责完成([一-龥]{2,40})$", part)
                if match:
                    source_tasks.append(match[1])
    if not source_tasks:
        return False
    lead = _NUMBER.sub("", sentence.partition(clause)[0].strip()).rstrip("，,")
    if not lead:
        return True
    conditional = re.fullmatch(re.escape(actor) + r"完成([一-龥]{2,40})后", lead)
    return bool(conditional and any(task.endswith(conditional[1]) for task in source_tasks))


'''+s[start:]
s=s.replace('item.removesuffix(g.item).removesuffix("后的")','item.removesuffix(g.item).removesuffix("后的").removesuffix("的")')
s=s.replace('and not any(clause == _NUMBER.sub("",g.clause) for g in recipients)):', '''and not _source_actor_transfer(clause[:match.start()].strip(),sentence,clause,
                                                         recipients,verified,elements)
                          and not any(clause == _NUMBER.sub("",g.clause) for g in recipients)):''')
p.write_bytes(s.encode())
p=h/'s2_claims.py'
s=p.read_text('utf8')
idx=s.index('_SUGGESTION =')
s=s[:idx]+'''_RETENTION = re.compile(r"(?:由|交由)[^，,。；]{1,22}(?:登记)?留存(?!单|表)|(?:岗|室|组|科)(?:负责|应当|须)(?:登记)?留存")
_NO_CHANGE = re.compile(r"(?:未(?:曾)?(?:出现|发生|发现)|没有(?:出现|发生|发现))(?:任何)?(?:变更|变动)(?:事项|情况)?")
_MONITOR = re.compile(r"(?:请|须|要求|负责|应当)[^，,。；]{0,25}(?:掌握|跟踪)(?:办理|工作)进度")
'''+s[idx:]
s=s.replace('or _DISPOSITION.search(clause)):', 'or _DISPOSITION.search(clause)\n                    or _RETENTION.search(clause) or _NO_CHANGE.search(clause) or _MONITOR.search(clause)):')
p.write_bytes(s.encode())
