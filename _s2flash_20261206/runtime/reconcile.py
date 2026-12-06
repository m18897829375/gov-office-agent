"""Join tool calls across the official SSE stream and native persisted DSH session."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys

def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()

def records(p):
    with p.open(encoding="utf8") as f:
        yield from map(json.loads,filter(str.strip,f))

def run(work):
    streams=list(records(work/"transport.jsonl")) if (work/"transport.jsonl").exists() else []
    native=defaultdict(list)
    providers=Counter()
    steps=0
    for p in sorted((work/"runtime/dsh").glob("*/session.v4.jsonl")):
        for event in records(p):
            data=event.get("data",{})
            if event["type"]=="step/start":
                steps+=1
            if event["type"]=="request/context":
                providers[(data.get("provider"),data.get("model"))]+=1
            if event["type"]!="tool/call":
                continue
            args=data["arguments"]
            try:
                value=json.loads(args) if isinstance(args,str) else args
                canonical=digest(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":")))
            except (ValueError,TypeError):
                canonical=None
            native[digest(data["callId"])].append(dict(name=data["name"],raw=digest(args) if isinstance(args,str) else None,
                    canonical=canonical,session=p.parent.name,step=data.get("step")))
    joins=[]
    for request in streams:
        for call in request.get("calls",[]):
            hits=native.get(call["id_sha256"],[])
            same=[h for h in hits if h["name"]==call["name"] and h["canonical"] and h["canonical"]==call["canonical_sha256"]]
            joins.append(dict(request=request["id"],tool=call["name"],call_id_sha256=call["id_sha256"],native_hits=len(hits),
                         canonical_matches=len(same),raw_matches=sum(h["raw"]==call["args_sha256"] for h in hits),
                         native=same[0] if len(same)==1 else None))
    return dict(native_steps=steps,requests=len(streams),status=dict(Counter(r.get("status") for r in streams)),
         returned_models=dict(Counter(m for r in streams for m in r.get("models",[]))),
         native_provider_models=[dict(provider=k[0],model=k[1],n=n) for k,n in providers.items()],
         native_tool_calls=sum(map(len,native.values())),upstream_tool_calls=len(joins),
         matching_calls=sum(j["canonical_matches"]==1 for j in joins),tool_joins=joins)

if __name__=="__main__":
    work=Path(sys.argv[1])
    result=run(work)
    with (work/"transport-native.json").open("x",encoding="utf8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
    print({k:v for k,v in result.items() if k!="tool_joins"})
