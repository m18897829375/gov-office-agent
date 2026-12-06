from pathlib import Path
h=Path(__file__).resolve().parent/'candidate/harness-v1/scenarios'
p=h/'validators.py'
s=p.read_text('utf8')
start=s.index('def _notice_duty_issues(')
s=s[:start]+'''_DRAFT_SLOT = re.compile(
    r"(?:【(?P<wide>[^】\\n]{1,120})】|\\[(?P<ascii>[^\\]\\n]{1,120})\\]|〔(?P<book>[^〕\\n]{1,120})〕)"
)
_SLOT_CONTENT = re.compile(r"^(?:待补(?:充)?|待核(?:实)?|待填)(?:[：:].*)?$|^.{1,24}(?:待补|待核|待填)$")

def _notice_open_slots(body, data):
    issues = []
    source = [ref["text"] for ref in data.get("references") or []]
    for sentence in re.split(r"[。；;\\n]", body):
        for slot in _DRAFT_SLOT.finditer(sentence):
            label = next(value for value in slot.groups() if value is not None).strip()
            if not _SLOT_CONTENT.fullmatch(label):
                continue
            left, right = sentence[:slot.start()], sentence[slot.end():]
            quoted = (left.endswith("“") and right.startswith("”")) or (left.endswith('"') and right.startswith('"'))
            if quoted:
                prefix = left[:-1].rstrip()
                if re.search(r"(?:无需|不必|不得|禁止)(?:填写|使用|保留|标注)$", prefix) and re.match(r"^[”\\\"](?:的)?占位(?:符|标记)", right):
                    continue
                if re.search(r"(?:占位|填写|格式)(?:符)?(?:示例|范例)(?:为|是|[：:])?$", prefix) and any(
                        slot[0] in text for text in source):
                    continue
            issues.append({"code":"other","field":"待补","message":"正文仍有未解决的待补标记："+slot[0]})
    return issues


'''+s[start:]
s=s.replace('    issues.extend(_notice_duty_issues(core, input_data))','    issues.extend(_notice_open_slots(draft, input_data))\n    issues.extend(_notice_duty_issues(core, input_data))')
p.write_bytes(s.encode())
p=h/'s2_claims.py'
s=p.read_text('utf8')
i=s.index('_SUGGESTION =')
s=s[:i]+'''_RECORD_PAIR = re.compile(r"(?:本次)?办理记录[、和与](?:本次)?核对均由(?P<actor>[一-龥]{2,24})办理$")
_RECORD_AUTHOR = re.compile(r"(?:请|由|责成|负责|应当|须)[^，。；]{0,30}(?:撰写|编写|填写|编制)(?:本次)?办理记录")

def _same_record_duties(clause, source):
    pair = _RECORD_PAIR.fullmatch(clause)
    if not pair:
        return False
    actor = pair["actor"]
    return all(any(item in source for item in (f"本次{task}由{actor}办理", f"{task}由{actor}办理"))
               for task in ("办理记录", "核对"))


'''+s[i:]
s=s.replace('or _RETENTION.search(clause) or _NO_CHANGE.search(clause) or _MONITOR.search(clause)):','or _RETENTION.search(clause) or _NO_CHANGE.search(clause) or _MONITOR.search(clause)\n                    or _RECORD_AUTHOR.search(clause) or _RECORD_PAIR.search(clause)):')
s=s.replace('(clause in unconditional and not _SCOPE.search(statement))','((clause in unconditional or _same_record_duties(clause, unconditional))\n                     and not _SCOPE.search(statement))')
p.write_bytes(s.encode())
p=h/'dsh_generator.py'
s=p.read_text('utf8')
a='            if (previous or {}).get("repair_parent_digest"):'
assert s.count(a)==1
text='仅为要素表的必需缺项或材料明确要求但尚无依据的事实留待补标记，并保存草稿。材料足以说明办理结果时直接报告已有事实；不索取材料未要求的台账、总量、编号区间或明细。'
s=s.replace(a,'            prompt += "'+text+'\\n"\n'+a)
p.write_bytes(s.encode())
