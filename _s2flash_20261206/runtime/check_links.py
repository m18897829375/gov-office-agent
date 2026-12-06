"""Match native public-tool POST results to link rows and the server access log."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

def read_jsonl(path):
    with path.open(encoding="utf8") as fp:
        return [json.loads(line) for line in fp if line.strip()]

def check(work):
    rt=work/"runtime"
    links=read_jsonl(rt/"mcp-links.ndjson")
    by_id=defaultdict(list)
    for link in links:
        by_id[link["http_request_id"]].append(link)
    native=[]
    local=Counter()
    names={"biz_draft_write":"biz.draft.write","biz_revision_revise":"biz.revision.revise","biz_draft_submit":"biz.draft.submit"}
    used=set()
    for path in sorted((rt/"dsh").glob("*/events.jsonl")):
        tools={}
        for e in read_jsonl(path):
            if e["type"]=="tool_call":
                tools[e["callId"]]=e["tool"].removeprefix("mcp__business__")
            if e["type"]!="tool_result" or tools.get(e["callId"]) not in names:
                continue
            name=names[tools[e["callId"]]]
            try:
                result=json.loads(e["result"])
            except (ValueError, TypeError):
                message=str(e.get("result") or "")
                reason="local_input_schema" if message.startswith("Error: Input validation error:") else "unparsed"
                local[(name,reason)]+=1
                continue
            error=result.get("error") or {}
            rid=result.get("http_request_id") or error.get("http_request_id")
            if not rid:
                local[(name,error.get("code","no_http_request_id"))]+=1
                continue
            hits=by_id[rid]
            exact=[l for l in hits if l["tool"]==name and l["http_status"]==(result.get("http_status") or error.get("http_status") or error.get("status"))
                    and all(l[k]==result[k] for k in ("args_digest","idempotency_key","join_kind") if k in result)]
            native.append(dict(session=path.parent.name,tool=name,request_id=rid,http_status=result.get("http_status") or error.get("http_status") or error.get("status"),
                        native_status=e["status"],matched=len(exact),state=result.get("state"),revision=result.get("revision")))
            if len(exact)==1:used.add(rid)
    server=Counter()
    for line in (work/"server.log").read_text("utf8").splitlines():
        match=re.search(r'"POST /v1/(?:scenarios/)?tasks/[^ ]+/(drafts|submit) HTTP/[\d.]+" (\d+)',line)
        if match:server[(match.group(1),int(match.group(2)))]+=1
    endpoints=Counter((("submit" if l["tool"]=="biz.draft.submit" else "drafts"),l["http_status"]) for l in links)
    return dict(native_with_request=len(native),links=len(links),matched=sum(r["matched"]==1 for r in native),
        unmatched_links=len(set(by_id)-used),duplicate_link_ids=len(links)-len(set(l["http_request_id"] for l in links)),
        local_or_unconfirmed=[dict(tool=k[0],reason=k[1],n=n) for k,n in local.items()],
        actual_access_log_counts=[dict(endpoint=e,status=s,n=n) for (e,s),n in server.items()],
        aggregate_access_log_matches=server==endpoints, rows=native)

if __name__=="__main__":
    work=Path(sys.argv[1]).resolve()
    result=check(work)
    output=sys.argv[2] if len(sys.argv)>2 else "http-links-native.json"
    assert Path(output).name==output
    with (work/output).open("x",encoding="utf8") as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print({k:v for k,v in result.items() if k!="rows"})
