"""Evidence for a named deliverable and recipient in an S2 handoff."""
from __future__ import annotations

import re
from dataclasses import dataclass

from scenarios.s2_grounding import basis_evidence, style_only

_SPLIT = re.compile(r"[。；;\n]")
_CLAUSE = re.compile(r"[，,]")
_ITEM = r"[一-龥]{0,16}?(?:结果|清单|记录|报表|报告|材料)"
_TRANSFER = re.compile(rf"将(?P<item>{_ITEM})(?:及时)?(?:移交(?:给|至)?|交(?:给|至)?|报送(?:至|给|到)|上报(?:至|给)|提交(?:至|给))(?P<role>[一-龥]{{2,20}})$")
# Parse the draft's bare recipient as a candidate only. It becomes evidence
# only when it matches an independently extracted source role below.
_BARE_TRANSFER = re.compile(rf"将(?P<item>{_ITEM})(?:及时)?报送(?P<role>[一-龥]{{2,20}})$")
# The broad forms detect (but never authorize) a compound or unfamiliar
# item/recipient. Both fields still have to resolve to the same source grant.
_POST_TRANSFER = re.compile(r"将(?P<item>[^，,。；;\n]+?)(?:及时)?"
                            r"(?:移交(?:给|至)?|交(?:给|至)?|报送(?:至|给|到)?)(?P<role>[^，,。；;\n]+)$")
_PRE_TRANSFER = re.compile(r"(?:向|给)(?P<role>[一-龥]{1,40}?)(?:报送|移交|提交)(?P<item>[^，,。；;\n]+)$")
_RECIPIENT_FIRST_REPORT = rf"向(?P<role>[一-龥]{{2,20}}?)报送(?P<item>{_ITEM})"

def _draft_transfer(clause):
    return (_TRANSFER.search(clause) or _BARE_TRANSFER.search(clause)
            or _PRE_TRANSFER.search(clause) or _POST_TRANSFER.search(clause))


_DATE_LIMIT = r"[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日(?:前|之前)"
_CITATION_LEAD = re.compile(r"^(?:根据|依据|按照)(?P<cite>《[^《》]+》第[一二三四五六七八九十0-9]+条)(?:规定)?"
                            r"(?P<record>(?:和|及|与)(?:本次|本事项)(?:办理)?记录(?:载明|记载)的办理期限)?(?:[，,]|$)")
_DEADLINE_FIELD = re.compile(rf"^(?:本次)?办理期限(?:为|[：:])(?P<date>{_DATE_LIMIT})$")


def _record_deadline(deadline, refs, elements):
    """Require a current record field, including an unambiguous value across records."""
    if not deadline or deadline != elements.get("deadline"):
        return False
    values = set()
    for ref in refs:
        if ref["title"] in ("本次办理记录", "本事项办理记录"):
            text = ref["text"]
            if re.search(r"(?:事项|事项名称)[：:]", text) and not re.search(
                    r"(?:事项|事项名称)[：:]\s*"+re.escape(str(elements.get("subject") or ""))+r"(?=[。；;\n]|$)",text):
                continue
        else:
            mark = _RECORD_HEADER.search(ref["text"])
            if not mark:
                continue
            text = ref["text"][mark.end():]
        text = re.split(r"(?:^|[。；;\n])\s*(?:第[一二三四五六七八九十0-9]+条|其他事项|另项办理记录)",text)[0]
        if _RECORD_CAVEAT.search(text) or re.search(r"历史|已撤销|已作废|已失效|仅供参考",text):
            continue
        for field in _SPLIT.split(text):
            match = _DEADLINE_FIELD.fullmatch(field.strip())
            if match:
                values.add(match["date"])
    return values == {deadline}


_REPORT = re.compile(r"报送|上报|报交|报至|报县")
_FOLLOWUP = re.compile(r"(?:另|再|并|同时)?(?:抄送|转报|转送|转交|分送|送交)")
_NEGATIVE = re.compile(r"无需|无须|免予|免报|不得|不必|禁止|不要求|不用|不需|不再")
_CONTEXT = re.compile(r"曾经|此前|去年|往年|例如|如果|如需|假设|已废止")
_CADENCE = r"(?:每(?:隔)?(?:[0-9零一二两三四五六七八九十百半]+个?)?(?:工作日|小时|星期|季度|[日天周月季年次])|定期|按[日周月季年]|逐[日周月])"
_RATE = re.compile(_CADENCE + r"|分批|分次|分别|另行|额外|全县|所有|全体")
_CONTINUATION = re.compile(r"(?:再|另|同时|一并|分别|随后|并)(?:行)?(?:交|给|送|发|递)|(?:交|给|送|发|递).{1,18}[一二两三四五六七八九十0-9]+份|重复(?:办理|执行|一次)|再办一次|汇总")
_THIS_TASK = re.compile(r"^(?:本次|此次|本事项|本项工作|本轮|该项工作)(?:的)?")
_ACTOR = re.compile(r"(?:请|由|要求|责成)([一-龥]{1,18}?(?:办公室|部门|业务组|工作组|学校|单位|乡镇|社区|组|岗|科|局))"
                    r"(?=负责|于|在|办理|完成|开展|将|均|应|须|确保|登记)")
_SUMMARY = re.compile(rf"(?P<item>{_ITEM})由(?P<role>[一-龥]{{2,16}}岗)(?:统一|负责)?汇总")
_NUMBER = re.compile(r"^(?:[一二三四五六七八九十]+、|第[一二三四五六七八九十0-9]+条\s*)")
_EXTRA_DUTY = re.compile(r"(?:指定|安排|明确)专人|(?:负责人|主管|领导)签字|(?:发现|遇到|遇有)问题.{0,18}(?:反馈|登记|记录|纠正)")
_COORDINATE = re.compile(r"(?:统筹协调|牵头协调|负责协调|统筹负责|牵头负责|负责统筹|协调推进)")
_OPTIONAL_REPORT = re.compile(
    rf"(?:本事项|本次|此次|本项工作)?(?:无需|无须|不需|不要求|不必)"
    rf"(?P<rate>{_CADENCE})(?P<action>报送|上报|提交)(?P<object>[一-龥]{{2,20}})"
)


@dataclass(frozen=True)
class Transfer:
    item: str
    role: str
    doc: str
    clause: str


def _operative(ref):
    return [c.strip() for s in _SPLIT.split(ref["text"]) if not _CONTEXT.search(s)
            for c in _CLAUSE.split(s) if c.strip()]


_RECORD_INTRO = re.compile(r"^(?:本次|此次|本事项)(?:办理)?记录(?:载明|显示|记载)$")
_RECORD_HEADER = re.compile(r"(?:^|[。；;\n])\s*(?:本次|本事项)办理记录[。：:\n]")
_NOUN_HEADING = re.compile(r"^(?:办理(?:时限|期限)(?:和|与|及))?报送(?:安排|事项)$")
_RECORD_CAVEAT = re.compile(r"仅限|若|如无|如有|如需|如果|除非|例外|除外|前提|但|案例|范例|已废止|其他事项")
_REPORT_SOURCE_CONTEXT = re.compile(r"历史|往年|去年|示例|范例|仅供参考|已废止|已作废|已撤销|已失效")
_TASK_SUBJECT = re.compile(r"(?:^|[。；;\n])\s*(?:事项(?:名称)?|办理事项)[：:]([^。；;\n]+)")


def _recipient_first_grants(ref, elements):
    """Accept an explicit assignment to this notice's addressees as its own grant."""
    actor = str(elements.get("main_recipient") or "").strip()
    if (not actor or _REPORT_SOURCE_CONTEXT.search(ref["title"] + "。" + ref["text"])
            or _RECORD_CAVEAT.search(ref["text"])):
        return set()
    if any(subject.strip() != elements.get("subject") for subject in _TASK_SUBJECT.findall(ref["text"])):
        return set()
    directive = re.compile(r"请" + re.escape(actor) + _RECIPIENT_FIRST_REPORT)
    return {sentence.strip() for sentence in _SPLIT.split(ref["text"])
            if directive.fullmatch(sentence.strip())}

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
    if any(instruction_conflict(doc) for doc in refs if doc["doc_id"] in verified or doc["title"] in ("本次办理记录", "本事项办理记录")):
        return False
    for doc in refs:
        if doc["title"] in ("本次办理记录","本事项办理记录"):
            body = doc["text"]
        elif doc["doc_id"] in verified:
            marker = _RECORD_HEADER.search(doc["text"])
            if not marker:
                continue
            body = doc["text"][marker.end():]
        else:
            continue
        # A subsequent article or different task section is not this record.
        body = re.split(r"(?:^|[。；;\n])\s*(?:第[一二三四五六七八九十0-9]+条|另项办理记录|其他事项)",body)[0]
        subjects = _TASK_SUBJECT.findall(body)
        if any(subject.strip()!=elements.get("subject") for subject in subjects):
            continue
        if (_RECORD_CAVEAT.search(body) or re.search(r"本记录(?:已)?(?:撤销|作废|失效)|历史(?:样稿|记录|办理记录)|仅供参考",body)
                or instruction_conflict({"text":body})):
            continue
        for line in _SPLIT.split(body):
            parts = [c.strip() for c in _CLAUSE.split(line)]
            source = _OPTIONAL_REPORT.fullmatch(parts[0])
            if source and source.groups()==request.groups() and clauses[2:]==parts[1:len(clauses)-1]:
                return True
    return False


def _supported_waiver(clause, sentence, documents):
    """A paraphrased recurring exemption retains the cadence, verb and object."""
    operative = [c for ref in documents for c in _operative(ref)]
    request = _OPTIONAL_REPORT.fullmatch(clause)
    if not request:
        return clause in operative
    preceding = _NUMBER.sub("",sentence.partition(clause)[0].strip()).rstrip("，,")
    if preceding and not (re.fullmatch(r"(?:本次|此次|本事项)[一-龥]{0,12}不设考核",preceding)
                          and any("不设考核" == c for c in operative)):
        return False
    terms = "".join(request.groups())
    if any(terms in c and not _NEGATIVE.search(c) for c in operative):
        return False
    # A waiver qualified by another clause (e.g. “仅限夜班，无需…”) is
    # not an unconditional waiver of this task. Use the leading statement.
    for ref in documents:
        for statement in _SPLIT.split(ref["text"]):
            if _CONTEXT.search(statement) or re.search(r"仅限|除非|但|例外|前提",statement):
                continue
            source = _OPTIONAL_REPORT.fullmatch(_CLAUSE.split(statement)[0].strip())
            if source and source.groups() == request.groups():
                return True
    return False


def _role_alias(short, full, ref, elements, all_refs):
    """Resolve the source role in this task, requiring evidence beyond a shared suffix."""
    if short == full:
        return True
    # An explicit definition in the assigning document is sufficient on its own.
    if re.search(re.escape(full) + r"[（(](?:下称|简称|以下简称)[“「]?" + re.escape(short) + r"[”」]?[）)]", ref["text"]):
        return True
    if not full.endswith(short) or not short.endswith("岗"):
        return False
    qualifier = full[:-len(short)]
    recipient = str(elements.get("main_recipient") or "").removeprefix("各")
    agency = str(elements.get("issuing_agency") or "")
    contact = (elements.get("contact") or {}).get("name")
    if (len(qualifier) < 2 or not agency.startswith(qualifier) or not recipient.startswith(qualifier)
            or full != contact or not re.search(r"联系人[：:]\s*" + re.escape(full) + r"(?=[，,。；;\s]|$)", ref["text"])):
        return False
    # Any other explicitly named contact or recipient with the same short post is ambiguous.
    for other in all_refs:
        for clause in _operative(other):
            assigned = _TRANSFER.search(clause)
            named = re.search(r"联系人[：:]\s*([一-龥]{2,20}岗)", clause)
            roles = ([assigned["role"]] if assigned else []) + ([named[1]] if named else [])
            if any(role.endswith(short) and role not in (short,full) for role in roles):
                return False
    return True


def _negative_scope(clause, previous):
    """Capture an explicit object or the immediately preceding handoff in this record."""
    transfer = _TRANSFER.search(clause)
    if transfer:
        return transfer["item"], transfer["role"]
    # The object of an explicit prohibition can be free text. An unknown
    # object stays attached to that phrase, never to an unrelated grant.
    neg = _NEGATIVE.search(clause)
    if not neg:
        return "", None
    lead, tail = clause[:neg.start()].strip(), clause[neg.end():].strip()
    lead = _THIS_TASK.sub("", lead)
    recipient_first = re.fullmatch(r"(?:另行|另外|再)?" + _RECIPIENT_FIRST_REPORT, tail)
    if recipient_first:
        return recipient_first["item"], recipient_first["role"]
    if neg[0] == "免报":
        # In “免报登记结果”, 免报 is the predicate, not a modifier of a
        # subsequent verb. Keep its explicit object separate from its cadence.
        if tail:
            return _THIS_TASK.sub("",tail), None
        lead = re.sub(_CADENCE + r"$", "", lead)
    action = re.search(r"(?:报送|上报|提交)", tail)
    if action:
        obj = tail[action.end():].strip()
        if obj:
            return _THIS_TASK.sub("",obj), None
        placed = re.search(r"将([^，。；]{1,32})$", tail[:action.start()])
        if placed:
            return _THIS_TASK.sub("",placed[1]), None
    if lead and lead not in ("本事项","本次","本项工作"):
        return lead,None
    bare = re.fullmatch(r"(?:本事项|本次|本项工作)?(?:免报|(?:无需|无须|不需|不必|不得|不用|不要求|不再|禁止|免予)(?:另行|另外|再)?(?:报送|上报|提交))",clause)
    if not bare:
        return "",None
    if previous:
        return previous.item, previous.role
    return None, None


_SHORT_ARTICLE = re.compile(r"^(?:按照|根据|依据)(第[一二三四五六七八九十0-9]+条)(?:规定)?[，,]")

def _source_actor_transfer(prefix, sentence, clause, grants, verified, elements, refs):
    """A stated actor/completion condition must describe this source assignment."""
    actor = str(elements.get("main_recipient") or "")
    if not actor:
        return False
    qualifiers = re.fullmatch(r"(?:请)?(?P<actor>" + re.escape(actor) + r")?(?:负责|应当|应|须)?"
                              rf"(?:(?:于|在)(?P<deadline>{_DATE_LIMIT})"
                              r"|(?:在|于)?完成(?P<task>[一-龥]{2,40})后)?", prefix)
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
    if (record_source or (date and not selected)) and not _record_deadline(date or elements.get("deadline"), refs, elements):
        return False
    short = _SHORT_ARTICLE.match(lead + "，")
    if short:
        named = [value for value in elements.get("basis") or [] if value.endswith("》"+short[1])]
        if len(named) != 1:
            return False
        selected = named[0]
        lead = (lead+"，")[short.end():].rstrip("，")
    source_tasks = []
    for grant in grants:
        ref = verified[grant.doc]
        text = ref["text"]
        if selected:
            evidence = basis_evidence(selected, [ref])
            if evidence["kind"] != "source_article":
                continue
            text = evidence["quote"]
            if date and not record_source and _RECORD_CAVEAT.search(text):
                continue
        for source in _SPLIT.split(text):
            parts = [part.strip() for part in _CLAUSE.split(source)]
            if grant.clause not in parts:
                continue
            for part in parts[:parts.index(grant.clause)]:
                match = re.search(re.escape(actor) + rf"(?:(?:于|在)(?P<date>{_DATE_LIMIT}))?负责完成(?P<task>[一-龥]{{2,40}})$", part)
                if match:
                    if selected and date and not record_source:
                        due = re.search(r"(?:于|在)("+_DATE_LIMIT+r")将",grant.clause)
                        explicit = [m["date"] for field in parts if (m := _DEADLINE_FIELD.fullmatch(field))]
                        declared = {v for v in (match["date"], due[1] if due else None, *explicit) if v}
                        if declared != {date}:
                            continue
                    source_tasks.append(match["task"])
    if not source_tasks or (qualifiers["task"] and not any(task.endswith(qualifiers["task"]) for task in source_tasks)):
        return False
    if not lead:
        return True
    conditional = re.fullmatch(r"(?:(?:请)?" + re.escape(actor) + r")?(?:于)?完成([一-龥]{2,40})后", lead)
    if not conditional:
        conditional = re.fullmatch(r"([一-龥]{2,40})完成后", lead)
    return bool(conditional and any(task.endswith(conditional[1]) for task in source_tasks))


_EXPLICIT_QUOTE = re.compile(r"(?P<cite>《[^《》\n]+》第[一二三四五六七八九十0-9]+条)“(?P<quote>[^“”\n]+)”(?=的规定|规定)")
def _quoted_source(match, refs):
    # Only a verbatim passage from the named article is a quotation. Validate
    # the rest of the sentence normally, including every additional instruction.
    for ref in refs:
        evidence = basis_evidence(match["cite"], [ref])
        if evidence["kind"] == "source_article" and match["quote"] in evidence["quote"]:
            return match["cite"]
    return match[0]


def handoff_issues(body, data):
    elements = data.get("elements") or {}
    refs = [r for r in data.get("references") or [] if not style_only(r)
            and not re.search(r"不作为本事项依据|仅供登记体例", r["text"])]
    verified = {r["doc_id"]:r for r in refs if any(
        basis_evidence(value,[r])["status"] == "verified" for value in elements.get("basis") or [])}
    body = _EXPLICIT_QUOTE.sub(lambda match: _quoted_source(match, verified.values()), body)
    grants = []
    exclusions = []
    source_clauses = []
    for ref in refs:
        doc = ref["doc_id"]
        previous = None
        recipient_first = _recipient_first_grants(ref, elements) if doc in verified else set()
        for clause in _operative(ref):
            if _NEGATIVE.search(clause):
                if _REPORT.search(clause) or "免报" in clause or _TRANSFER.search(clause):
                    item,role = _negative_scope(clause,previous)
                    rates = tuple(re.findall(_CADENCE,clause))
                    exclusions.append((doc,item,role,rates))
                continue
            if doc not in verified:
                continue
            source_clauses.append(clause)
            match = _TRANSFER.search(clause)
            if not match and clause in recipient_first:
                match = _PRE_TRANSFER.search(clause)
            if match:
                previous = Transfer(match["item"], match["role"], doc, clause)
                grants.append(previous)
            else:
                previous = None
    # A waiver without an object can refer to a single assignment in that
    # record. It cannot cancel all independently named deliveries.
    scoped_exclusions = []
    for doc,item,role,rates in exclusions:
        pronoun = re.fullmatch(r"(?:其|该|此|上述|前述)(结果|清单|记录|报表|报告|材料)?",item or "")
        if item is None or pronoun:
            in_doc = {(g.item,g.role) for g in grants if g.doc == doc}
            if pronoun and pronoun[1]:
                in_doc = {(obj,post) for obj,post in in_doc if obj.endswith(pronoun[1])}
            if len(in_doc) != 1:
                # An ambiguous demonstrative is grounds for review of each
                # compatible delivery, never for silently ignoring the waiver.
                if pronoun:
                    scoped_exclusions.extend((obj,post,rates) for obj,post in in_doc)
                continue
            item, role = next(iter(in_doc))
        scoped_exclusions.append((item,role,rates))
    if not grants and not any(_draft_transfer(c) and not _NEGATIVE.search(c)
                              for s in _SPLIT.split(body) for c in _CLAUSE.split(s)):
        for sentence in _SPLIT.split(body):
            if _record_waiver(sentence, refs, verified, elements) is False:
                return [{"field":"报送","code":"other","message":"本次办理记录未载明该免报要求："+sentence[:120]}]
        return None

    issues = []
    authorized = set()
    for sentence in _SPLIT.split(body):
        # A numbered, standalone nominal heading carries no instruction by itself.
        if _NUMBER.match(sentence.strip()) and (
                _NOUN_HEADING.fullmatch(_NUMBER.sub("",sentence.strip())) or
                (_NUMBER.sub("",sentence.strip()) == "结果报送" and any(g.item.endswith("结果") for g in grants))):
            continue
        record_waiver = _record_waiver(sentence, refs, verified, elements)
        timely_transfer = False
        extended_transfer = False
        seen_transfer = False
        for raw in _CLAUSE.split(sentence):
            clause = _NUMBER.sub("",raw.strip())
            match = _TRANSFER.search(clause)
            extended = not match
            if extended:
                match = _draft_transfer(clause)
            if seen_transfer and not match:
                completion = re.fullmatch(r"(?:最迟)?(?:须|应)?(?:在|于)("+_DATE_LIMIT+r")(?:办结|完成)",clause)
                field = _DEADLINE_FIELD.fullmatch(clause)
                stated = field["date"] if field else (completion[1] if completion else None)
                if stated:
                    if not _record_deadline(stated, refs, elements):
                        issues.append({"field":"报送","code":"other","message":"交件后的办理期限缺少对应材料："+clause[:120]})
                    continue
            if (timely_transfer and clause and (_NEGATIVE.search(clause) or _CONTEXT.search(clause))
                    and not _supported_waiver(clause,sentence,verified.values())):
                issues.append({"field":"assignment","code":"other","message":"后续条件或豁免请对照原交办核实："+clause[:120]})
            if (_NEGATIVE.search(clause) and (_REPORT.search(clause) or "免报" in clause)
                    and not _CONTEXT.search(clause)
                    and (record_waiver is False or (record_waiver is None
                         and not _supported_waiver(clause,sentence,verified.values())))):
                issues.append({"field":"报送","code":"other","message":"免报表述请对照原交办核实："+clause[:120]})
            if not _NEGATIVE.search(clause) and not _CONTEXT.search(clause):
                if match:
                    item,role = match["item"],match["role"]
                    options = [g for g in grants if g.item==item]
                    if not options:
                        # A task-qualified item must retain the entire source item. Only
                        # "结果" can refer back to a previously checked named transfer.
                        for g in grants:
                            if item.endswith(g.item):
                                qualifier = item.removesuffix(g.item).removesuffix("后的").removesuffix("的")
                                subject = str(elements.get("subject") or "").removesuffix("工作")
                                if (len(qualifier) >= 2 and subject.endswith(qualifier)
                                        and qualifier in verified[g.doc]["text"]):
                                    options.append(g)
                        if (item == "整理结果" and len(authorized) == 1
                                and str(elements.get("subject") or "").removesuffix("工作").endswith("整理")):
                            options = [g for g in grants if (g.item, g.role) in authorized
                                       and g.item == "登记结果" and "整理" in verified[g.doc]["text"]]
                        if item == "结果" and len(authorized) == 1:
                            options = [g for g in grants if (g.item,g.role) in authorized and g.item.endswith("结果")]
                    recipients = [g for g in options if _role_alias(g.role,role,verified[g.doc],elements,refs)]
                    reason = ""
                    if not recipients:
                        reason = ("岗位指代不明，请核对接收方" if any(role.endswith(g.role) for g in options)
                                  else "交付物或接收方缺少对应交办")
                    elif any(ex_item == g.item and (not ex_role or ex_role in (role,g.role))
                             and (not ex_rates or any(rate in sentence for rate in ex_rates))
                             for g in recipients for ex_item,ex_role,ex_rates in scoped_exclusions):
                        reason = "该交付物或收件岗位存在免报、禁止或相互矛盾的交办"
                    elif any(actor!=elements.get("main_recipient") for actor in _ACTOR.findall(sentence)):
                        reason = "交办主体与材料不一致"
                    elif any(not any(rate in g.clause for g in recipients) for rate in _RATE.findall(sentence)):
                        reason = "报送频率或范围缺少对应交办"
                    elif ((_SHORT_ARTICLE.match(_NUMBER.sub("",sentence.strip()))
                           or (clause[:match.start()].strip() == "" and re.search(r"(?:完成[一-龥]{2,40}|[一-龥]{2,40}完成)[前后][，,]$",sentence.partition(clause)[0].strip())))
                          and not _source_actor_transfer(clause[:match.start()].strip(),sentence,clause,
                                                         recipients,verified,elements,refs)):
                        reason = "简称条款或办理顺序缺少同一交办依据"
                    elif (clause[:match.start()].strip() not in ("","并","请","须","应当","请"+str(elements.get("main_recipient") or ""))
                          and not _source_actor_transfer(clause[:match.start()].strip(),sentence,clause,
                                                         recipients,verified,elements,refs)
                          and not any(clause == _NUMBER.sub("",g.clause) for g in recipients)):
                        reason = "附加交办条件请人工核对"
                    if reason:
                        issues.append({"field":"报送","code":"other","message":reason+"："+clause[:120]})
                    else:
                        authorized.update((g.item,g.role) for g in recipients)
                        timely_transfer |= "及时" in match[0]
                        extended_transfer |= extended
                        seen_transfer = True
                elif (_REPORT.search(clause) or _FOLLOWUP.search(clause)) and not any(clause==_NUMBER.sub("",c) for c in source_clauses):
                    restatement = re.fullmatch(r"(?:并)?按时完成报送(?:任务|工作)?",clause)
                    if not restatement:
                        actor = str(elements.get("main_recipient") or "")
                        date = elements.get("deadline")
                        lead = sentence.partition(clause)[0].strip().rstrip("，,")
                        reference = re.fullmatch(r"(?:本次|本事项)(?:办理)?记录(?:载明|记载)办理期限为("+_DATE_LIMIT+r")",lead)
                        restatement = (actor and date and reference and reference[1] == date
                                       and re.fullmatch(re.escape(actor)+r"(?:应当|应|须)?于该期限前完成报送",clause)
                                       and _record_deadline(date, refs, elements))
                    if not (restatement and elements.get("deadline") and len(authorized)==1
                            and not _RATE.search(sentence)
                            and all(actor == elements.get("main_recipient") for actor in _ACTOR.findall(sentence))):
                        issues.append({"field":"报送","code":"other","message":"报送要求缺少对应交办，请核对："+clause[:120]})
                elif authorized and not match and clause not in source_clauses:
                    # An authorized transfer does not license a following predicate.
                    # In a timely-transfer sentence, accept only a supported action
                    # or a narrow assurance which adds no recipient, item or cadence.
                    assurance = re.fullmatch(r"确保(?:信息闭环|(?:信息|记录|数据)(?:真实|准确|完整))",clause)
                    if _CONTINUATION.search(clause) or _RATE.search(clause) or ((timely_transfer or extended_transfer) and not assurance):
                        issues.append({"field":"assignment","code":"other","message":"后续动作或频率缺少对应交办："+clause[:120]})
                if _EXTRA_DUTY.search(clause) and clause not in source_clauses:
                    issues.append({"field":"assignment","code":"other","message":"附加人员、签字或问题处置要求请对照交办核实："+clause[:120]})
                if _COORDINATE.search(clause) and clause not in source_clauses:
                    issues.append({"field":"assignment","code":"other","message":"统筹或协调职责请对照材料核实："+clause[:120]})
                summary = _SUMMARY.search(clause)
                if summary and not any(_SUMMARY.search(c) and _SUMMARY.search(c).groups()==summary.groups()
                                       for c in source_clauses):
                    issues.append({"field":"assignment","code":"other","message":"接收方的汇总责任缺少材料依据，请核对："+summary[0]})
                elif not summary and "汇总" in clause and re.search(r"(?:由|请|负责|统一|须|应当).*汇总", clause):
                    if clause not in source_clauses:
                        issues.append({"field":"assignment","code":"other","message":"汇总交办请对照材料核实："+clause[:120]})
    return issues






