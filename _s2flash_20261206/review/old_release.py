"""Release the new material only on independently checked, complete Flash old-topic evidence."""
from pathlib import Path
import hashlib,json
from datetime import datetime
from xml.etree import ElementTree
from check_wave import check

ROOT=Path(__file__).resolve().parents[1]
def read(path):return json.loads(path.read_bytes())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

if __name__=="__main__":
    source=ROOT/"repair/release06"
    seal="f5df53deb6f0fbf9e1ec9806617faba7c6152833e75eef806672e054f5218e3d"
    assert sha(source/"sha256.json")==seal
    assert all(sha(source/"candidate"/p)==h for p,h in read(source/"sha256.json").items())
    xml=ElementTree.parse(source/"acceptance-final.xml").getroot().find("testsuite")
    assert int(xml.get("tests"))>=598 and all(xml.get(k)=="0" for k in ("errors","failures","skipped"))
    readout=ROOT/"evaluation/old-record-mixed/custodian/score.json"
    locked=ROOT/"review/record06-locked.json"
    scored=read(readout)
    assert sha(locked)==scored["judgments_sha256"]
    assert len(scored["rows"])==25 and all((r["ready"] is not None)==r["sufficient"] for r in scored["rows"])
    assert all(r["verdict"]=="可送审" for r in scored["rows"] if r["ready"] is not None)
    assert all(r["body"] is not None and r["editable"] is not None for r in scored["rows"] if not r["sufficient"])
    for label,n in (("old-record5",5),("old-record20",20)):
        w=ROOT/"runtime/runs"/label
        x=check(w); s=read(w/"summary.json")
        assert x["submitted"]==n==x["times"]["visible_body"]["n"]
        assert s["insufficient"]["n"]==s["insufficient"]["first_viewport_basis"]
        assert s["sufficient"]["n"]==s["sufficient"]["ready"]["le180"]
        assert all(v["operation_bound"] and v["operation_matched_unique_head_receipt"] and v["disk_matches_db"] for v in read(w/"verified-cases.json"))
    decision={"at":datetime.now().astimezone().isoformat(),"old_gate_passed":True,"new_gate_passed":False,
        "source":str(source/"candidate"),"manifest":str(source/"sha256.json"),"manifest_sha256":seal,
        "old_score_sha256":sha(readout),"old_judgments_sha256":sha(locked),"new_materials_sha256":sha(ROOT/"evaluation/sealed/materials.json"),
        "new_runner_sha256":sha(ROOT/"evaluation/sealed/runner.json"),
        "note":"25/25首次首屏，20/20充分且忠实实际待审；5/5不足可编辑并显示待补，0误放、0误拦。1份已拦草稿的时限来源应由办理记录改为要素表。允许Flash运行封存新材料，Qwen仍待验收。"}
    with (ROOT/"review/old-gate.json").open("x",encoding="utf8") as f:json.dump(decision,f,ensure_ascii=False,indent=2)
    print("Flash old-topic gate passed",seal)
