"""Verify blind source selection and deployed source without emitting identifiers."""
import hashlib,json
from pathlib import Path
import sys
root=Path(__file__).resolve().parent.parent
def rd(path):return json.loads(path.read_bytes())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def run(name,n,offset):
    wave=root/"runtime/runs"/name
    gate=rd(root/"review/old-gate.json")
    parent=root/"repair/release06"
    material=root/"evaluation/sealed/runner.json"
    reg=rd(wave/"registered.json"); prep=rd(wave/"prepared.json")
    assert gate["old_gate_passed"] and gate["manifest_sha256"]==prep["source_sha256"]==sha(parent/"sha256.json")
    assert gate["new_runner_sha256"]==reg["source"]==sha(material)
    assert reg["cases"]==rd(wave/"launch.json")["cases"] and reg["load"]==n and reg["offset"]==offset
    selected=rd(material)[offset:offset+n]
    assert [r["id"] for r in selected]==reg["cases"]
    for row in selected:
        assert rd(wave/"cases"/row["id"]/"input.json")==row["input"]
    manifest=rd(parent/"sha256.json")
    deployed=wave/"work"
    differences={k for k,h in manifest.items() if sha(deployed/k)!=h}
    allowed={"harness-v1/"+k.replace("\\","/") for k in prep["active_files"]}
    assert differences==allowed and len(allowed)==4
    assert all(sha(deployed/"harness-v1"/Path(k))==v for k,v in prep["active_files"].items())
    http=rd(wave/"http-accounting.json")
    assert http["frontend_attempts"]==n and len(rd(wave/"verified-cases.json"))==n
    summary=dict(expected=n,offset=offset,matching_inputs=n,admitted=rd(wave/"end.json")["admitted"],source_files=len(manifest),
      matching_source_files=len(manifest)-len(differences),attachment_changes=sorted(differences),registered_materials_sha256=reg["source"],
      release_sha256=prep["source_sha256"],verified_sha256=sha(wave/"verified-cases.json"))
    with (wave/"source-and-input-check.json").open("x",encoding="utf8") as fp:json.dump(summary,fp,indent=2)
    print(name,n,"inputs match; all source differences match registered route changes")
if __name__=="__main__":run(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))
