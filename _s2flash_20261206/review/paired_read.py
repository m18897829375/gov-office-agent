"""Show masked documents sharing the exact input together; keep load and program verdict hidden."""
import json,re,sys
from pathlib import Path
from collections import defaultdict
rows=json.loads(Path(sys.argv[1]).read_bytes())
groups=defaultdict(list)
for r in rows:groups[json.dumps(r["input"],ensure_ascii=False,sort_keys=True)].append(r)
groups=sorted(groups.values(),key=lambda xs:min(x["id"] for x in xs))
for pair in groups[int(sys.argv[2]):int(sys.argv[3])]:
    data=pair[0]["input"];el=data["elements"]; refs=data.get("references",[])
    contact=el.get("contact") or {}
    mp={el.get("issuing_agency",""):"〔发文〕",el.get("subject",""):"〔事项〕",el.get("main_recipient",""):"〔主送〕",
        el.get("deadline",""):"〔期限〕",contact.get("name",""):"〔联系人〕",contact.get("phone",""):"〔电话〕"}
    for i,b in enumerate(el.get("basis") or []):mp[b]=f"〔依据{i+1}〕"
    def text(s):
        for k in sorted(mp,key=len,reverse=True):
            if k:s=s.replace(k,mp[k])
        return " ".join(s.split())
    short="--short" in sys.argv[4:]
    print("要素",data["doc_type"],el if not short else (el["subject"],el["main_recipient"],el.get("deadline","")))
    parts={}
    for ref in refs:
        if ref.get("doc_id")=="historical-style" and "不作为本事项依据" in ref["text"]:
            print("体例",ref["title"]);continue
        srctext=text(ref["text"])
        if short:
            for s in re.split(r"[。；，]",srctext):
                s=re.sub(r"^第[一二三四五六七八九十0-9]+条\s*", "", s.strip())
                if len(s)>=6 and s not in parts:parts[s]="〈"+str(len(parts)+1)+"〉"
            print("源",ref["title"],srctext)
        else:print("源",ref["title"],srctext)
    if short:print("相同原句", " ".join(v+k for k,v in parts.items()))
    for r in pair:
        body=text(r["draft"])
        if short:
            for k in sorted(parts,key=len,reverse=True):body=body.replace(k,parts[k])
            body=re.sub(r"^〔发文〕关于〔事项〕的(?:报告|请示|通知) 〔主送〕：\s*","",body)
            body=body.removesuffix("联系人：〔联系人〕 联系电话：〔电话〕 〔发文〕 二〇二六年十二月六日")
        print(r["id"][:9],body)
