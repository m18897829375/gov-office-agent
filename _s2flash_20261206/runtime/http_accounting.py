"""Read-only full HTTP/status accounting for a registered native wave."""
from pathlib import Path
from collections import Counter,defaultdict
import json
import re
import sys

def lines(path):
    return [json.loads(x) for x in path.read_text("utf8").splitlines() if x.strip()]

def read(path):return json.loads(path.read_bytes())
def count(obj):return {str(k):v for k,v in sorted(obj.items(),key=lambda q:str(q[0]))}
def run(work):
    attempts=Counter()
    problem=[]
    server=Counter()
    for row in (work/"server.log").read_text("utf8").splitlines():
        m=re.search(r' - "(\w+) ([^ ]+) HTTP/[\d.]+" (\d+)',row)
        if not m:continue
        method,path,status=m.groups()
        status=int(status); server[(method,status)]+=1
        if status>=400:problem.append(dict(method=method,path=path.split("?")[0],status=status))
    links=lines(work/"runtime/mcp-links.ndjson")
    by_key=defaultdict(list)
    for link in links:
        by_key[(link["tool"],link["idempotency_key"])].append(link)
    repeats=[dict(tool=key[0],idempotency_key=key[1],statuses=[r["http_status"] for r in rs],
                  requests=[r["http_request_id"] for r in rs],same_argument_digest=len({r["args_digest"] for r in rs})==1)
             for key,rs in by_key.items() if len(rs)>1]
    inputs=[]
    for folder in (work/"cases").iterdir():
        if not folder.is_dir():continue
        ev=lines(folder/"timeline.jsonl");req=[r for r in ev if r["kind"]=="request"]
        response=[r for r in ev if r["kind"]=="http"]
        inputs.append(dict(case=folder.name,requests=len(req),response_codes=[r["status"] for r in response],
             idempotency_keys=[r["idempotency_key"] for r in req]))
    tools=[]
    for f in (work/"runtime/dsh").glob("*/events.jsonl"):
        calls={}
        for r in lines(f):
            if r["type"]=="tool_call":calls[r["callId"]]=r["tool"]
            if r["type"]!="tool_result":continue
            name=calls.get(r.get("callId"))
            try:d=json.loads(r["result"])
            except (TypeError,ValueError):d={}
            err=d.get("error") if isinstance(d,dict) else None
            if r.get("status")=="error" or (isinstance(d,dict) and d.get("ok") is False):
                text=str(r.get("result",""))
                kind=err.get("code") if isinstance(err,dict) else None
                if "Input validation error" in text:kind="input_schema"
                tools.append(dict(session=f.parent.name,tool=name,status=r.get("status"),error_category=kind or "non-JSON native error",
                                  http_status=err.get("status") if isinstance(err,dict) else None))
    tr=read(work/"transport-native.json")
    requests=lines(work/"transport.jsonl")
    return dict(submissions=sorted(inputs,key=lambda v:v["case"]),http_method_status=count(server),http_4xx_5xx=problem,
                repeated_business_keys=repeats,native_tool_errors=tools,official_status=count(Counter(r.get("status") for r in requests)),
                stream_done=sum(bool(r.get("done")) for r in requests),official_requests=len(requests),native_steps=tr["native_steps"],
                native_tool_calls=tr["native_tool_calls"],raw_byte_equal=sum(v["raw_matches"]==1 for v in tr["tool_joins"]),
                canonical_equal=tr["matching_calls"],call_id_unique=sum(v["native_hits"]==1 for v in tr["tool_joins"]),
                frontend_attempts=sum(x["requests"] for x in inputs),native_session_count=len(list((work/"runtime/dsh").glob("*/events.jsonl"))))

if __name__=="__main__":
    work=Path(sys.argv[1])
    result=run(work)
    with (work/"http-accounting.json").open("x",encoding="utf8") as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print({k:v for k,v in result.items() if k not in ("submissions","native_tool_errors","repeated_business_keys")})
    print("native errors",len(result["native_tool_errors"]),"repeated business keys",len(result["repeated_business_keys"]))
