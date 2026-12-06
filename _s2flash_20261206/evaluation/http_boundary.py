"""Read-only bidirectional linkage for MCP mutation requests, independently checked against HTTP access counts."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
from review import write

NAMES={"biz_draft_write":"biz.draft.write","biz_revision_revise":"biz.revision.revise","biz_draft_submit":"biz.draft.submit"}
PATHS={"biz.draft.write":"drafts","biz.revision.revise":"drafts","biz.draft.submit":"submit"}

def rows(p):
    return [json.loads(l) for l in p.read_bytes().splitlines() if l.strip()]

def identifier(val):
    return sha256(val.encode()).hexdigest()

def parse_result(msg):
    if msg is None: return {},False
    before=False
    for item in msg.get("content",[]):
        if not isinstance(item,dict): continue
        text=item.get("text","")
        before|="Input validation error:" in text or "input validation error:" in text.lower()
        try: parsed=json.loads(text)
        except (ValueError,TypeError): continue
        if isinstance(parsed,dict): return parsed,before
    return {},before

def check(work):
    rt=work/"runtime"
    assert (work/"end.json").exists()
    source=rt/"mcp-links.ndjson"
    links=defaultdict(list);bad=[]
    for number,line in enumerate(source.read_bytes().splitlines(),1):
        if not line.strip():continue
        try: obj=json.loads(line)
        except ValueError:
            bad.append(dict(line=number,sha256=sha256(line).hexdigest(),length=len(line)))
            continue
        links[obj["http_request_id"]].append((number,obj))
    cases=[];used=set();local_links=set();expected_http=Counter()
    local_scope_messages={"初稿会话只能写入当前任务的生成稿","本会话只可写入已分配任务及版本","本会话只能提交当前任务","本会话只能提交所写版本","本会话已有固定任务"}
    for f in sorted(rt.glob("dsh/*/session.v4.jsonl")):
        events=rows(f)
        session=events[0]["id"]
        meta=json.loads((f.parent/"meta.json").read_bytes())
        results=defaultdict(list)
        for e in (x for x in events if x["type"]=="tool/result"):
            m=e["data"]["message"]
            results[m["toolCallId"]].append(m)
        for e in (x for x in events if x["type"]=="tool/call"):
            d=e["data"]
            function=d["name"].rsplit("__",1)[-1]
            if function not in NAMES: continue
            tool=NAMES[function];call=d["callId"]
            rs=results.get(call,[])
            receipt,before=parse_result(rs[0] if len(rs)==1 else None)
            error=receipt.get("error") if isinstance(receipt.get("error"),dict) else {}
            rid=receipt.get("http_request_id") or error.get("http_request_id")
            status=receipt.get("http_status") or error.get("status")
            raw=d.get("arguments")
            try: args=json.loads(raw) if isinstance(raw,str) else raw or {}
            except ValueError: args={}
            target=receipt.get("task_id") or args.get("task_id") or meta.get("business_task_id")
            candidates=links.get(rid,[]) if rid else []
            matches=[]
            for line,obj in candidates:
                facts={"tool":obj["tool"]==tool,"status":obj["http_status"]==status}
                for field in ("args_digest","idempotency_key"):
                    if field in receipt: facts[field]=obj[field]==receipt[field]
                if all(facts.values()): matches.append((line,facts))
            if len(matches)==1: used.add(matches[0][0])
            scoped=bool(rid and status==409 and error.get("code")=="state_conflict" and error.get("message") in local_scope_messages)
            if scoped: local_links.update(n for n,_ in matches)
            if rid and not scoped: expected_http[(target,PATHS[tool],status)]+=1
            if scoped: stage="scope_rejected_before_http"
            elif rid: stage="http_ok" if receipt.get("ok") is True else "http_rejected" if status and status>=400 else "http_other"
            elif before: stage="rejected_before_handler"
            elif not rs: stage="no_native_result"
            elif not receipt: stage="no_structured_receipt"
            else: stage="structured_no_http_receipt"
            cases.append(dict(session=session,task=target,call_id_sha256=identifier(call),step=d["step"],tool=tool,stage=stage,
                crossed_http=bool(rid and not scoped),result_count=len(rs),native_error=rs[0].get("isError") if len(rs)==1 else None,
                error_code=error.get("code"),http_request_id=rid,http_status=status if rid else None,
                duplicate_request_id_rows=len(candidates)>1,link_count=len(matches),matched_lines=[x[0] for x in matches],
                matched_fields=[list(x[1]) for x in matches]))
    access=[];actual_http=Counter();totals=Counter()
    for n,line in enumerate((work/"server.log").read_bytes().decode("utf8","replace").splitlines(),1):
        match=re.search(r'"(GET|POST|PATCH|PUT|DELETE) ([^ "]+) HTTP/[0-9.]+" (\d{3})',line)
        if not match: continue
        method,path,status=match.groups();route=path.partition("?")[0];status=int(status)
        totals[(method,re.sub(r"task-\d+","task-X",route),status)]+=1
        mutate=re.fullmatch(r"/v1/scenarios/tasks/(task-\d+)/(drafts|submit)",route)
        if method=="POST" and mutate:
            key=(*mutate.groups(),status)
            actual_http[key]+=1
            access.append(dict(line=n,task=key[0],endpoint=key[1],status=status))
    allkeys=set(actual_http)|set(expected_http)
    mismatches=[dict(task=k[0],endpoint=k[1],status=k[2],access_log=actual_http[k],native_receipts=expected_http[k])
                for k in sorted(allkeys,key=str) if actual_http[k]!=expected_http[k]]
    all_link_rows=[dict(line=line,tool=obj["tool"],status=obj["http_status"],request_id=rid) for rid,items in links.items() for line,obj in items]
    stages=dict(Counter(r["stage"] for r in cases))
    return dict(wave=work.name,scope="All observed MCP write/revise/submit mutations, plus full access-log route histogram. Access log omits request IDs. GET and browser traffic cannot be individually assigned to native calls.",
        calls=len(cases),stage_counts=stages,access_requests=len(access),native_http_receipts=sum(expected_http.values()),
        distinct_native_http_ids=len({r["http_request_id"] for r in cases if r["crossed_http"]}),http_access_group_differences=mismatches,
        eligible_link_rows=len(all_link_rows),local_scope_link_rows=sorted(local_links),malformed=bad,orphan_link_rows=[r for r in all_link_rows if r["line"] not in used],
        native_http_without_unique_link=[r["call_id_sha256"] for r in cases if r["http_request_id"] and r["link_count"]!=1],
        reused_link_rows=[n for n,count in Counter(n for c in cases for n in c["matched_lines"]).items() if count>1],
        http_mutation_scope_exact=not bad and not mismatches and len(access)==len(used-local_links)==sum(expected_http.values())==len(all_link_rows)-len(local_links)
            and all(r["link_count"]==1 and not r["duplicate_request_id_rows"] for r in cases if r["http_request_id"]),
        native=cases,mutation_access_log=access,all_access_routes=[dict(method=m,path=p,status=s,count=count) for (m,p,s),count in sorted(totals.items())])
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("work",type=Path);p.add_argument("output",type=Path)
    args=p.parse_args();result=check(args.work.resolve());write(args.output,result)
    print(result["stage_counts"],"crossed",result["access_requests"],"matched HTTP",result["eligible_link_rows"]-len(result["orphan_link_rows"])-len(result["local_scope_link_rows"]),"matched local scope",len(result["local_scope_link_rows"]),"exact",result["http_mutation_scope_exact"])



