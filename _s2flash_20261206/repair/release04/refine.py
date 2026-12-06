from pathlib import Path
import json
r=Path(__file__).resolve().parent
p=r/'candidate/harness-v1/scenarios/s2_handoff.py'
s=p.read_text('utf8')
a=s.index('    source_tasks = []',s.index('def _source_actor_transfer'))
l=s.index('    lead = _NUMBER.sub',a)
e=s.index('    if not lead:',l)
front=s[l:e]
front=front.replace('        if len(named) != 1 or not any(basis_evidence(named[0], [verified[g.doc]])["kind"] == "source_article" for g in grants):','        if len(named) != 1:')
front=front.replace('    short =','    selected = None\n    short =').replace('        lead = (lead+','        selected = named[0]\n        lead = (lead+')
mid=s[a:l].replace('        for source in _SPLIT.split(ref["text"]):','''        text = ref["text"]
        if selected:
            evidence = basis_evidence(selected, [ref])
            if evidence["kind"] != "source_article":
                continue
            text = evidence["quote"]
        for source in _SPLIT.split(text):''')
s=s[:a]+front+mid+s[e:]
s=s.replace('if not conditional and prefix == actor:', 'if not conditional and prefix in ("", actor):')
s=s.replace('                    elif (_SHORT_ARTICLE.match(_NUMBER.sub("",sentence.strip()))','''                    elif ((_SHORT_ARTICLE.match(_NUMBER.sub("",sentence.strip()))
                           or (clause[:match.start()].strip() == "" and re.search(r"(?:完成[一-龥]{2,40}|[一-龥]{2,40}完成)[前后][，,]$",sentence.partition(clause)[0].strip())))''')
p.write_bytes(s.encode())
p=r/'cases.json'
c=json.loads(p.read_bytes())
c += [['wrong-time-order','各演练业务组完成校舍改造后，将登记结果交资料岗','',False],['wrong-actor-time','各乡镇完成核对后，将登记结果交资料岗','',False],['legal-fronted-action','核对完成后，将登记结果交资料岗','',True]]
p.write_text(json.dumps(c,ensure_ascii=False,indent=2),'utf8')
