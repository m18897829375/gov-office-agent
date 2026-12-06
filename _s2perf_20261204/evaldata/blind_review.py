"""Select paired drafts to review by input identity before exposing route identity."""
import argparse
import hashlib
import json
from pathlib import Path
root=Path(__file__).resolve().parent
def load(p):return json.loads(p.read_text(encoding="utf-8"))
def dump(p,data):p.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
def build(cells,out):
    packets=[]; key=[]
    for cell in cells:
        manifest=root.parent/"runner"/(cell+".manifest.json")
        meta=load(manifest) if manifest.is_file() else {}
        runtime=root.parent/"runner"/(meta.get("runtime","runtime") if isinstance(meta,dict) else "runtime")
        rows={}
        for path in sorted((root.parent/"runner/cells"/cell).iterdir()):
            req=load(path/"request.json")["input"]
            case=load(path/"started.json")["case_id"]
            if case in rows:continue
            rows[case]=(path,req)
        for kind in sorted({req["doc_type"] for path,req in rows.values()}):
            caseids=sorted((case for case,(_,req) in rows.items() if req["doc_type"]==kind),key=lambda c:digest("audit-v1-office:"+c))[:2]
            for case in caseids:
                path,req=rows[case]
                detail=load(path/"detail.json") if (path/"detail.json").exists() else {}
                head=detail.get("head") or {}
                first=next((r for r in detail.get("revisions",[]) if r["validation"]["ok"]),None)
                text=None; source=None
                if first:
                    if head.get("revision")==first["revision"]:
                        text=head["content"];source="detail.json/head/content"
                    else:
                        target=runtime/first["artifact_path"]
                        if target.is_file():
                            raw=target.read_bytes()
                            if "sha256:"+hashlib.sha256(raw).hexdigest()!=first["artifact_digest"]:raise ValueError(target)
                            text=raw.decode("utf-8");source=first["artifact_path"]
                code=digest("blind-office-v1:"+cell+":"+case)[:12]
                packets.append({"id":code,"doc_type":kind,"input":req,"draft":text})
                key.append({"id":code,"cell":cell,"case":case,"evidence":path.relative_to(root.parent).as_posix(),"version":first["revision"] if first else None,"draft_source":source})
    out.mkdir(exist_ok=True)
    dump(out/"packets.json",sorted(packets,key=lambda r:r["id"]))
    dump(out/"key.json",key)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("output",type=Path);p.add_argument("cells",nargs="+");args=p.parse_args()
    build(args.cells,args.output)

