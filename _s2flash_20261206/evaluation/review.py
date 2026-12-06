"""Offline packet maker. Wave index JSON: [{path,label,load,cases:[id,...]}]."""
import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from math import ceil
from pathlib import Path
import secrets
import sqlite3

HERE = Path(__file__).resolve().parent
SEALED = HERE / "sealed"
ROOT = HERE.parents[1]

def read(path):
    return json.loads(path.read_bytes())

def digest(data):
    return hashlib.sha256(data).hexdigest()

def write(path, obj):
    with path.open("x", encoding="utf8") as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2)

def sealed():
    fingerprint = {"materials.json":"d98c46f76840287d54bcde9b05f1d87a3e62f12927ac6d5de350641762531e92",
                   "truth.json":"c4ad31b82cfb6dbfb226ed1f0b075298a8ffe9bdf6ac42fcc13bb231b5c8940b",
                   "waves.json":"5fa2722d40d246fc662c5a46a229ee89bad922698795d2cc48144daddc66ebf8"}
    if read(SEALED / "seal.json") != fingerprint or any(digest((SEALED / f).read_bytes()) != h for f,h in fingerprint.items()):
        raise ValueError("Frozen material mismatch")
    rows=read(SEALED/"materials.json")
    ids=[r["id"] for r in rows]
    plan=read(SEALED/"waves.json")
    assert len(ids)==len(set(ids))==20 and set(ids)==set(read(SEALED/"truth.json"))
    assert plan["twenty"]==[ids] and plan["five"]==[ids[i:i+5] for i in range(0,20,5)]
    return {r["id"]:r["input"] for r in rows}

def first(events, kind):
    return next((e for e in events if e["kind"]==kind), None)

def record(wave, case, data):
    root=Path(wave["path"]).resolve()
    folder=root/"cases"/case
    event_file=folder/"timeline.jsonl"
    events=[json.loads(line) for line in event_file.read_bytes().splitlines() if line.strip()] if event_file.exists() else []
    body=first(events,"body")
    click=first(events,"submit")
    result=dict(case=case,label=wave["label"],load=wave["load"],wave=str(root),submitted=bool(click),
                request_count=sum(e["kind"]=="request" for e in events),body=None,editable=None,ready=None,
                status=(first(events,"http_headers") or {}).get("status"))
    if (folder/"input.json").exists() and read(folder/"input.json")!=data:
        raise ValueError(f"Input differs at {folder}")
    if body is None:
        if any(first(events,k) for k in ("ready","editable")):
            raise ValueError(f"Orphan terminal event at {folder}")
        return None,result
    assert click and read(folder/"input.json")==data
    runtime=root/"runtime"
    with closing(sqlite3.connect((runtime/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
        for kind in ("body","editable","ready"):
            event=first(events,kind)
            if event is None: continue
            row=db.execute("SELECT content,artifact_path,content_digest,dsh_session_id FROM revisions WHERE task_id=? AND revision=?",(event["task_id"],event["rev"])).fetchone()
            sha="sha256:"+digest(event["body"].encode())
            assert row and row[0]==event["body"] and row[2]==sha and row[3]==event["session_id"] and row[3]
            assert "sha256:"+digest((runtime/row[1]).read_bytes())==sha
            if (event["task_id"],event["rev"])!=(body["task_id"],body["rev"]):
                result[kind+"_other_revision"]=True
                continue
            assert event["body"]==body["body"]
            if kind=="ready": assert event["validation"]["ok"]
            result[kind]=(event["ms"]-click["ms"])/1000
            assert result[kind]>=0
    result.update(revision=body["rev"],draft_sha256=digest(body["body"].encode()))
    return body["body"],result

def pack(args):
    materials=sealed()
    truth=read(SEALED/"truth.json")
    if args.old:
        rows=read(ROOT/"_s2repair_20261205/field/materials-v2.json")
        materials={r["id"]:r["input"] for r in rows}
        truth={r["id"]:{"sufficient":r["sufficient"]} for r in rows}
    packets=[]; key=[]; seen=set()
    waves=read(args.index)
    for wave in waves:
        ids=wave["cases"]
        assert len(ids)==len(set(ids))==wave["load"]
        if not args.old:
            p=read(SEALED/"waves.json")
            assert ids in p[{5:"five",20:"twenty"}[wave["load"]]]
        for case in ids:
            uid=(str(Path(wave["path"]).resolve()),case)
            if uid in seen: raise ValueError("Duplicate indexed attempt")
            seen.add(uid)
            body,meta=record(wave,case,materials[case])
            token=secrets.token_hex(12)
            if body:
                packets.append(dict(id=token,input=materials[case],draft=body))
            key.append(dict(id=token,sufficient=truth[case]["sufficient"],**meta))
    packets.sort(key=lambda x:x["id"])
    args.dest.mkdir(parents=True,exist_ok=False)
    public=args.dest/"reviewer"; public.mkdir()
    private=args.dest/"custodian"; private.mkdir()
    write(public/"packets.json",packets)
    write(private/"key.json",key)
    write(private/"packet-sha256.json",digest((public/"packets.json").read_bytes()))
    print("scheduled",len(key),"bound first drafts",len(packets))

def quant(values, fraction):
    if not values: return None
    values=sorted(float("inf") if v is None else v for v in values)
    v=values[ceil(len(values)*fraction)-1]
    return "infinity" if v==float("inf") else round(v,3)

def score(args):
    key=read(args.dest/"custodian/key.json")
    packet=args.dest/"reviewer/packets.json"
    assert digest(packet.read_bytes())==read(args.dest/"custodian/packet-sha256.json")
    judged=read(args.judgments)
    by_id={r["id"]:r for r in judged}
    assert len(judged)==len(by_id) and set(by_id)=={p["id"] for p in read(packet)}
    permitted={"可送审","须改稿","应补料"}
    for r in key:
        j=by_id.get(r["id"])
        if j: assert j["verdict"] in permitted and j["reason"].strip()
        r["verdict"]=j["verdict"] if j else "无稿"
    groups=[]
    for label,load in sorted({(r["label"],r["load"]) for r in key}):
        for s in (None,True,False):
            rows=[r for r in key if (r["label"],r["load"])==(label,load) and (s is None or r["sufficient"]==s)]
            g=dict(label=label,load=load,sufficient=s,n=len(rows),clicked=sum(r["submitted"] for r in rows),
                   verdicts=dict(Counter(r["verdict"] for r in rows)),unsafe_ready=sum(r["ready"] is not None and (not r["sufficient"] or r["verdict"]!="可送审") for r in rows),
                   sufficient_quality_ready=sum(r["sufficient"] and r["ready"] is not None and r["verdict"]=="可送审" for r in rows),
                   insufficient_editable_held=sum(not r["sufficient"] and r["editable"] is not None and r["ready"] is None and r["verdict"]=="应补料" for r in rows))
            for metric in ("body","editable","ready"):
                vals=[r[metric] for r in rows]; obs=[v for v in vals if v is not None]
                g[metric]=dict(observed=len(obs),within180=sum(v<=180 for v in obs),full_p50=quant(vals,.5),full_p95=quant(vals,.95),observed_p50=quant(obs,.5),observed_p95=quant(obs,.95))
            groups.append(g)
    write(args.dest/"custodian/score.json",dict(judgments_sha256=digest(args.judgments.read_bytes()),rows=key,groups=groups))

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    sub=cli.add_subparsers(dest="command",required=True)
    sub.add_parser("check")
    a=sub.add_parser("pack"); a.add_argument("index",type=Path); a.add_argument("dest",type=Path); a.add_argument("--old",action="store_true")
    a=sub.add_parser("score"); a.add_argument("dest",type=Path); a.add_argument("judgments",type=Path)
    args=cli.parse_args()
    if args.command=="check": print("verified",len(sealed()),"sealed synthetic cases")
    elif args.command=="pack": pack(args)
    else: score(args)
