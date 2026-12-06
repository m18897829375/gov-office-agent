"""Independently reconstruct one completed Flash wave from raw, read-only stores."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode=True
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
spec=importlib.util.spec_from_file_location("packet_utils",HERE/"review.py")
u=importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
sys.path.insert(0,str(ROOT/"_s2repair_20261205/field/post-entry"))
from causal_review import analyze

def records(path):
    return [json.loads(x) for x in path.read_bytes().splitlines() if x.strip()] if path.exists() else []

def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()

def norm(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":"))

def audit_chain(path):
    prev=""
    events=records(path)
    for n,e in enumerate(events,1):
        digest=e["hash"]
        payload={k:v for k,v in e.items() if k!="hash"}
        if e["seq"]!=n or e["prev_hash"]!=prev or digest!="sha256:"+sha(prev+"|"+norm(payload)):
            raise ValueError(f"Broken audit chain {path.name} at {n}")
        prev=digest
    return events

def collect(work):
    registered=u.read(work/"registered.json")
    ids=registered["cases"]
    assert u.read(work/"launch.json")["cases"]==ids and u.read(work/"end.json")["admitted"]==len(ids)
    native_meta=u.read(work/"engine.json")
    assert native_meta["mock"] is False and native_meta["kind"]=="dsh" and native_meta["model"]=="dsh/deepseek-flash"
    rt=work/"runtime"
    relay=records(work/"transport.jsonl")
    upstream={}
    for req in relay:
        for call in req.get("calls",[]):
            upstream.setdefault(call["id_sha256"],[]).append((req,call))
    rows=analyze(work/"cases",ids)
    reviews=audit_chain(rt/"review_audit.jsonl")
    business=audit_chain(rt/"audit.jsonl")
    transport_links=[];invalid_links=[]
    link_file=rt/"mcp-links.ndjson"
    for n,line in enumerate(link_file.read_bytes().splitlines() if link_file.exists() else [],1):
        if not line.strip(): continue
        try: transport_links.append(json.loads(line))
        except ValueError:
            invalid_links.append(dict(line=n,length=len(line),sha256=hashlib.sha256(line).hexdigest()))
    ledger=[]
    joined=set()
    with closing(sqlite3.connect((rt/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
        for r in rows:
            case=r["case"];folder=work/"cases"/case;task=r["task"]
            data=u.read(folder/"input.json")
            body,b=u.record(dict(path=work,load=len(ids),label=work.name),case,data)
            times=records(folder/"timeline.jsonl")
            visible=next((e for e in times if e["kind"]=="visible_body" and e["task_id"]==task and e["rev"]==b.get("revision")),None)
            click=u.first(times,"submit")
            sessions=[];calls=[]
            for s in r["session_evidence"]:
                raw=records(Path(s["path"]).parent/"session.v4.jsonl")
                sandbox=[e["data"].get("mode") for e in raw if e["type"]=="sandbox/mode"]
                sessions.append(dict(id=s["session"],stage=s["stage"],native=s["native_session_matches"],
                    task=s["task_matches"],operation=s["operation_matches"],sandbox=sandbox,
                    policy=[e["data"].get("policy") for e in raw if e["type"]=="approval/policy"],
                    steps=sum(e["type"]=="step/start" for e in raw)))
                results={}
                for event in (x for x in raw if x["type"]=="tool/result"):
                    message=event["data"]["message"]
                    for item in message.get("content",[]):
                        if not isinstance(item,dict): continue
                        try: parsed=json.loads(item.get("text",""))
                        except ValueError: continue
                        if isinstance(parsed,dict) and parsed.get("http_request_id"):
                            results[message["toolCallId"]]=parsed
                for e in (x for x in raw if x["type"]=="tool/call"):
                    v=e["data"];key=sha(v["callId"]);matches=upstream.get(key,[])
                    args=v["arguments"]
                    raw_hash=sha(args) if isinstance(args,str) else None
                    try: canonical=sha(norm(json.loads(args) if isinstance(args,str) else args))
                    except ValueError: canonical=None
                    match=matches[0] if len(matches)==1 else None
                    if match: joined.add(key)
                    req,call=match or ({},{})
                    receipt=results.get(v["callId"],{})
                    exact_mcp=[m for m in transport_links if receipt.get("http_request_id")
                               and m["http_request_id"]==receipt["http_request_id"]
                               and m["args_digest"]==receipt.get("args_digest")
                               and m["idempotency_key"]==receipt.get("idempotency_key")
                               and m["http_status"]==receipt.get("http_status")]
                    calls.append(dict(id_sha256=key,tool=v["name"],session=s["session"],step=v["step"],stream_matches=len(matches),
                        name_matches=call.get("name")==v["name"],same_bytes=bool(raw_hash and raw_hash==call.get("args_sha256")),
                        same_json=bool(canonical and canonical==call.get("canonical_sha256")),upstream_models=req.get("models",[]),
                        upstream_status=req.get("status"),fragments=len(call.get("fragment_hashes",[])),
                        mcp=[{"tool":m["tool"],"join":m["join_kind"],"http":m["http_status"]} for m in exact_mcp]))
            revs=db.execute("select revision,content_digest,dsh_session_id from revisions where task_id=? order by revision",(task,)).fetchall()
            actions=db.execute("select id,revision,action,state_after from reviews where task_id=?",(task,)).fetchall()
            re=[e for e in reviews if e["task_id"]==task]
            revisions_audited=all(any(e["kind"]=="revision.created" and e["fields"]["revision"]==n and e["fields"]["content_digest"]==d for e in re) for n,d,_ in revs)
            submitted_audited=all(any(e["kind"]=="review.submitted" and e["fields"]["review_id"]==ident and e["fields"]["revision"]==n for e in re) for ident,n,a,_ in actions if a=="submit")
            receipts={str(k):v for k,v in r["native_revision_evidence"].items()}
            exact_receipt=all((d,s) in receipts.get(str(n),[]) and len(receipts[str(n)])==1 for n,d,s in revs)
            ui=u.read(folder/"ui-evidence.json") if (folder/"ui-evidence.json").exists() else {}
            b.update(task=task,http=r["http_status"],error=r["generation_error_code"],state=r["terminal_state"],
                native_sessions=sessions,calls=calls,operation_bound=r["operation_bound"],matched_actor=r["matched_actor_scope"],
                unique_head_receipt=r["operation_matched_unique_head_receipt"],all_written_revisions_have_unique_native_receipts=exact_receipt,
                revisions=len(revs),disk_head=r["disk_matches_db"],same_body=r["dom_body_matches_head"],
                visible=(visible["ms"]-click["ms"])/1000 if visible else None,
                basis_notice_in_viewport=r["label_in_initial_viewport"],basis_notice_in_dom=r["label_in_dom"],
                ui_submit_button=ui.get("submit_button"),ui_allowed_actions=ui.get("allowed_actions"),
                same_pending=r["same_revision_pending"],actions=actions,audit_revisions_match=revisions_audited,
                audit_submit_match=submitted_audited,business_events=sum(e["task_id"]==task for e in business),mcp_correlation_note="Native tool call joins its tool/result by toolCallId, then MCP by http_request_id, args_digest, idempotency_key and HTTP status.")
            ledger.append(b)
    return dict(wave=work.name,count=len(ids),engine=native_meta["model"],mock=native_meta["mock"],
        http_status=dict(Counter(e.get("status") for e in relay)),model_sets=dict(Counter(",".join(e.get("models",[])) for e in relay)),
        stream_end=sum(e.get("done") is True for e in relay),stream_unparsed=sum(e.get("unparsed",0) for e in relay),
        stream_unmatched_calls=sum(len(v) for k,v in upstream.items() if k not in joined),all_relay_count=len(relay),
        review_chain_length=len(reviews),business_chain_length=len(business),mcp_malformed_lines=invalid_links,rows=ledger)

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("wave",type=Path)
    cli.add_argument("output",type=Path)
    args=cli.parse_args()
    doc=collect(args.wave.resolve())
    u.write(args.output,doc)
    print(doc["count"],"audited",len(doc["rows"]),"rows")



