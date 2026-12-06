"""Bind manual transcriptions and pixel crops from the ten original Qwen first-screen captures."""
from pathlib import Path
import json
import hashlib
from PIL import Image
D=Path(__file__).resolve().parent;Q=D.parent
def rd(p):return json.loads(p.read_bytes())
def sha(b):return hashlib.sha256(b).hexdigest()
def run(specs):
    out=[]
    for wave,case,quote,mode,scope,request,box in specs:
        w=next((Q/"runs"/wave).glob("attempt-*/1-candidate-*"));p=w/"cases"/case
        ui=rd(p/"ui-evidence.json")
        ts=[json.loads(l) for l in (p/"timeline.jsonl").read_bytes().splitlines()]
        body=next((v for v in ts if v["kind"]=="body"),None)
        img=Image.open(p/"screen.png")
        if mode!="none":
            head=rd(p/"detail.json")["task"]["head"]
            assert body and body["task_id"]==ui["task_id"] and body["rev"]==int(ui["selected_revision"])==head["revision"] and body["body"]==head["content"]
            assert (mode=="edit")==bool(ui["editor"].get("displayed")) and quote in head["content"]
            body_digest=sha(head["content"].encode())
            assert head["content_digest"]=="sha256:"+body_digest
        else:assert not body;body_digest=None
        crop=img.crop(box);f=D/(wave+"-"+case+".png");crop.save(f)
        out.append(dict(wave=wave,case=case,task=ui.get("task_id"),revision=body.get("rev") if body else None,session=body.get("session_id") if body else None,
          body_sha256=body_digest,original_path=str(p/"screen.png"),screen_sha256=sha((p/"screen.png").read_bytes()),box=box,crop_sha256=sha(f.read_bytes()),
          panel=mode,missing_data_coverage=scope,explicit_replenishment_instruction=request,quote=quote,
          in_editor_named_gap=mode=="edit" and scope=="full",named_gap_context_in_editor=mode=="edit" and scope!="none",
          standalone_missing_status=False,initial_basis_dom=any(m["unobscured_in_viewport"] for m in ui.get("basis_messages",[]))))
    assert len(out)==10
    (D/"records.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),'utf8')
    print("screen audit", {k:sum(r[k] for r in out) for k in ("in_editor_named_gap","named_gap_context_in_editor","standalone_missing_status","initial_basis_dom")})
if __name__=="__main__":
    run(rd(D/"observations.json"))

