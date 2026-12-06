from pathlib import Path
p=Path(__file__).resolve().parent/'candidate/harness-v1/scenarios/s2_handoff.py'
s=p.read_text('utf8')
idx=s.index('_DATE_LIMIT =')
s=s[:idx]+'''# The broad forms detect (but never authorize) a compound or unfamiliar
# item/recipient. Both fields still have to resolve to the same source grant.
_POST_TRANSFER = re.compile(r"将(?P<item>[^，,。；;\\n]{1,80}?)(?:及时)?"
                            r"(?:移交(?:给|至)?|交(?:给|至)?|报送(?:至|给|到)?)(?P<role>[^，,。；;\\n]{1,80})$")
_PRE_TRANSFER = re.compile(r"(?:向|给)(?P<role>[一-龥]{1,40}?)(?:报送|移交|提交)(?P<item>[^，,。；;\\n]{1,80})$")

def _draft_transfer(clause):
    return (_TRANSFER.search(clause) or _BARE_TRANSFER.search(clause)
            or _PRE_TRANSFER.search(clause) or _POST_TRANSFER.search(clause))


'''+s[idx:]
s=s.replace('qualifiers = re.fullmatch(r"(?P<actor>" + re.escape(actor) + r")?(?:负责|应当|应|须)?"\n                              rf"(?:(?:于|在)(?P<deadline>{_DATE_LIMIT}))?", prefix)', '''qualifiers = re.fullmatch(r"(?:请)?(?P<actor>" + re.escape(actor) + r")?(?:负责|应当|应|须)?"
                              rf"(?:(?:于|在)(?P<deadline>{_DATE_LIMIT})"
                              r"|(?:在|于)?完成(?P<task>[一-龥]{2,40})后)?", prefix)''')
s=s.replace('        record_source = bool(citation["record"])','        record_source = bool(citation["record"])')
s=s.replace('    if (record_source or (date and not selected)) and not _record_deadline(date, refs, elements):','    if (record_source or (date and not selected)) and not _record_deadline(date or elements.get("deadline"), refs, elements):')
s=s.replace('re.escape(actor) + r"负责完成([一-龥]{2,40})$"','re.escape(actor) + rf"(?:(?:于|在){_DATE_LIMIT})?负责完成([一-龥]{{2,40}})$"')
s=s.replace('    if not source_tasks:\n        return False','''    if not source_tasks or (qualifiers["task"] and not any(task.endswith(qualifiers["task"]) for task in source_tasks)):
        return False''')
s=s.replace('    conditional = re.fullmatch(r"(?:请)?" + re.escape(actor) + r"(?:于)?完成([一-龥]{2,40})后", lead)\n    if not conditional and prefix in ("", actor):','    conditional = re.fullmatch(r"(?:(?:请)?" + re.escape(actor) + r")?(?:于)?完成([一-龥]{2,40})后", lead)\n    if not conditional:')
s=s.replace('any((_TRANSFER.search(c) or _BARE_TRANSFER.search(c)) and not _NEGATIVE.search(c)','any(_draft_transfer(c) and not _NEGATIVE.search(c)')
s=s.replace('        bare_transfer = False','        extended_transfer = False\n        seen_transfer = False')
s=s.replace('            bare_match = None if match else _BARE_TRANSFER.search(clause)\n            if bare_match:\n                match = bare_match','''            extended = not match
            if extended:
                match = _draft_transfer(clause)
            if seen_transfer and not match:
                completion = re.fullmatch(r"(?:最迟)?(?:须|应)?(?:在|于)("+_DATE_LIMIT+r")(?:办结|完成)",clause)
                field = _DEADLINE_FIELD.fullmatch(clause)
                stated = field["date"] if field else (completion[1] if completion else None)
                if stated:
                    if not _record_deadline(stated, refs, elements):
                        issues.append({"field":"报送","code":"other","message":"交件后的办理期限缺少对应材料："+clause[:120]})
                    continue''')
s=s.replace('                        bare_transfer |= bool(bare_match)','                        extended_transfer |= extended\n                        seen_transfer = True')
s=s.replace('(timely_transfer or bare_transfer)','(timely_transfer or extended_transfer)')
s=s.replace('    if deadline != elements.get("deadline"):', '    if not deadline or deadline != elements.get("deadline"):')
p.write_bytes(s.encode())
