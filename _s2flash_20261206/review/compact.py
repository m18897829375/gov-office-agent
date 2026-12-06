"""Render blind packets with exact repeated form values abbreviated for side-by-side reading."""
from pathlib import Path
import json
import sys
p=Path(sys.argv[1])
rows=json.loads(p.read_bytes())
for r in rows[int(sys.argv[2]):int(sys.argv[3])]:
    data=r["input"]; el=data["elements"]; refs=data.get("references",[])
    contact=el.get("contact") or {}
    replacements={el.get("subject",""):"〔事项〕",el.get("issuing_agency",""):"〔发文〕",el.get("main_recipient",""):"〔主送〕",
                  el.get("deadline",""):"〔期限〕",contact.get("phone",""):"〔电话〕",contact.get("name",""):"〔联系人〕"}
    for i,b in enumerate(el.get("basis",[])):replacements[b]=f"〔依据{i+1}〕"
    def render(s):
        for k in sorted(replacements,key=len,reverse=True):
            if k:s=s.replace(k,replacements[k])
        return " ".join(s.split())
    print(r['id'][:9],data['doc_type'],el['subject'])
    if "--named" in sys.argv[4:]:
        print("要素",json.dumps(el,ensure_ascii=False))
    print("源", " / ".join((x["title"]+" — " if "--named" in sys.argv[4:] else "")+render(x["text"])
                           for x in refs if not(x.get("doc_id")=="historical-style" and "不作为本事项依据" in x["text"])) or "无参考")
    print("稿",render(r["draft"]))
