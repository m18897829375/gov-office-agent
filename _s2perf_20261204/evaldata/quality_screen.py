"""Screen comparison cells for verifiable unsupported claims. Semantic adjudication stays separate."""
import json
import re
from pathlib import Path
out=Path(__file__).resolve().parent
def txt(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def screen(req,rev):
    src=req["input"]
    allowed=json.dumps(src,ensure_ascii=False)
    body=rev.get("model_raw") or rev.get("draft_md","")
    body=re.sub(r"(?m)^\s*[0-9]+[.、）)]","",body)
    numbers=re.findall(r"[0-9]+(?:[-./][0-9]+)*",body)
    known=set(re.findall(r"[0-9]+(?:[-./][0-9]+)*",allowed))
    extra=sorted(set(numbers)-known)
    scopes=[s for s in ["全县范围内","全县所有","全县各单位","全县各部门"] if s in body and s not in allowed]
    return {"unmatched_arabic_numbers":extra,"unmatched_scope_phrases":scopes,
            "format_ok":rev.get("format_check",{}).get("ok"),
            "elements_found":sum(v.get("in_text") is True for v in rev.get("elements_table",[])),
            "elements_supplied_in_table":len(rev.get("elements_table",[]))}
if __name__=="__main__":
    rows=[]
    for p in sorted((out.parent/"runner/cells").glob("*/*/detail.json")):
        detail=txt(p);response=detail.get("head") or {}
        if not response.get("output"):continue
        flags=screen(txt(p.with_name("request.json")),response["output"])
        rows.append({"cell":p.parent.parent.name,"case":p.parent.name,"revision":response["revision"],**flags})
    (out/"quality-screen.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf-8")
    print(len(rows), "head revisions, candidate flags", sum(bool(r["unmatched_scope_phrases"] or r["unmatched_arabic_numbers"]) for r in rows))
